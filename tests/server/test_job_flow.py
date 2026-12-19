from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService


class FakeRunner:
    def __init__(self):
        self.active: set[str] = set()
        self.started: list[str] = []

    def start(self, job, folder, on_exit):
        self.started.append(job['id'])
        self.active.add(job['id'])

    def stop(self, ident):
        if ident not in self.active:
            raise KeyError(ident)
        self.active.discard(ident)

    def is_active(self, ident):
        return ident in self.active


class FakeStream:
    def __init__(self):
        self.stops = 0

    def stop(self):
        self.stops += 1


def build(tmp_path):
    runner = FakeRunner()
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=runner)
    app = create_app(service)
    stream = FakeStream()
    app.state.stream = stream
    return TestClient(app, base_url="http://127.0.0.1"), service, runner, stream


def write_job(service, ident, action='record', status='running', created=1.0, output=None,
              gripper=None):
    service.store.write({
        'id': ident,
        'action': action,
        'policy': 'bc',
        'status': status,
        'created': created,
        'command': ['python', '-m', 'ilbench.data.record'],
        'output': str(output or 'var/jobs/' + ident + '/output'),
        'gripper': gripper,
    })


def test_launch_record_requires_confirm_and_keeps_preview(tmp_path):
    client, service, runner, stream = build(tmp_path)

    response = client.post('/api/launch', json={'action': 'record', 'policy': 'bc'})

    assert response.status_code == 400
    assert 'Confirm' in response.json()['error']
    assert stream.stops == 0
    assert runner.started == []
    assert service.store.all() == []


def test_launch_record_rejects_bad_params_before_stopping_preview(tmp_path):
    client, service, runner, stream = build(tmp_path)

    response = client.post(
        '/api/launch',
        json={
            'action': 'record',
            'policy': 'bc',
            'confirm': True,
            'overrides': {'policy.plugin': 'ilbench.policies.act:Plugin'},
        },
    )

    assert response.status_code == 400
    assert 'Protected field' in response.json()['error']
    assert stream.stops == 0
    assert runner.started == []
    assert service.store.all() == []


def test_launch_record_confirmed_stops_preview(tmp_path):
    client, service, runner, stream = build(tmp_path)

    response = client.post(
        '/api/launch', json={'action': 'record', 'policy': 'bc', 'confirm': True}
    )

    assert response.status_code == 200
    job = response.json()
    assert job['action'] == 'record'
    assert stream.stops == 1
    assert runner.started == [job['id']]
    assert job['gripper']


def test_gripper_allowed_for_running_record_job(tmp_path):
    client, service, runner, _ = build(tmp_path)
    target = tmp_path / 'gripper.txt'
    write_job(service, 'rec001', status='running', output=tmp_path / 'output', gripper=str(target))
    runner.active.add('rec001')

    response = client.post('/api/jobs/rec001/gripper', json={'command': 'close'})

    assert response.status_code == 200
    assert response.json() == {'ok': True, 'command': 'close', 'file': str(target)}
    assert target.read_text().strip() == 'close'


def test_gripper_rejected_for_finished_record_job(tmp_path):
    client, service, runner, _ = build(tmp_path)
    target = tmp_path / 'gripper.txt'
    write_job(service, 'rec002', status='completed', output=tmp_path / 'output',
              gripper=str(target))

    response = client.post('/api/jobs/rec002/gripper', json={'command': 'open'})

    assert response.status_code == 400
    assert '已结束' in response.json()['error']
    assert not target.exists()


def test_gripper_rejected_for_non_record_job(tmp_path):
    client, service, runner, _ = build(tmp_path)
    target = tmp_path / 'gripper.txt'
    write_job(service, 'train001', action='train', status='running',
              output=tmp_path / 'output', gripper=str(target))
    runner.active.add('train001')

    response = client.post('/api/jobs/train001/gripper', json={'command': 'open'})

    assert response.status_code == 400
    assert '数据采集' in response.json()['error']
    assert not target.exists()


def test_gripper_missing_job_returns_404(tmp_path):
    client, _, _, _ = build(tmp_path)
    assert client.post('/api/jobs/missing/gripper', json={'command': 'open'}).status_code == 404


def test_evaluate_job_keeps_trials_and_isolated_output(tmp_path):
    client, service, runner, _ = build(tmp_path)
    trials = tmp_path / 'trials.json'
    trials.write_text('[{"success": true}, {"success": false}]')

    first = client.post(
        '/api/launch', json={'action': 'evaluate', 'policy': 'bc', 'trials': str(trials)}
    )
    second = client.post(
        '/api/launch', json={'action': 'evaluate', 'policy': 'bc', 'trials': str(trials)}
    )

    assert first.status_code == 200 and second.status_code == 200
    jobs = [first.json(), second.json()]
    for job in jobs:
        command = job['command']
        assert command[3] == 'ilbench.evaluate'
        assert str(trials.resolve()) in command
        assert 'logging.output=' + job['output'] in command
    assert jobs[0]['output'] != jobs[1]['output']
    assert jobs[0]['output'].endswith('/output')


def test_jobs_filter_and_pagination(tmp_path):
    client, service, _, _ = build(tmp_path)
    write_job(service, 'job1', action='train', status='completed', created=1.0)
    write_job(service, 'job2', action='train', status='running', created=2.0)
    write_job(service, 'job3', action='record', status='completed', created=3.0)
    write_job(service, 'job4', action='inference', status='failed', created=4.0)

    plain = client.get('/api/jobs')
    assert plain.status_code == 200
    assert isinstance(plain.json(), list)
    assert [job['id'] for job in plain.json()] == ['job4', 'job3', 'job2', 'job1']

    filtered = client.get('/api/jobs', params={'action': 'train'}).json()
    assert [job['id'] for job in filtered] == ['job2', 'job1']

    page = client.get('/api/jobs', params={'limit': 2, 'offset': 0}).json()
    assert page['total'] == 4
    assert page['limit'] == 2
    assert page['offset'] == 0
    assert [job['id'] for job in page['items']] == ['job4', 'job3']

    page = client.get('/api/jobs', params={'limit': 2, 'offset': 2}).json()
    assert [job['id'] for job in page['items']] == ['job2', 'job1']

    combined = client.get(
        '/api/jobs', params={'status': 'completed', 'limit': 10, 'offset': 0}
    ).json()
    assert combined['total'] == 2
    assert [job['id'] for job in combined['items']] == ['job3', 'job1']

    by_policy = client.get('/api/jobs', params={'policy': 'bc', 'limit': 10}).json()
    assert by_policy['total'] == 4


def test_jobs_rejects_unknown_filter(tmp_path):
    client, _, _, _ = build(tmp_path)
    assert client.get('/api/jobs', params={'action': 'bogus'}).status_code == 400
    assert client.get('/api/jobs', params={'status': 'bogus'}).status_code == 400


def test_record_phase_tokens_disable_priority_and_no_second_camera(tmp_path):
    import json
    import os
    from ilbench.runtime.record_session import frame_path

    client, service, runner, _ = build(tmp_path)
    job = service.launch('record', confirm=True)
    ident = job['id']
    folder = service.store.folder(ident)
    url = f'/api/jobs/{ident}/record'
    assert client.get(url).json()['phase'] == 'starting'
    assert client.post(url, json={'action': 'hold'}).status_code == 400
    assert client.get('/api/cameras/scan').status_code == 409
    assert client.post('/api/cameras/test', json={'device': 'fake'}).status_code == 409

    def phase(name):
        (folder / 'control_state.json').write_text(json.dumps({'phase': name, 'token': name}))

    phase('active')
    camera = client.get(url).json()['cameras'][0]
    frame = frame_path(folder, camera)
    frame.write_bytes(b'jpeg')
    endpoint = f'/api/jobs/{ident}/frame'
    assert client.get(endpoint, params={'camera': camera}).content == b'jpeg'
    assert client.get(endpoint, params={'camera': '../job.json'}).status_code == 404
    os.utime(frame, (0, 0))
    assert client.get(endpoint, params={'camera': camera}).status_code == 404
    assert client.post(url, json={'action': 'hold', 'token': 'active'}).is_success
    assert client.post(f'/api/jobs/{ident}/gripper', json={'command': 'open'}).status_code == 400
    phase('holding')
    for body in [{'action': 'return', 'token': 'holding'}, {'action': 'return', 'token': 'active', 'confirm': True}]:
        assert client.post(url, json=body).status_code == 400
    request = {'action': 'return', 'token': 'holding', 'confirm': True}
    assert client.post(url, json=request).is_success
    assert json.loads((folder / 'control.json').read_text())['action'] == 'return'
    phase('returning')
    assert client.post(url, json={'action': 'cancel', 'token': 'holding'}).status_code == 400
    assert client.post(url, json={'action': 'cancel', 'token': 'returning'}).is_success
    assert json.loads((folder / 'control.json').read_text())['action'] == 'cancel'
    phase('holding')
    assert client.post(url, json={'action': 'disable'}).is_success
    assert (folder / 'disable').exists()
    assert client.post(url, json=request).status_code == 400
    runner.stop(ident)
    assert client.get(url).json()['phase'] == 'ended'
    assert client.post(url, json={'action': 'disable'}).status_code == 400


def test_episode_commands_cannot_cross_phases_or_override_hold(tmp_path):
    import json
    client, service, runner, _ = build(tmp_path)
    job = service.launch('record', confirm=True)
    folder = service.store.folder(job['id'])
    url = f"/api/jobs/{job['id']}/record"
    (folder / 'control_state.json').write_text(json.dumps(dict(phase='active', token='active')))
    progress = dict(stage='recording', token='first', episode=4, index=1, total=5)
    (folder / 'progress.json').write_text(json.dumps(progress))
    assert client.get(url).json()['progress'] == progress
    for action, key in [('next', 'right'), ('retry', 'left'), ('finish', 'esc')]:
        assert client.post(url, json=dict(action=action, token='active')).status_code == 400
        assert client.post(url, json=dict(action=action, token='first')).is_success
        assert json.loads((folder / 'episode_command.json').read_text())['key'] == key
        assert not (folder / 'control.json').exists()
    assert client.post(url, json=dict(action='hold', token='active')).is_success
    assert client.post(url, json=dict(action='next', token='first')).status_code == 400
    runner.stop(job['id'])
