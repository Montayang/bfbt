"""A50: one saved-result publisher and safe interactive Quick Research view."""
import json
import math
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import pytest
from typer.testing import CliRunner

from bfbt.application.quick_reports import (
    load_saved_quick, publish_quick_reports, publish_quick_results,
    publish_saved_quick_diagnostics,
)
from bfbt.artifacts.multifactor import inventory, write_json
from bfbt.cli import app
from bfbt.data.hashing import sha256_file
from bfbt.reports.quick import (
    INTERACTION_SCRIPT, columns_for, horizon_value, json_for_html,
    normalize_quick_row, render_quick_report, summary_rows,
)
from bfbt.reports.research_study import render_quick_only_study_report


def row(**extra):
    return {'period':'2026-01','bar_interval':'15m','factor_code':'library.F1',
            'factor_version':'v2','library_release':'native-v10','horizon':'1d',
            'mean_rank_ic':.041234567,'rank_ic_ir':.2,'factor_coverage':.97,**extra}


def payload(page):
    return json.loads(re.search(r'<script id="qr-data" type="application/json">(.*?)</script>',page,re.S).group(1))


def source_file(root, results=None):
    root.mkdir(parents=True,exist_ok=True)
    source=root/'summary.json'
    write_json(source,{'study_id':'generic-library-study','status':'succeeded',
                       'results':results if results is not None else [row()]})
    return source


@pytest.mark.parametrize(('input','expected'),[
    ({'horizon':'1d'},'1d'),({'horizon':'6h'},'6h'),
    ({'horizon_bars':24},'24 bars'),({'horizon':24},None),
    ({'horizon':'24'},None),({},None),
    ({'prediction_horizon':{'value':12,'unit':'hours'}},'12 hours'),
    ({'prediction_horizon':{'value':float('inf'),'unit':'hours'}},None),
])
def test_horizon_units_are_recorded_never_inferred(input,expected):
    assert horizon_value(input)[0]==expected


def test_missing_nonfinite_invalid_zero_and_direction_metrics_remain_distinct():
    result=normalize_quick_row(row(mean_rank_ic=0,rank_ic_ir=float('nan'),
        q5_minus_q1=float('inf'),mean_rank_ic_direction_adjusted=.12,
        expected_direction_quantile_spread=-.01,mean_rank_turnover='invalid'),study_id='s')
    assert result['mean_rank_ic']==0
    assert result['rank_ic_ir'] is result['quantile_spread'] is result['mean_rank_turnover'] is None
    assert result['direction_rank_ic']==.12 and result['direction_spread']==-.01
    assert 'direction_rank_ic' in columns_for([result])
    sealed=normalize_quick_row(row(opened=False),study_id='s')
    assert sealed['mean_rank_ic'] is None and sealed['status']=='sealed'
    assert sealed['unavailable_reasons']['mean_rank_ic']=='SEALED_NOT_OPENED'
    with pytest.raises(ValueError,match='METRICS_MUST_BE_MAPPING'):
        normalize_quick_row(row(metrics=[1]),study_id='s')


def test_library_versions_and_batch_identities_do_not_collapse():
    rows=summary_rows({'study_id':'s','results':[row(),row(factor_version='v3'),row(library_release='v11')]})
    assert len({r['id'] for r in rows})==3
    assert 'native-v10' in rows[0]['search']
    with pytest.raises(ValueError,match='DUPLICATE_QUICK_RESULT_ID'):
        summary_rows({'results':[row(),row()]})


def test_monthly_adapter_preserves_duration_and_raw_direction_basis():
    rows=summary_rows({'study_id':'old','policy':{'factor_interval':'15m'},'months':{
        '2026-01':{'role':'validation','factors':{'F1':{'quick_research':{
            '1d':{'mean_rank_ic_direction_adjusted':.12,'factor_coverage':.9}}}}}}})
    assert rows[0]['horizon']=='1d' and rows[0]['interval']=='15m'
    assert rows[0]['mean_rank_ic'] is None and rows[0]['direction_rank_ic']==.12
    assert rows[0]['id']=='old|2026-01|F1|1d'


def test_old_artifacts_retained_new_report_is_reusable_and_tamper_detected(tmp_path,monkeypatch):
    import bfbt.research.evaluator as evaluator
    monkeypatch.setattr(evaluator,'evaluate_factor',lambda *a,**k:pytest.fail('factor recomputed'))
    source=source_file(tmp_path/'old')
    (source.parent/'quick_research.html').write_text('historic report')
    before=inventory(source.parent,exclude=())
    result=publish_quick_reports(source,tmp_path/'reports',allow_write=True)
    assert inventory(source.parent,exclude=())==before
    out=Path(result['directory'])
    assert (out/'input.json').read_bytes()==source.read_bytes()
    assert (out/'quick_research.html').read_bytes()==(out/'quick_research.en.html').read_bytes()
    assert publish_quick_reports(source,tmp_path/'reports',allow_write=True)['reused']
    # A normalized view is sufficient to rebuild, with the same numerical cells and units.
    rebuilt=publish_quick_reports(out,tmp_path/'new',allow_write=True)
    first=payload((out/'quick_research.html').read_text())['rows']
    second=payload(Path(rebuilt['report']).read_text())['rows']
    assert [(r['id'],r['horizon'],r['mean_rank_ic']) for r in first]==[(r['id'],r['horizon'],r['mean_rank_ic']) for r in second]
    (out/'quick_research.en.html').write_text('tampered')
    with pytest.raises(ValueError,match='TAMPERED'):
        publish_quick_reports(source,tmp_path/'reports',allow_write=True)


def test_producer_and_compatibility_entry_generate_reports_automatically(tmp_path):
    result=publish_quick_results({'study_id':'native','results':[row()]},tmp_path/'published',allow_write=True)
    assert Path(result['report']).is_file()
    saved=source_file(tmp_path/'legacy')
    report=render_quick_only_study_report(saved.parent)
    assert report.parent.parent==tmp_path/'reports'
    assert not (saved.parent/'quick_research.html').exists()


def test_cli_requires_explicit_write_and_rebuilds_without_factors(tmp_path):
    source=source_file(tmp_path/'saved');output=tmp_path/'reports'
    runner=CliRunner()
    denied=runner.invoke(app,['research','quick-publish',str(source),'--output-root',str(output)])
    assert denied.exit_code==2 and not output.exists()
    for command in ('quick-publish','quick-report-rebuild'):
        result=runner.invoke(app,['research',command,str(source),'--output-root',str(output),'--allow-write'])
        assert result.exit_code==0,result.output
        assert Path(json.loads(result.output)['report']).is_file()


def diagnostics(root):
    root.mkdir()
    t=datetime(2026,1,1,tzinfo=timezone.utc)
    times=[t+timedelta(hours=i) for i in range(3)]
    frames={
        'ic':pl.DataFrame({'timestamp':times,'ic':[.1,.2,.3],'rank_ic':[.2,-.1,None]}),
        'quantile_returns':pl.DataFrame({'timestamp':[times[0],times[0],times[1],times[1],times[2]],
            'quantile':[1,5,1,5,1],'mean_forward_return':[.01,.04,-.02,.02,.1]}),
        'coverage':pl.DataFrame({'timestamp':times,'eligible_count':[10,30,10],'valid_factor_count':[10,15,0]}),
        'turnover':pl.DataFrame({'timestamp':times,'rank_turnover':[.1,None,.3]}),
    }
    paths={}
    for name,frame in frames.items():
        path=root/f'{name}.parquet';frame.write_parquet(path);paths[name]=path
    return paths


def test_native_saved_diagnostics_are_aggregated_without_factor_execution(tmp_path):
    tables=diagnostics(tmp_path/'native');before=inventory(tmp_path/'native',exclude=())
    result=publish_saved_quick_diagnostics(tables,row(quantiles=5),tmp_path/'reports',allow_write=True)
    r=payload(Path(result['report']).read_text())['rows'][0]
    assert r['mean_rank_ic']==pytest.approx(.05)
    assert r['rank_ic_ir']==pytest.approx(.05/math.sqrt(.045))
    assert r['timestamps']==2 and r['rank_ic_positive_fraction']==.5
    assert r['quantile_spread']==pytest.approx(.035) # complete top/bottom dates only
    assert r['factor_coverage']==.5 # weighted by eligible observations
    assert r['mean_rank_turnover']==pytest.approx(.2)
    assert inventory(tmp_path/'native',exclude=())==before
    provenance=json.loads((Path(result['directory'])/'source.json').read_text())
    assert len(provenance['sources'])==5


def test_native_explicit_period_filters_and_zero_variance_ir(tmp_path):
    tables=diagnostics(tmp_path/'native')
    result=publish_saved_quick_diagnostics(tables,row(quantiles=5,period_start='2026-01-01T00:00:00Z',
        period_end='2026-01-01T01:00:00Z'),tmp_path/'reports',allow_write=True)
    r=payload(Path(result['report']).read_text())['rows'][0]
    assert r['timestamps']==1 and r['rank_ic_ir'] is None
    assert r['mean_rank_ic']==.2


def test_native_scope_and_quantile_duplicates_fail_closed(tmp_path):
    tables=diagnostics(tmp_path/'native')
    with pytest.raises(ValueError,match='UTC_DIAGNOSTIC_PERIOD_REQUIRED'):
        publish_saved_quick_diagnostics(tables,row(period_start='2026-01-01'),tmp_path/'reports',allow_write=True)
    path=tables['quantile_returns'];data=pl.read_parquet(path)
    pl.concat([data,data.head(1)]).write_parquet(path)
    with pytest.raises(ValueError,match='DUPLICATE_SAVED_QUANTILE_KEY'):
        publish_saved_quick_diagnostics(tables,row(quantiles=5),tmp_path/'reports',allow_write=True)


def test_batch_parquet_and_summary_entries_share_one_view(tmp_path):
    table=tmp_path/'aggregates.parquet';pl.DataFrame([row(),row(factor_code='F2',horizon='6h')]).write_parquet(table)
    bundle=tmp_path/'batch.json'
    write_json(bundle,{'schema_version':'quick-research-batch/v1','batch_id':'batch','entries':[
        {'result_table':{'path':table.name,'sha256':sha256_file(table)}},
        {'results':[row(factor_code='F3',horizon_bars=12,horizon=None)]}]})
    summary,rows,parts=load_saved_quick(bundle)
    assert len(rows)==3 and rows[2]['horizon']=='12 bars'
    assert summary['study_id']=='batch' and len(parts)==2
    table.write_bytes(b'changed')
    with pytest.raises(ValueError,match='TAMPERED'):
        load_saved_quick(bundle)


def test_sealed_batches_never_open_saved_diagnostic_paths(tmp_path):
    source=tmp_path/'sealed.json'
    write_json(source,{'schema_version':'quick-research-batch/v1','entries':[
        {'metadata':row(status='sealed'),'tables':{'ic':{'path':'must-not-open.parquet','sha256':'x'}}}]})
    _,rows,parts=load_saved_quick(source)
    assert len(parts)==1 and rows[0]['mean_rank_ic'] is None


@pytest.mark.parametrize('path',['../outside.parquet','/tmp/outside.parquet','.env/values.parquet','credentials/x.parquet'])
def test_batch_paths_cannot_escape_or_read_sensitive_locations(tmp_path,path):
    source=tmp_path/'bundle.json'
    write_json(source,{'schema_version':'quick-research-batch/v1','entries':[{'result_table':{'path':path,'sha256':'x'}}]})
    with pytest.raises(ValueError,match='UNSAFE_QUICK_SOURCE_PATH'):
        load_saved_quick(source)


def test_report_payload_is_safe_offline_generic_bilingual_and_bounded(tmp_path,monkeypatch):
    dangerous='</script><img src=x onerror=alert(1)>'
    summary={'study_id':dangerous,'results':[row(factor_code=dangerous,mean_rank_ic=None)]}
    for language in ('en','zh-CN'):
        page=render_quick_report(summary,language=language)
        assert f'<html lang="{language}">' in page
        assert dangerous not in page
        assert payload(page)['rows'][0]['factor']==dangerous
        assert payload(page)['columns'][0]=='factor'
        assert 'id' not in payload(page)['columns']
        assert payload(page)['rows'][0]['id']
        assert 'data-key="id"' not in page
        for identifier in ('period','interval','factor','horizon','q','page-size'):
            assert f'id="{identifier}"' in page
        for word in ('GTJA','Alpha40','July','LOWVOL','https://','<script src='):
            assert word not in page
    import bfbt.reports.quick as quick
    monkeypatch.setattr(quick,'MAX_ROWS',1)
    with pytest.raises(ValueError,match='ROW_BUDGET'):
        summary_rows({'results':[row(),row(factor_code='F2')]})
    monkeypatch.setattr(quick,'MAX_PAYLOAD_BYTES',10)
    with pytest.raises(ValueError,match='PAYLOAD_BYTE_BUDGET'):
        json_for_html({'hello':'world'})


def test_immutable_source_output_and_duplicate_json_keys_are_rejected(tmp_path):
    source=source_file(tmp_path/'immutable')
    (source.parent/'manifest.json').write_text('{}')
    with pytest.raises(ValueError,match='MUST_NOT_BE_IN_SOURCE'):
        publish_quick_reports(source,source.parent/'reports',allow_write=True)
    source.write_text('{"results":[],"results":[]}')
    with pytest.raises(ValueError,match='DUPLICATE_SOURCE_JSON_KEY'):
        load_saved_quick(source)


def test_javascript_interactions_with_offline_node_when_available():
    node=shutil.which('node')
    if node is None:pytest.skip('Host lacks Node; same repository harness is separately run in the tool V8 runtime')
    harness=Path(__file__).with_name('quick_report_dom.cjs')
    result=subprocess.run([node,str(harness)],input=json.dumps({'script':INTERACTION_SCRIPT}),text=True,capture_output=True)
    assert result.returncode==0,result.stderr
    assert 'quick-report-dom: passed' in result.stdout
