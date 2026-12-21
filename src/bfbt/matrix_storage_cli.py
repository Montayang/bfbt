"""Standard user/Agent operations for Matrix v2 storage and saved evidence."""
from pathlib import Path
import json
import typer
from typing import Annotated
from bfbt.config.backtest import BacktestConfig,MatrixAuditStorageConfig
from bfbt.engine.fast_matrix.partitioned import MatrixCapacityPause
from bfbt.artifacts.matrix import MatrixArtifactError

app=typer.Typer(no_args_is_help=True,help='Bounded Matrix audit templates, status, export and report rebuild.')

def show(value):typer.echo(json.dumps(value,ensure_ascii=False,indent=2,sort_keys=True,default=str))

def call(fn):
    try:return fn()
    except (ValueError,OSError,MatrixArtifactError) as exc:
        if isinstance(exc,MatrixCapacityPause):show(exc.as_dict())
        else:typer.echo(str(exc),err=True)
        raise typer.Exit(3 if isinstance(exc,MatrixCapacityPause) else 2) from exc

@app.command('schema')
def schema():show(MatrixAuditStorageConfig.model_json_schema())

@app.command('template')
def template(backtest_config:Path):
    """Expand a NEW reviewed config; never mutate the input/frozen legacy file."""
    def run():
        import yaml
        raw=yaml.safe_load(backtest_config.read_text())
        config=BacktestConfig.model_validate(raw)
        if config.matrix_missing_price is None:raise ValueError('explicit Matrix missing-price policy required')
        expanded=config.model_dump(mode='json');expanded['matrix_missing_price']['audit_storage']=MatrixAuditStorageConfig().model_dump(mode='json')
        return BacktestConfig.model_validate(expanded).model_dump(mode='json')
    show(call(run))

@app.command('status')
def status(workspace:Path):
    def run():
        from bfbt.engine.fast_matrix.bounded_gap import checked_json
        execution=checked_json(workspace/'resources.json',16*1024**2)
        publication=checked_json(workspace/'publication-resources.json',16*1024**2) if (workspace/'publication-resources.json').exists() else None
        return {'execution':execution,'publication':publication,'status':publication['status'] if publication else ('execution_completed_unpublished' if execution['status']=='succeeded' else execution['status'])}
    show(call(run))

@app.command('revise-budget')
def revise_budget(workspace:Path,approved_by:Annotated[str,typer.Option()],reason:Annotated[str,typer.Option()],
                  disk_budget_mb:int | None=None,min_free_space_mb:int | None=None,allow_write:bool=False):
    from bfbt.engine.fast_matrix.bounded_gap import revise_storage_budget
    show(call(lambda:revise_storage_budget(workspace,disk_budget_mb=disk_budget_mb,min_free_space_mb=min_free_space_mb,
        approved_by=approved_by,reason=reason,allow_write=allow_write)))

@app.command('export')
def export(run:Path,output:Path,max_observations:Annotated[int,typer.Option()],max_disk_mb:Annotated[int,typer.Option()],allow_write:bool=False):
    def operation():
        from bfbt.artifacts.matrix import MatrixResearchStore
        from bfbt.artifacts.matrix_storage import load_partitioned_result
        from bfbt.engine.fast_matrix.audit_reader import export_audit_csv
        result=load_partitioned_result(MatrixResearchStore(run.parent),run.name)
        path=export_audit_csv(result.gap_audit,output,max_observations=max_observations,max_disk_bytes=max_disk_mb*1024**2,allow_write=allow_write)
        return {'status':'succeeded','path':str(path)}
    show(call(operation))

@app.command('report-rebuild')
def report_rebuild(run:Path,output:Path,allow_write:bool=False):
    from bfbt.artifacts.matrix_storage import rebuild_partitioned_report
    show(call(lambda:{'manifest':str(rebuild_partitioned_report(run,output,allow_write=allow_write))}))
