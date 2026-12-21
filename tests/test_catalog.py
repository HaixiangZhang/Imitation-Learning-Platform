from ilbench.data import catalog


def test_scan_and_preview_legacy_dataset(tmp_path):
    data = tmp_path / 'data'
    root = data / 'recordings' / 'demo'
    meta = root / 'meta'
    meta.mkdir(parents=True)
    info = meta / 'info.json'
    info.write_text('{"fps": 30}')
    (meta / 'episodes.jsonl').write_text('{}\n\n{}\n')
    (meta / 'tasks.jsonl').write_text('bad\n{"task":"pick"}\n')
    entry, = catalog.scan(data, tmp_path)['datasets']
    assert entry['path'] == 'data/recordings/demo'
    assert entry['fps'] == 30
    assert entry['delete_revision']
    preview = catalog.preview(root)
    assert preview['tasks'] == ['pick']
    assert {'label': 'episodes', 'value': '2'} in preview['stats']
    info.rename(meta / 'old.json')
    info.write_text('{')
    assert catalog.delete_revision(data, root) != entry['delete_revision']
    assert '无法解析' in catalog.preview(root)['message']


def test_missing_data_and_linked_metadata(tmp_path):
    data = tmp_path / 'data'
    assert not catalog.scan(data, tmp_path)['exists']
    meta = data / 'demo' / 'meta'
    meta.mkdir(parents=True)
    external = tmp_path / 'outside.json'
    external.write_text('{}')
    (meta / 'info.json').symlink_to(external)
    entry, = catalog.scan(data, tmp_path)['datasets']
    assert entry['delete_revision'] is None
