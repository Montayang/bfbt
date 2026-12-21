"""Independent, searchable reports for staged factor research studies."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

import polars as pl

from bfbt.artifacts.matrix import MatrixResearchStore
from bfbt.reports.locales import variant_path, write_html_variants


class ResearchStudyReportError(RuntimeError):
    pass


def _pct(value: object) -> str:
    return f"{float(value):.2%}"


def _number(value: object, digits: int = 3) -> str:
    return f"{float(value):,.{digits}f}"


def _page(title: str, eyebrow: str, body: str, *, script: str = "", language: str = "zh-CN") -> str:
    return f"""<!doctype html><html lang="{language}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>
<style>
:root{{--ink:#10231f;--muted:#61736f;--line:#d9e5df;--panel:#f5f9f7;--accent:#07836f}}
*{{box-sizing:border-box}}body{{margin:0;background:#f2f6f4;color:var(--ink);font:14px/1.5 system-ui,sans-serif}}
main{{max-width:1500px;margin:22px auto;padding:0 18px}}header,.panel{{background:white;border:1px solid var(--line);border-radius:14px;padding:18px;margin-bottom:14px}}
h1{{margin:3px 0 6px;font-size:25px}}h2{{font-size:17px}}.eyebrow{{color:var(--accent);font-size:12px;font-weight:800;letter-spacing:.12em}}.muted{{color:var(--muted)}}
.toolbar{{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0}}input,select{{min-height:38px;border:1px solid var(--line);border-radius:8px;background:white;padding:7px 10px;color:var(--ink)}}input{{flex:1;min-width:min(260px,100%)}}
main{{overflow-wrap:anywhere}}.toolbar>*{{max-width:100%}}.toolbar label{{display:flex;align-items:center;gap:6px}}
.toolbar select{{min-width:0;max-width:100%;flex:1}}
.toolbar button{{color:var(--accent);border:1px solid var(--line);border-radius:8px;background:var(--panel);padding:7px 10px;cursor:pointer}}
.toolbar button:disabled{{opacity:.55;cursor:default}}
.table-wrap{{overflow:auto;max-height:72vh;border:1px solid var(--line);border-radius:10px}}table{{border-collapse:separate;border-spacing:0;width:100%;white-space:nowrap}}th,td{{border-bottom:1px solid var(--line);padding:9px 10px;text-align:left;vertical-align:middle}}th{{position:sticky;top:0;background:#edf5f1;cursor:pointer;z-index:1}}th[data-type='number'],td.num{{text-align:right;font-variant-numeric:tabular-nums}}tbody tr:nth-child(even){{background:#f8fbfa}}tbody tr:hover{{background:#eaf7f2}}td.key{{width:390px;max-width:390px;overflow:hidden;text-overflow:ellipsis}}code{{font-size:12px}}a{{color:var(--accent);font-weight:650;text-decoration:none}}a:hover{{text-decoration:underline}}.legend{{background:var(--panel);border-left:3px solid var(--accent);padding:9px 12px;margin:10px 0;color:var(--muted)}}
.cards{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}}.nav-card{{display:block;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px;color:var(--ink)}}.nav-card strong{{font-size:17px;display:block}}.nav-card span{{color:var(--muted)}}
@media(max-width:850px){{.cards{{grid-template-columns:1fr}}}}
@media(max-width:540px){{main{{padding:0 10px;margin-top:12px}}header,.panel{{padding:14px}}
.toolbar input{{flex-basis:100%}}.toolbar label{{flex:1 1 135px}}.toolbar{{align-items:center}}}}
</style></head><body><main><header><div class="eyebrow">{html.escape(eyebrow)}</div><h1>{html.escape(title)}</h1></header>{body}</main>{script}</body></html>\n"""


def _filter_script(filter_ids: tuple[str, ...]) -> str:
    filters = ",".join(json.dumps(value) for value in filter_ids)
    return f"""<script>
const q=document.getElementById('q'), table=document.getElementById('results');
const filterIds=[{filters}];
function apply(){{const query=q.value.trim().toLowerCase();const selected=Object.fromEntries(filterIds.map(id=>[id,document.getElementById(id).value]));
for(const row of table.tBodies[0].rows){{let visible=!query||row.dataset.search.includes(query);for(const [id,value] of Object.entries(selected)){{if(value&&row.dataset[id]!==value)visible=false}}row.hidden=!visible}}}}
q.addEventListener('input',apply);for(const id of filterIds)document.getElementById(id).addEventListener('change',apply);
for(const th of table.tHead.rows[0].cells)th.addEventListener('click',()=>{{const index=th.cellIndex, numeric=th.dataset.type==='number';const rows=[...table.tBodies[0].rows], ascending=th.dataset.order!=='asc';rows.sort((a,b)=>{{const x=a.cells[index].dataset.value??a.cells[index].textContent;const y=b.cells[index].dataset.value??b.cells[index].textContent;return (numeric?Number(x)-Number(y):x.localeCompare(y))* (ascending?1:-1)}});for(const row of rows)table.tBodies[0].appendChild(row);th.dataset.order=ascending?'asc':'desc'}});
</script>"""


def _select(identifier: str, values: set[str], label: str) -> str:
    options = "".join(
        f"<option value='{html.escape(value)}'>{html.escape(value)}</option>"
        for value in sorted(values)
    )
    return f"<select id='{identifier}'><option value=''>{html.escape(label)}：全部</option>{options}</select>"


def _cell(value: object, *, numeric: bool = False, display: str | None = None) -> str:
    cls = " class='num'" if numeric else ""
    raw = html.escape(str(value))
    shown = html.escape(display if display is not None else str(value))
    return f"<td{cls} data-value='{raw}'>{shown}</td>"


def _key_cell(value: str) -> str:
    escaped = html.escape(value)
    return f"<td class='key' data-value='{escaped}' title='{escaped}'><code>{escaped}</code></td>"


def _load_summary(study_root: Path) -> dict[str, Any]:
    path = study_root / "summary.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ResearchStudyReportError(f"cannot read study summary: {path}") from exc
    if payload.get("status") != "succeeded" or not isinstance(payload.get("months"), dict):
        raise ResearchStudyReportError("study summary is not a succeeded factor study")
    return payload


def _quick_report(summary: dict[str, Any]) -> str:
    from bfbt.reports.quick import render_quick_report
    return render_quick_report(summary,language="zh-CN")


def _matrix_report(summary: dict[str, Any]) -> str:
    study_id = str(summary["study_id"])
    rows: list[str] = []
    periods: set[str] = set()
    factors: set[str] = set()
    costs: set[str] = set()
    for period, month in sorted(summary["months"].items()):
        periods.add(period)
        for factor, values in sorted(month["factors"].items()):
            factors.add(factor)
            for cost, metrics in sorted(values["fast_matrix"].items()):
                costs.add(cost)
                run_id = str(metrics["run_id"])
                key = f"{study_id}|{period}|{factor}|{cost}|{run_id}"
                search = " ".join((key, study_id, period, factor, cost, run_id)).lower()
                report = f"fast_matrix_reports/{run_id}.html"
                cells = "".join((
                    _key_cell(key), _cell(period), _cell(factor), _cell(cost), _cell(run_id),
                    _cell(metrics["total_return"], numeric=True, display=_pct(metrics["total_return"])),
                    _cell(metrics["max_drawdown"], numeric=True, display=_pct(metrics["max_drawdown"])),
                    _cell(metrics["cumulative_turnover"], numeric=True, display=_number(metrics["cumulative_turnover"], 1)),
                    _cell(metrics["fee_amount"], numeric=True, display=_number(metrics["fee_amount"], 2)),
                    _cell(metrics["slippage_amount"], numeric=True, display=_number(metrics["slippage_amount"], 2)),
                    _cell(metrics["funding_amount"], numeric=True, display=_number(metrics["funding_amount"], 2)),
                ))
                cells += f"<td><a href='{html.escape(report)}'>查看报告</a></td>"
                rows.append(f"<tr data-search='{html.escape(search)}' data-period='{html.escape(period)}' data-factor='{html.escape(factor)}' data-cost='{html.escape(cost)}'>{cells}</tr>")
    toolbar = (
        "<div class='toolbar'><input id='q' placeholder='搜索索引键、Run ID、月份或因子…'>"
        + _select("period", periods, "月份")
        + _select("factor", factors, "因子")
        + _select("cost", costs, "成本口径")
        + "</div>"
    )
    headers = (
        "<th>索引键</th><th>月份</th><th>因子</th><th>成本</th><th>Run ID</th>"
        "<th data-type='number'>收益</th><th data-type='number'>最大回撤</th>"
        "<th data-type='number'>累计换手</th><th data-type='number'>手续费</th>"
        "<th data-type='number'>滑点</th><th data-type='number'>Funding</th><th>详情</th>"
    )
    policy = html.escape(json.dumps(summary.get("policy", {}), ensure_ascii=False, sort_keys=True))
    body = f"""<section class="panel"><p>这里模拟目标权重账户路径。单 run 详情补充因子、组合、成交、估值、成本、敞口和身份信息；仍属于研究结果，尚未经过 Event 引擎的正式回测确认。</p><p class="muted">统一执行口径：<code>{policy}</code></p>{toolbar}
<div class="table-wrap"><table id="results"><thead><tr>{headers}</tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>"""
    return _page("Fast Matrix 组合研究", "PORTFOLIO RESEARCH", body, script=_filter_script(("period", "factor", "cost")))


def _rebuild_run_reports(
    summary: dict[str, Any], study_root: Path, matrix_runs_root: Path
) -> None:
    destination = study_root / "fast_matrix_reports"
    destination.mkdir(parents=True, exist_ok=True)
    store = MatrixResearchStore(matrix_runs_root)
    for period, month in sorted(summary["months"].items()):
        for factor, values in sorted(month["factors"].items()):
            definition = summary["factors"][factor]
            for cost, metrics in sorted(values["fast_matrix"].items()):
                run_id = str(metrics["run_id"])
                manifest = store.load(run_id)
                if manifest is None:
                    raise ResearchStudyReportError(f"missing Fast Matrix run: {run_id}")
                root = store.directory(run_id)
                context = {
                    "index_key": f"{summary['study_id']}|{period}|{factor}|{cost}|{run_id}",
                    "study_id": summary["study_id"], "period": period,
                    "cost_variant": cost, "factor_code": factor,
                    "factor_name": definition["name"],
                    "factor_description": definition["description"],
                    "factor_parameters": definition["parameters"],
                    "factor_direction": definition["direction"],
                    "portfolio": summary.get("policy", {}).get("portfolio", "—"),
                }
                from bfbt.application.matrix_reports import rebuild_matrix_report
                rebuilt = destination / run_id
                rebuild_matrix_report(root, rebuilt, allow_write=True, research_context=context,
                                      _owned_root=study_root)
                # Preserve the old flat child link as a local redirect to its paged workspace.
                label = html.escape(str(definition["description"]))
                target = f"{run_id}/report"
                page = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{label}</title></head><body><p>{label}</p>
<a href="{target}.html">打开报告 / Open Report</a><script>
window.location.replace("{target}." + document.documentElement.lang + ".html");
</script></body></html>'''
                write_html_variants(destination / f"{run_id}.html", page)


def render_factor_study_reports(
    study_root: Path, *, matrix_runs_root: Path, output_root: Path | None = None,
) -> dict[str, Path]:
    """Rebuild into a NEW derived collection; never mutate a saved study/run."""
    import os,shutil,tempfile
    from bfbt.application.quick_reports import publish_quick_reports
    from bfbt.artifacts.multifactor import inventory,verify_inventory,write_json
    from bfbt.data.hashing import content_sha256,sha256_file
    root=study_root.resolve();summary_path=root/"summary.json"
    if summary_path.stat().st_size>64*1024**2:
        raise ResearchStudyReportError("STUDY_SUMMARY_BYTE_BUDGET")
    payload=json.loads(summary_path.read_text())
    output=(output_root or root.parent/"reports").resolve()
    if (root/"manifest.json").exists() and output.is_relative_to(root):
        raise ResearchStudyReportError("REPORT_OUTPUT_IN_IMMUTABLE_SOURCE")
    if not isinstance(payload.get("months"),dict):
        published=publish_quick_reports(root,output,allow_write=True)
        path=Path(published["report"])
        return {"landing":path,"quick_research":path,"quick_research_en":variant_path(path,"en"),"quick_research_zh_cn":variant_path(path,"zh-CN")}
    summary=_load_summary(root)
    run_ids=sorted({str(m["run_id"]) for month in summary["months"].values() for factor in month["factors"].values() for m in factor.get("fast_matrix",{}).values()})
    runs=matrix_runs_root.resolve()
    if run_ids and not runs.is_dir():raise ResearchStudyReportError("MATRIX_SOURCE_ROOT_MISSING")
    matrix_hashes={rid:sha256_file(runs/rid/"manifest.json") for rid in run_ids}
    from bfbt.reports import quick as quick_renderer
    from bfbt.application import quick_reports as quick_builder
    from bfbt.reports.matrix_workbench import renderer_identity
    identity={"summary_sha256":sha256_file(summary_path),"matrix_manifests":matrix_hashes,
              "builder_sha256":sha256_file(Path(__file__)),"quick_renderer_sha256":sha256_file(Path(quick_renderer.__file__)),
              "quick_builder_sha256":sha256_file(Path(quick_builder.__file__))}
    identity["matrix_renderer"] = renderer_identity()
    final=output/("research-study-"+content_sha256(identity)[:24])
    def paths(directory,quick):
        return {"landing":directory/"report.html","landing_en":directory/"report.en.html","landing_zh_cn":directory/"report.zh-CN.html",
            "quick_research":quick,"quick_research_en":variant_path(quick,"en"),"quick_research_zh_cn":variant_path(quick,"zh-CN"),
            "fast_matrix":directory/"fast_matrix.html","fast_matrix_en":directory/"fast_matrix.en.html","fast_matrix_zh_cn":directory/"fast_matrix.zh-CN.html"}
    if final.exists():
        record=json.loads((final/"manifest.json").read_text());verify_inventory(final,record["files"])
        if record["identity"]!=identity:raise ResearchStudyReportError("STUDY_REPORT_IDENTITY_CONFLICT")
        return paths(final,final/record["quick_relative"])
    output.mkdir(parents=True,exist_ok=True);stage=Path(tempfile.mkdtemp(prefix=".study-report-",dir=output))
    try:
        published=publish_quick_reports(root,stage/"quick",allow_write=True)
        quick=Path(published["report"]);quick_relative=quick.relative_to(stage).as_posix()
        write_html_variants(stage/"fast_matrix.html",_matrix_report(summary))
        if run_ids:_rebuild_run_reports(summary,stage,runs)
        write_json(stage/"summary.json",summary)
        body=f"""<section class="panel"><p>快速筛选与组合模拟已经拆分。先在快速研究索引中筛选因子，只把保留候选送入 Fast Matrix；本页不再混放两阶段明细。</p>
<div class="cards"><a class="nav-card" href="{html.escape(quick_relative)}"><strong>快速研究层</strong><span>Rank IC、分位差、覆盖率和 Rank 换手</span></a>
<a class="nav-card" href="fast_matrix.html"><strong>Fast Matrix</strong><span>组合净值、回撤、成本、换手与单 run 详情</span></a>
<a class="nav-card" href="summary.json"><strong>机器可读汇总</strong><span>供批处理、二次分析和精确复现使用</span></a></div></section>"""
        write_html_variants(stage/"report.html",_page(str(summary["study_id"]),"RESEARCH WORKFLOW",body))
        if sha256_file(summary_path)!=identity["summary_sha256"] or any(sha256_file(runs/rid/"manifest.json")!=sha for rid,sha in matrix_hashes.items()):
            raise ResearchStudyReportError("STUDY_SOURCE_CHANGED_DURING_RENDER")
        write_json(stage/"manifest.json",{"schema_version":"research-study-report/v2","identity":identity,"quick_relative":quick_relative,"files":inventory(stage)})
        os.rename(stage,final)
    except Exception:shutil.rmtree(stage,ignore_errors=True);raise
    return paths(final,final/quick_relative)


def render_quick_only_study_report(study_root: Path, *, output_root: Path | None = None) -> Path:
    """Compatibility producer; the standard generic renderer owns all HTML."""
    from bfbt.application.quick_reports import publish_quick_reports
    root=study_root.resolve()
    published=publish_quick_reports(root,output_root or root.parent/"reports",allow_write=True)
    return Path(published["report"])
