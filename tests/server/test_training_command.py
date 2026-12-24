from ilbench.config import load


def test_studio_command_round_trip_keeps_teacher_and_gpu_settings():
    from ilbench.server.services.job_service import build_command

    overrides = {
        'train.gpu_count': 2, 'train.device': 'cuda', 'train.batch_size': 12,
        'train.distill_teacher': 'outputs/teacher run/bc.pt', 'train.distill_weight': 0.4,
    }
    argv, display = build_command('train', 'bc', overrides)
    train = load(argv[argv.index('ilbench.train') + 1:]).train
    assert train.gpu_count == 2 and train.batch_size == 12
    assert train.distill_weight == 0.4 and train.distill_teacher == 'outputs/teacher run/bc.pt'
    assert 'train.gpu_count=2' in display


def test_studio_api_validates_sharding_and_round_trips_single_sample(tmp_path):
    from fastapi.testclient import TestClient

    from ilbench.server.app import create_app
    from ilbench.server.jobs.runner import Runner
    from ilbench.server.jobs.store import JobStore
    from ilbench.server.services.job_service import JobService

    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    client = TestClient(create_app(service), base_url='http://127.0.0.1')
    overrides = {
        'train.model_sharding': True, 'train.gpu_count': 2, 'train.device': 'cuda', 'train.batch_size': 1,
    }
    payload = {'policy': 'smolvla', 'overrides': overrides}
    validated = client.post('/api/validate', json=payload)
    assert validated.status_code == 200
    assert validated.json()['train']['model_sharding'] is True
    response = client.post('/api/command', json={'action': 'train', **payload})
    assert response.status_code == 200
    argv = response.json()['argv']
    train = load(argv[argv.index('ilbench.train') + 1:]).train
    assert train.model_sharding is True and train.gpu_count == 2 and train.batch_size == 1
    for invalid in ({'train.resume': 'train_config.json'}, {'+train.extra.num_workers': 1},
                    {'train.gpu_count': 1}, {'train.model_sharding': 'true'}):
        bad = {**payload, 'overrides': {**overrides, **invalid}}
        assert client.post('/api/validate', json=bad).status_code == 400
        assert client.post('/api/command', json={'action': 'train', **bad}).status_code == 400
