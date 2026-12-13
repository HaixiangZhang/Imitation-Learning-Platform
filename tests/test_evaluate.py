import json

import pytest

from ilbench.evaluate import main, summarize


def test_summarize_counts_trials_and_success_rate():
    assert summarize([{'success': True}, {'success': False}]) == {'trials': 2, 'success_rate': 0.5}


@pytest.mark.parametrize('rows', [[], [{'success': 1}], [{'success': True}, {'success': 'yes'}]])
def test_summarize_requires_boolean_outcomes(rows):
    with pytest.raises(ValueError):
        summarize(rows)


def test_main_writes_result_and_keeps_stdout(tmp_path, capsys):
    trials = tmp_path / 'trials.json'
    trials.write_text(json.dumps([{'success': True}, {'success': False}, {'success': True}]))

    assert main([str(trials), f'logging.output={tmp_path}']) == 0

    data = json.loads((tmp_path / 'result.json').read_text())
    assert data['action'] == 'evaluate'
    assert data['status'] == 'success'
    assert data['metrics']['trials'] == 3
    assert data['metrics']['success_rate'] == pytest.approx(2 / 3)
    assert data['artifacts'][0]['path'] == str(trials)
    assert 'success_rate' in capsys.readouterr().out


def test_main_writes_failed_result_for_invalid_trials(tmp_path):
    trials = tmp_path / 'trials.json'
    trials.write_text(json.dumps([{'success': 'yes'}]))

    with pytest.raises(ValueError):
        main([str(trials), f'logging.output={tmp_path}'])

    data = json.loads((tmp_path / 'result.json').read_text())
    assert data['action'] == 'evaluate'
    assert data['status'] == 'failed'
    assert 'explicit boolean' in data['summary']
