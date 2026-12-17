import json

from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.jobs.logs import LogReader, file_size
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService


def make_client(tmp_path, status='completed', action='train'):
    store = JobStore(tmp_path / 'jobs')
    folder = store.folder('job001')
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / 'output'
    output.mkdir()
    store.write({
        'id': 'job001',
        'action': action,
        'policy': 'bc',
        'status': status,
        'created': 1.0,
        'command': ['python', '-m', 'ilbench.train'],
        'output': str(output),
    })
    return TestClient(create_app(JobService(store=store)), base_url="http://127.0.0.1"), folder


def test_log_reader_decodes_split_multibyte(tmp_path):
    path = tmp_path / 'console.log'
    text = '采集完成：第 1 帧\n训练损失 0.12\n'
    path.write_bytes(text.encode())

    reader = LogReader(path, limit=1)
    try:
        chunks = []
        while True:
            chunk = reader.read()
            if not chunk:
                break
            chunks.append(chunk)
        assert ''.join(chunks) == text
        assert '\ufffd' not in ''.join(chunks)
    finally:
        reader.close()


def test_log_reader_resumes_from_offset(tmp_path):
    path = tmp_path / 'console.log'
    path.write_text('第一段\n', encoding='utf-8')
    size = file_size(path)

    reader = LogReader(path, offset=size)
    try:
        assert reader.read() == ''
        path.write_text('第一段\n第二段\n', encoding='utf-8')
        assert reader.read() == '第二段\n'
        assert reader.read() == ''
    finally:
        reader.close()


def test_log_reader_restarts_when_file_shrinks(tmp_path):
    path = tmp_path / 'console.log'
    path.write_text('一长段旧日志内容\n', encoding='utf-8')
    reader = LogReader(path)
    try:
        assert '旧日志' in reader.read()
        path.write_text('新\n', encoding='utf-8')
        assert reader.read() == '新\n'
    finally:
        reader.close()


def test_detail_returns_real_log_size(tmp_path):
    client, folder = make_client(tmp_path)
    text = 'x' * 70000 + '中文结尾\n'
    (folder / 'console.log').write_bytes(text.encode())

    response = client.get('/api/detail', params={'id': 'job001'})
    assert response.status_code == 200
    data = response.json()

    assert data['log_size'] == len(text.encode())
    assert data['log_size'] > len(data['log'].encode())
    assert data['log'].endswith('中文结尾\n')
    assert '\ufffd' not in data['log']


def test_stream_starts_at_offset_without_duplicates(tmp_path):
    client, folder = make_client(tmp_path)
    log = folder / 'console.log'
    body = '第一行\n第二行：采集完成\n'
    log.write_bytes(body.encode())
    size = file_size(log)

    idle = client.get('/api/jobs/job001/logs', params={'offset': size})
    assert idle.status_code == 200
    assert '"chunk"' not in idle.text
    assert 'event: end' in idle.text

    with log.open('a', encoding='utf-8') as handle:
        handle.write('追加一行\n')

    tail_only = client.get('/api/jobs/job001/logs', params={'offset': size})
    assert tail_only.status_code == 200
    assert tail_only.text.count('"chunk"') == 1
    chunk_line = [line for line in tail_only.text.splitlines() if line.startswith('data: ')]
    payload = json.loads(chunk_line[0][len('data: '):])
    assert payload['chunk'] == '追加一行\n'
    assert '第一行' not in tail_only.text


def test_stream_missing_job_returns_404(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.get('/api/jobs/missing/logs').status_code == 404


def test_stream_sends_bounded_metric_snapshot_before_end(tmp_path):
    client, folder = make_client(tmp_path)
    path = folder / 'output' / 'metrics.jsonl'
    path.write_text('{"loss": 2}\n' * 8000 + '{"loss": 1}\n')

    events = client.get('/api/jobs/job001/logs').text.split('\n\n')
    assert events[0].startswith('event: metrics\ndata: ')
    points = json.loads(events[0].split('data: ', 1)[1])
    assert points[-1] == {'loss': 1}
    assert 0 < len(points) < 8001
    assert events[1].startswith('event: end')
    assert len(client.get('/api/detail?id=job001').json()['metrics']) == 8001
