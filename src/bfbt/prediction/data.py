"""Validate local, ordered JSONL shards without materializing the book history."""

from __future__ import annotations

import gzip
import json
from decimal import Decimal
from pathlib import Path
from typing import Iterator

from .contracts import ROUND_MS, Book, Round, StudySpec


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate field: {key}")
        result[key] = value
    return result


def decode(raw: bytes):
    return json.loads(raw, parse_float=Decimal, object_pairs_hook=unique_keys)


def parse(raw: bytes, model):
    return model.model_validate(decode(raw))


def shards(path: Path) -> list[Path]:
    files = sorted(path.iterdir()) if path.is_dir() else [path]
    if not files or any(
        not f.is_file() or f.is_symlink() or not f.name.endswith((".jsonl", ".jsonl.gz"))
        for f in files
    ):
        raise ValueError(f"expected local JSONL or JSONL.GZ files: {path}")
    return files


def rows(files, model):
    for path in files:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rb") as stream:
            number = 0
            while raw := stream.readline(1_048_577):
                number += 1
                if len(raw) > 1_048_576:
                    raise ValueError(f"{path}:{number}: record exceeds 1 MiB")
                try:
                    yield parse(raw, model)
                except ValueError as exc:
                    raise ValueError(f"{path}:{number}: {exc}") from exc


def load_rounds(files, spec: StudySpec) -> dict[int, Round]:
    """Require only the selected rule's warmup and every in-sample round."""
    expected = spec.start_ms - spec.warmup_rounds * ROUND_MS
    result = {}
    last = -1
    for row in rows(files, Round):
        if row.start_ms <= last:
            raise ValueError("duplicate or out-of-order round")
        last = row.start_ms
        if row.start_ms < expected or row.start_ms >= spec.end_ms:
            continue
        if row.start_ms != expected:
            raise ValueError(f"missing round at {expected}")
        if row.market_id in result:
            raise ValueError("duplicate market_id")
        result[row.market_id] = row
        expected += ROUND_MS
    if expected != spec.end_ms:
        raise ValueError(f"missing round at {expected}")
    return result


def books(files, markets: dict[int, Round], spec: StudySpec) -> Iterator[Book]:
    last_start = last_source = last_received = -1
    for book in rows(files, Book):
        market = markets.get(book.marketId)
        if market is None or market.start_ms < spec.start_ms:
            raise ValueError(f"unexpected book market {book.marketId}")
        if not market.start_ms <= book.updateTimestampMs < market.start_ms + ROUND_MS:
            raise ValueError(f"snapshot outside round {market.market_id}")
        if market.start_ms < last_start or (
            market.start_ms == last_start and
            (book.updateTimestampMs <= last_source or book.received_ms < last_received)
        ):
            raise ValueError("duplicate or out-of-order book")
        last_start, last_source, last_received = (
            market.start_ms, book.updateTimestampMs, book.received_ms
        )
        yield book
