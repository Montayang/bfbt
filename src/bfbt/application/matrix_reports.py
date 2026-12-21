"""Rebuild both historical and partitioned Matrix reports without running an engine."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile

from bfbt.artifacts.matrix import MatrixResearchStore
from bfbt.data.hashing import content_sha256, sha256_file
from bfbt.engine.fast_matrix.bounded_gap import checked_json
from bfbt.engine.fast_matrix.partitioned import atomic_json
from bfbt.reports.locales import write_html_variants
from bfbt.reports.matrix_workbench import ParquetRows, VERSION, build_matrix_report, renderer_identity


def rebuild_matrix_report(run: Path, output: Path, *, allow_write=False, max_output_mb=1024,
                          research_context=None, _owned_root=None):
    """Verify source artifacts and atomically publish a new, offline derived report.

    Data remain at their verified source; complete readable record pages are standalone.
    Download links are relative references to the immutable source, never mutable catalogs.
    """
    if not allow_write:
        raise PermissionError("report rebuild requires write authorization")
    run, output = Path(run).resolve(), Path(output).resolve()
    owned = _owned_root is not None and output.is_relative_to(Path(_owned_root).resolve())
    if not owned and not any(output.parts[i:i+2] == ("data", "backtest") for i in range(len(output.parts)-1)):
        raise ValueError("report output must live under data/backtest")
    if output == run or output.is_relative_to(run) or run.is_relative_to(output):
        raise ValueError("derived report must be outside its immutable source run")
    if output.exists():
        raise FileExistsError("derived report directory already exists")
    if not 1 <= max_output_mb <= 10240:
        raise ValueError("report max_output_mb must be within 1..10240")
    store = MatrixResearchStore(run.parent)
    renderer = renderer_identity()
    manifest_hash = sha256_file(run / "manifest.json")
    manifest = store.load(run.name)
    if manifest is None:
        raise ValueError("saved Matrix run required")
    admitted_files = {p.path for p in manifest.files.values()}
    if not {"resolved_config.json", "metrics.json"}.issubset(admitted_files):
        raise ValueError("Matrix report requires manifest-admitted configuration and metrics")
    config_part = next(p for p in manifest.files.values() if p.path == "resolved_config.json")
    config = checked_json(run / config_part.path, 32 * 1024**2)
    if content_sha256(config) != manifest.resolved_config_sha256:
        raise ValueError("Matrix configuration identity mismatch")
    metrics = checked_json(run / "metrics.json", 32 * 1024**2)
    if metrics.get("run_id") != manifest.run_id:
        raise ValueError("Matrix metrics identity mismatch")
    warnings = checked_json(run / "warnings.json", 32 * 1024**2) if "warnings.json" in admitted_files else ["Not recorded in this historical artifact."]
    if manifest.partitioned_tables:
        from bfbt.artifacts.matrix_storage import load_partitioned_result, PublicationBudget
        result = load_partitioned_result(store, run.name)
        returns, rebalances, audit = result.returns, result.rebalance_summary, result.gap_audit
        checkpoint, summary = result.checkpoint, result.missing_price_summary
    else:
        if not {"returns", "rebalance_summary"}.issubset(manifest.tables):
            raise ValueError("saved Matrix run is missing required economic tables")
        returns = ParquetRows(run / manifest.tables["returns"].path)
        rebalances = ParquetRows(run / manifest.tables["rebalance_summary"].path)
        audit_part = manifest.tables.get("missing_price_audit")
        audit = ParquetRows(run / audit_part.path) if audit_part else None
        admitted = {part.path for part in manifest.files.values()}
        checkpoint = checked_json(run / "checkpoint.json", 32 * 1024**2) if "checkpoint.json" in admitted else None
        summary = checked_json(run / "missing_price.json", 32 * 1024**2) if "missing_price.json" in admitted else None
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".matrix-report-", dir=output.parent))
    used = 0
    budget = None
    if manifest.partitioned_tables:
        source_bytes = sum(p.byte_size for p in (
            *manifest.files.values(), *manifest.tables.values(), *manifest.partitioned_tables.values()
        )) + sum(table.byte_size for table in (returns, rebalances, audit)) + (run / "manifest.json").stat().st_size
        budget = PublicationBudget(stage, config, source_bytes,
                                   result.diagnostics.get("effective_storage_policy"))

    def charge(path):
        nonlocal used
        used += path.stat().st_size
        if used > max_output_mb * 1024**2:
            raise ValueError("Matrix report exceeds its output disk budget")
        if budget is not None:
            budget.charge(path)

    try:
        metrics, document = build_matrix_report(
            returns=returns, rebalances=rebalances, metrics=metrics, config=config,
            context=research_context if research_context is not None else manifest.research_context,
            identities={"source_manifest_sha256": manifest_hash, "target_schedule_id": manifest.target_schedule_id,
                        "market_identity": manifest.market_identity, "result_hash": manifest.result_hash,
                        "target_parent_sha256": manifest.target_parent_sha256},
            summary=summary, gap_audit=audit, checkpoint=checkpoint, root=stage, charge=charge,
            warnings=warnings,
        )
        # Small frozen source evidence is copied; large tables stay immutable at source.
        for name in ("resolved_config.json", "missing_price.json"):
            if any(p.path == name for p in manifest.files.values()):
                shutil.copyfile(run / name, stage / name)
                charge(stage / name)
        raw_links = []
        for key, part in sorted({**manifest.tables, **(manifest.partitioned_tables or {})}.items()):
            relative = os.path.relpath(run / part.path, output)
            from html import escape
            from urllib.parse import quote
            raw_links.append(f'<li><a href="{escape(quote(relative), quote=True)}">{escape(key)}</a></li>')
        # The source identity is embedded above; links never fabricate unavailable records.
        evidence_token = '<ul id="matrix-source-links"></ul>'
        document = document.replace("</footer>", "</footer><details><summary>原始证据 / Source Evidence</summary>"
                                    + evidence_token + "</details>")
        for path in set(write_html_variants(stage / "report.html", document).values()):
            # Source URLs are machine evidence. The legacy locale brand formatter
            # must never change a real path containing lowercase "bfbt".
            path.write_text(path.read_text(encoding="utf-8").replace(
                evidence_token, '<ul id="matrix-source-links">' + "".join(raw_links) + "</ul>"),
                            encoding="utf-8")
            charge(path)
        atomic_json(stage / "metrics.json", metrics)
        charge(stage / "metrics.json")
        # Detect source mutation during streaming, not just before it.
        store.verify(run, manifest)
        if sha256_file(run / "manifest.json") != manifest_hash:
            raise ValueError("source Matrix manifest changed during report rebuild")
        if renderer_identity() != renderer:
            raise ValueError("Matrix report renderer changed during rebuild")
        inventory = stage / "files.jsonl"
        with inventory.open("w", encoding="utf-8") as stream:
            for path in sorted(stage.rglob("*")):
                if path.is_file() and path != inventory:
                    stream.write(json.dumps({"path": str(path.relative_to(stage)), "sha256": sha256_file(path),
                                             "bytes": path.stat().st_size}, sort_keys=True) + "\n")
        charge(inventory)
        atomic_json(stage / "manifest.json", {
            "version": "matrix-derived-report/v2", "report_version": VERSION,
            "source_run_id": manifest.run_id, "source_manifest_sha256": manifest_hash,
            "files_index": {"path": "files.jsonl", "sha256": sha256_file(inventory)},
            "research_context": research_context,
            "renderer": renderer,
        })
        charge(stage / "manifest.json")
        if output.exists():
            raise FileExistsError("derived report directory appeared during rebuild")
        os.rename(stage, output)
    except Exception as exc:
        atomic_json(stage / "status.json", {"status": "incomplete", "reason": str(exc)})
        raise
    return output / "manifest.json"
