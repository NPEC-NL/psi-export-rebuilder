from pathlib import Path
import json

from psi_export_rebuilder.reporting.run_report import RunReportBuilder, describe_path, write_run_report


def test_write_run_report_json_and_md(tmp_path: Path):
    data_dir = tmp_path / 'data'
    data_dir.mkdir()
    (data_dir / 'a.txt').write_text('hello', encoding='utf-8')

    rep = {
        'run_name': 'demo',
        'created_utc': '2026-01-01T00:00:00+00:00',
        'status': 'ok',
        'steps': [
            {'name': 'step1', 'status': 'ok', 'duration_sec': 1.23, 'details': {'data': describe_path(data_dir)}}
        ],
        'outputs': {'data_dir': describe_path(data_dir)},
        'resource_end': {'max_rss_kb': 1234},
    }
    paths = write_run_report(rep, tmp_path / 'report')
    assert paths['json'].exists()
    assert paths['md'].exists()
    payload = json.loads(paths['json'].read_text(encoding='utf-8'))
    assert payload['run_name'] == 'demo'
    md = paths['md'].read_text(encoding='utf-8')
    assert '# Run report: demo' in md
    assert '## Steps' in md
    assert 'data_dir' in md


def test_run_report_builder_collects_steps(tmp_path: Path):
    builder = RunReportBuilder('example_run', tmp_path, inputs={'x': '1'}, settings={'mode': 'test'})
    with builder.step('prepare') as details:
        details['answer'] = 42
    builder.add_path_output('workspace', tmp_path)
    paths = builder.finish(status='ok')
    report = json.loads(paths['json'].read_text(encoding='utf-8'))
    assert report['status'] == 'ok'
    assert report['steps'][0]['name'] == 'prepare'
    assert report['steps'][0]['details']['answer'] == 42
    assert report['outputs']['workspace']['exists'] is True


def test_merge_run_reports(tmp_path: Path):
    from psi_export_rebuilder.reporting.run_report import load_run_report, merge_run_reports

    base = RunReportBuilder('run', tmp_path / 'r1', settings={'a': 1})
    with base.step('stage1') as d:
        d['x'] = 1
    p1 = base.finish(status='waiting_for_review')

    cont = RunReportBuilder('run', tmp_path / 'r2', settings={'b': 2})
    with cont.step('stage2') as d:
        d['y'] = 2
    p2 = cont.finish(status='ok')

    merged = merge_run_reports(load_run_report(p1['json']), load_run_report(p2['json']), mode='stage2')
    assert len(merged['steps']) == 2
    assert merged['settings']['a'] == 1
    assert merged['settings']['b'] == 2
    assert merged['status'] == 'ok'
