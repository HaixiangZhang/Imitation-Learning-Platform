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
