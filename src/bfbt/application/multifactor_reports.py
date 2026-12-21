"""Read-only verified study -> new immutable derived report directory."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

from bfbt.artifacts.multifactor import load_study, inventory, verify_inventory, write_json
from bfbt.data.hashing import content_sha256, sha256_file
from bfbt.reports.multifactor import REPORT_VERSION, write_multifactor_reports
from bfbt.research.multifactor.panel import MultifactorError


def rebuild_multifactor_reports(study: Path, output_root: Path, *, allow_write=False, matrix_run: Path | None = None):
    if not allow_write:raise MultifactorError('REPORT_WRITE_NOT_AUTHORIZED')
    source=study.resolve();root=output_root.resolve()
    if root==source or root.is_relative_to(source):
        raise MultifactorError('REPORT_OUTPUT_MUST_NOT_BE_IN_SOURCE_RUN')
    # JSON metadata is admitted before any parsing; Parquet has separate row/
    # uncompressed-byte gates in the renderer. Hash verification itself streams.
    for name in ('manifest.json','summary.json','resolved_config.json','plan.json','input_manifest.json','signal_manifest.json'):
        path=source/name
        if path.is_file() and path.stat().st_size>16*1024**2:
            raise MultifactorError(f'REPORT_METADATA_BYTE_BUDGET:{name}')
    manifest=load_study(source)
    source_hash=sha256_file(source/'manifest.json')
    from bfbt.reports import multifactor as renderer
    provenance={'schema_version':'multifactor-derived-report/v1','source_run_id':manifest['run_id'],
        'source_manifest_sha256':source_hash,'source_result_hash':manifest['result_hash'],
        'renderer_version':REPORT_VERSION,'renderer_sha256':sha256_file(Path(renderer.__file__)),
        'builder_sha256':sha256_file(Path(__file__))}
    matrix_reference=None
    if matrix_run is not None:
        from bfbt.artifacts.matrix import MatrixResearchStore
        path=matrix_run.resolve()
        if not path.is_dir():raise MultifactorError('MATRIX_LINK_DIRECTORY_REQUIRED')
        linked=MatrixResearchStore(path.parent).load(path.name)
        if linked is None or linked.research_context.get('multifactor_source_run_id')!=manifest['run_id']:
            raise MultifactorError('MATRIX_LINK_STUDY_MISMATCH')
        provenance['matrix_run_id']=linked.run_id
        provenance['matrix_manifest_sha256']=sha256_file(path/'manifest.json')
        matrix_reference={'run_id':linked.run_id,'path':str(path),
                          'manifest_sha256':provenance['matrix_manifest_sha256']}
    report_id='mfr-'+content_sha256(provenance)[:24]
    final=root/report_id
    if final.exists():
        record=json.loads((final/'manifest.json').read_text())
        if record['provenance']!=provenance:raise MultifactorError('DERIVED_REPORT_IDENTITY_CONFLICT')
        verify_inventory(final,record['files'])
        return {'report_id':report_id,'directory':str(final),'source_run_id':manifest['run_id'],'reused':True}
    summary=json.loads((source/'summary.json').read_text())
    plan=json.loads((source/'plan.json').read_text())
    folds=[]
    for planned in plan.get('folds',[]):
        index=int(planned['fold']);name=f'fold-{index:04d}/fold.json'
        if planned.get('phase')=='holdout' and not manifest['identity'].get('include_holdout'):
            folds.append({**planned,'status':'sealed','reason':'HOLDOUT_NOT_OPENED'})
        elif name in manifest['files']:
            if (source/name).stat().st_size>16*1024**2:
                raise MultifactorError('REPORT_FOLD_METADATA_BYTE_BUDGET')
            folds.append(json.loads((source/name).read_text()))
        else:folds.append({**planned,'status':'incomplete','reason':'HISTORICAL_FOLD_METADATA_NOT_RECORDED'})
    root.mkdir(parents=True,exist_ok=True)
    staging=Path(tempfile.mkdtemp(prefix='.mfr-',dir=root))
    try:
        # Links must be calculated against the final directory, not a random
        # deeper staging path. Both directories have the same parent/depth.
        write_multifactor_reports(source,summary,folds,output_root=staging,
                                  verified_files=manifest['files'],provenance=provenance,matrix_reference=matrix_reference)
        if sha256_file(source/'manifest.json')!=source_hash:
            raise MultifactorError('SOURCE_MANIFEST_CHANGED_DURING_RENDER')
        load_study(source,expected_manifest_sha256=source_hash)
        write_json(staging/'source.json',provenance)
        write_json(staging/'manifest.json',{'report_id':report_id,'provenance':provenance,'files':inventory(staging)})
        os.rename(staging,final)
    except Exception:
        shutil.rmtree(staging,ignore_errors=True);raise
    return {'report_id':report_id,'directory':str(final),'source_run_id':manifest['run_id'],'reused':False}
