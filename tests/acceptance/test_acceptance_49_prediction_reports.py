"""A49 prediction-first bilingual reports and read-only old-run rebuilding."""
import base64
import hashlib
import json
import math
import re
from pathlib import Path

import polars as pl
import pytest

from bfbt.application.multifactor import run_multifactor
from bfbt.application.multifactor_reports import rebuild_multifactor_reports
from bfbt.artifacts.multifactor import inventory
from bfbt.reports.multifactor import write_multifactor_reports, _value, LABELS, _diagnostics
from bfbt.research.multifactor.panel import MultifactorError
from test_acceptance_47_multifactor import make_panel, spec, START
from datetime import timedelta


@pytest.fixture(scope='module')
def study(tmp_path_factory):
    root=tmp_path_factory.mktemp('a49')
    study_spec,panel=make_panel(root,spec(validation_start=START+timedelta(days=1),holdout_start=START+timedelta(days=2)))
    m=run_multifactor(study_spec,panel,root/'studies',allow_research=True,allow_write=True)
    return root/'studies'/m['run_id']


def raw_payload(html):
    b64=re.search(r'data:application/json;base64,([^\"]+)',html).group(1)
    return json.loads(base64.b64decode(b64))


def test_old_run_rebuild_keeps_all_bytes_and_never_calls_training_or_matrix(study,tmp_path,monkeypatch):
    import bfbt.application.multifactor as training
    import bfbt.application.multifactor_portfolio as portfolio
    def forbidden(*args,**kwargs):raise AssertionError('renderer attempted research')
    monkeypatch.setattr(training,'run_fold',forbidden)
    monkeypatch.setattr(portfolio,'run_fast_matrix',forbidden)
    before=inventory(study,exclude=())
    result=rebuild_multifactor_reports(study,tmp_path/'reports',allow_write=True)
    assert inventory(study,exclude=())==before
    out=Path(result['directory']);assert out.parent==tmp_path/'reports'
    manifest=json.loads((out/'manifest.json').read_text())
    assert manifest['provenance']['source_manifest_sha256']==hashlib.sha256((study/'manifest.json').read_bytes()).hexdigest()
    assert (out/'report.html').read_bytes()==(out/'report.en.html').read_bytes()
    again=rebuild_multifactor_reports(study,tmp_path/'reports',allow_write=True)
    assert again['reused'] and again['report_id']==result['report_id']


def test_overall_phase_and_fold_tables_use_their_own_recorded_scope(study,tmp_path):
    result=rebuild_multifactor_reports(study,tmp_path,allow_write=True)
    page=(Path(result['directory'])/'report.zh-CN.html').read_text()
    data=raw_payload(page)
    assert data['metrics']==pl.read_parquet(study/'metrics_summary.parquet').to_dicts()
    assert data['phases']==pl.read_parquet(study/'metrics_by_phase.parquet').to_dicts()
    assert data['fold_metrics']==pl.read_parquet(study/'metrics_by_fold.parquet').to_dicts()
    for language in ('en','zh-CN'):
        page=(Path(result['directory'])/f'report.{language}.html').read_text()
        assert page.index('id="overall"')<page.index('id="phase"')<page.index('id="folds"')<page.index('id="comparison"')<page.index('id="coef"')
    assert '相对训练均值的误差改善' in page or 'Error improvement vs training mean' in page


@pytest.mark.parametrize('language',['en','zh-CN'])
def test_units_negative_r2_pooled_rmse_and_equal_weight_are_exact(language):
    t=LABELS[language]
    row={'method':'ols','mse':.09,'mae':.25435361,'r2_test_mean':-.01903473,'skill_vs_train_mean':.00407120}
    assert _value(row,'rmse',t,language)=='30'
    assert _value(row,'mse',t,language)=='0.09'
    assert _value(row,'mae',t,language)=='25.44'
    assert _value(row,'r2_test_mean',t,language)=='-0.01903'
    assert _value(row,'skill_vs_train_mean',t,language)=='0.4071'
    row['method']='equal_weight'
    for k in ('mse','mae','rmse','r2_test_mean','skill_vs_train_mean'):
        assert _value(row,k,t,language)==t['na']
    assert _value({'mse':None},'rmse',t,language)==t['not_recorded']


def test_sealed_holdout_never_opens_predictions_labels_or_coefficient_files(study,tmp_path,monkeypatch):
    import bfbt.reports.multifactor as report
    original=report.pq.ParquetFile
    def guarded(path,*args,**kwargs):
        assert 'fold-0002' not in str(path)
        return original(path,*args,**kwargs)
    monkeypatch.setattr(report.pq,'ParquetFile',guarded)
    out=rebuild_multifactor_reports(study,tmp_path,allow_write=True)
    page=(Path(out['directory'])/'report.zh-CN.html').read_text()
    assert '未开启' in page and '封存留出' in page
    raw=raw_payload(page)
    assert not any(d.get('phase')=='holdout' for d in raw['fold_metrics'])
    assert any(f['status']=='sealed' for f in raw['folds'])


def test_diagnostics_use_all_scored_rows_and_sample_only_figure(study,tmp_path):
    result=rebuild_multifactor_reports(study,tmp_path,allow_write=True)
    data=raw_payload((Path(result['directory'])/'report.en.html').read_text())
    by={(r['set'],r['method']):r for r in data['metrics']}
    for diag in data['diagnostics']:
        assert diag['count']==by[(diag['set'],diag['method'])]['numeric_count']
        assert len(diag['sample'])<=256
        assert sum(r['count'] for r in diag['residual_bins'])==diag['count']
        assert sum(r['count'] for r in diag['tail_bins'])==diag['count']
        assert sum(r['share'] or 0 for r in diag['tail_bins'])==pytest.approx(100)
        assert diag['method']!='equal_weight'
    assert data['training_metrics']=='not_recorded'
    assert 'Training R² / training error: not recorded' in (Path(result['directory'])/'report.en.html').read_text()


def test_deterministic_scatter_html_and_raw_precision(study,tmp_path):
    first=rebuild_multifactor_reports(study,tmp_path/'first',allow_write=True)
    second=rebuild_multifactor_reports(study,tmp_path/'second',allow_write=True)
    for language in ('en','zh-CN'):
        a=(Path(first['directory'])/f'report.{language}.html').read_bytes()
        b=(Path(second['directory'])/f'report.{language}.html').read_bytes()
        assert a==b
        assert b'<script' not in a and b'https://' not in a
        assert b'y1=' in a  # y=x reference, no external plotting dependency.


def test_study_verification_denies_tampered_inputs_and_output_inside_old_run(study,tmp_path):
    with pytest.raises(MultifactorError,match='NOT_AUTHORIZED'):
        rebuild_multifactor_reports(study,tmp_path)
    with pytest.raises(MultifactorError,match='SOURCE_RUN'):
        rebuild_multifactor_reports(study,study/'reports',allow_write=True)
    import shutil
    clone=tmp_path/study.name;shutil.copytree(study,clone)
    (clone/'summary.json').write_text('{}')
    with pytest.raises(MultifactorError,match='TAMPERED'):
        rebuild_multifactor_reports(clone,tmp_path/'reports',allow_write=True)


def test_html_text_svg_and_download_are_safe_for_malicious_values(tmp_path):
    bad='</script><img src=x onerror="alert(1)">&\u2028'
    summary={'status':bad,'run_id':bad,'metrics':[{'set':bad,'method':'ols','mse':None,'mean_ic':None}]}
    write_multifactor_reports(tmp_path,summary,[])
    for language in ('en','zh-CN'):
        page=(tmp_path/f'report.{language}.html').read_text()
        assert '<img src=x' not in page and '<script' not in page
        assert '&lt;img' in page
        assert raw_payload(page)['summary']['run_id']==bad
        assert 'Not recorded' in page or '未记录' in page


def test_missing_old_diagnostics_do_not_retrain_or_synthesize_zero_errors(tmp_path):
    summary={'status':'succeeded','run_id':'mf-fixture','metrics':[{'set':'base','method':'ols','mean_rank_ic':None}]}
    folds=[{'fold':0,'phase':'dev','status':'blocked','reason':'INSUFFICIENT_TRAINING'}]
    write_multifactor_reports(tmp_path,summary,folds,verified_files={})
    data=raw_payload((tmp_path/'report.en.html').read_text())
    assert data['diagnostics']==[] and data['training_metrics']=='not_recorded'
    assert '训练样本不足' in (tmp_path/'report.zh-CN.html').read_text()


def test_new_report_cli_has_no_research_requirement():
    from rich.text import Text
    from typer.testing import CliRunner
    from bfbt.cli import app

    result = CliRunner().invoke(app, ["research", "multifactor", "report-rebuild", "--help"])
    assert result.exit_code == 0
    # Typer can style individual parts of an option name on a color terminal.
    help_text = Text.from_ansi(result.output).plain
    assert "--allow-write" in help_text
    assert "--allow-research" not in help_text


def test_report_metric_table_budget_is_checked_from_metadata(tmp_path,monkeypatch):
    from bfbt.reports.multifactor import _rows
    path=tmp_path/'metrics.parquet';pl.DataFrame({'x':[1,2]}).write_parquet(path)
    monkeypatch.setattr(pl,'read_parquet',lambda *a,**k: (_ for _ in ()).throw(AssertionError('collect before gate')))
    with pytest.raises(ValueError,match='REPORT_TABLE_ROW_BUDGET'):_rows(path,1)


def test_matrix_link_requires_verified_source_lineage(study,tmp_path):
    from test_acceptance_47_multifactor import _draft
    from bfbt.application.multifactor_portfolio import freeze_portfolio,run_reviewed_matrix
    choice,draft=_draft(tmp_path)
    frozen=freeze_portfolio(draft,choice,tmp_path/'reviews',reviewer='fixture',rationale='fixed synthetic rule',reviewed_at=START,allow_write=True)
    matrix=run_reviewed_matrix(frozen,tmp_path/'matrix',allow_research=True,allow_write=True)
    matrix_dir=tmp_path/'matrix'/matrix.run_id
    report=rebuild_multifactor_reports(Path(draft['source_study']),tmp_path/'reports',allow_write=True,matrix_run=matrix_dir)
    page=(Path(report['directory'])/'report.zh-CN.html').read_text()
    assert matrix.run_id in page and '已校验并关联' in page
    source=json.loads((Path(report['directory'])/'source.json').read_text())
    assert source['matrix_run_id']==matrix.run_id
    with pytest.raises(MultifactorError,match='MATRIX_LINK_STUDY_MISMATCH'):
        rebuild_multifactor_reports(study,tmp_path/'other',allow_write=True,matrix_run=matrix_dir)
