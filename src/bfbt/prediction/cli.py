"""Shared, explicit CLI for researchers and external Agents."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from . import study
from .contracts import STUDY_ADAPTER, Book, Round

app = typer.Typer(no_args_is_help=True, help="Offline BTC 5m prediction market studies.")
Input = Annotated[Path, typer.Option(exists=True, readable=True)]


def _emit(operation, *args, **kwargs):
    try:
        typer.echo(json.dumps(operation(*args, **kwargs), indent=2, ensure_ascii=False))
    except (ValueError, OSError, RuntimeError, EOFError) as exc:
        typer.echo(f"Prediction error: {exc}", err=True)
        raise typer.Exit(2) from exc


@app.command()
def schema():
    """Show frequency and single-side price-band rules plus the two local input schemas."""
    typer.echo(json.dumps({"Study": STUDY_ADAPTER.json_schema(),
                           "Round": Round.model_json_schema(), "Book": Book.model_json_schema()},
                          ensure_ascii=False, indent=2))


@app.command()
def plan(spec: Input, rounds: Input, books: Input):
    """Validate local data, estimate cost ceilings and bind a plan without trading or writing."""
    _emit(study.plan, spec, rounds, books)


@app.command()
def run(spec: Input, rounds: Input, books: Input, plan_id: Annotated[str, typer.Option()],
        allow_research: Annotated[bool, typer.Option("--allow-research")] = False,
        allow_write: Annotated[bool, typer.Option("--allow-write")] = False):
    """Replay a frozen local study once and publish an immutable offline report."""
    _emit(study.run, spec, rounds, books, plan_id=plan_id,
          allow_research=allow_research, allow_write=allow_write)
