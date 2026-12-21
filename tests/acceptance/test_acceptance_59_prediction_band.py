"""Synthetic BTC price-band studies. No data acquisition or real member tasks."""

import json
from dataclasses import asdict
from decimal import Decimal as D
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bfbt.cli import app
from bfbt.data.hashing import content_sha256, sha256_file
from bfbt.prediction import study
from bfbt.prediction.contracts import ROUND_MS, STUDY_ADAPTER, Book, PriceBandStudy, Round, Study
from bfbt.prediction.data import books, load_rounds
from bfbt.prediction.replay import replay

T = 1_800_000_000_000
BAND = "btc-5m-price-band/v1"
FREQUENCY = "btc-5m-frequency/v1"


def config(count=1, **changes):
    values = dict(version=BAND, side="DOWN", price_min="0.30", price_max="0.40",
                  start_ms=T, end_ms=T + count * ROUND_MS, initial_cash="1000", stake="10",
                  window_start_ms=10_000, window_end_ms=240_000, latency_ms=100,
                  max_age_ms=250, max_wait_ms=500, evidence="synthetic")
    return PriceBandStudy(**{**values, **changes})


def frequency(count=1):
    common = config(count).model_dump(exclude={"version", "price_min", "price_max", "side"})
    return Study(**common, version=FREQUENCY, n=1, min_edge=".05")


def market(i=0, **changes):
    start = T + i * ROUND_MS
    end = start + ROUND_MS
    values = dict(series="btc-updown-5m", market_id=100+i, start_ms=start, close_ms=end,
                  up_index=1, fee_bps=200, delay_ms=150, known_ms=end,
                  credited_ms=end + ROUND_MS, outcome="DOWN")
    return Round(**{**values, **changes})


def snap(offset=10_000, price=".35", *, i=0, age=0, depth="100", **changes):
    at = T + ROUND_MS * i + offset
    values = dict(marketId=100+i, updateTimestampMs=at-age, received_ms=at, trading=True,
                  asks=[(".95", "250")], bids=[] if price is None else [(1-D(price), depth)])
    return Book(**{**values, **changes})


def simulate(quotes, rounds=None, spec=None):
    rows, credits = [], []
    markets = {m.market_id: m for m in rounds or [market()]}
    summary = replay(spec or config(), markets, iter(quotes), rows.append, credits.append)
    return rows, credits, summary


@pytest.mark.parametrize("value", [".30", ".40", ".35", ".300000000000000001"])
def test_first_inclusive_quote_and_exact_independent_fill(value):
    (r,), (c,), stats = simulate([snap(price=value, age=250), snap(10_249),
                                  snap(10_250, value), snap(10_300, ".20")])
    assert r["decision_ms"] == T+10_000 and r["limit"] == D(value)
    assert r["signal_source_ms"] == T+9_750
    assert r["eligible_ms"] == r["fill_source_ms"] == T+10_250
    assert r["side"] == "DOWN" and r["signal_size"] == r["offer_size"] == 100
    assert r["offer"] == r["limit"] and stats["signals"] == stats["fills"] == 1
    assert c["credited_ms"] == T+600_000 and c["cash"] == stats["final_cash"]
    assert not {"history_known_ms", "up_halves", "p_up", "edge"} & r.keys()


@pytest.mark.parametrize("first", [".299999999999999999", ".400000000000000001"])
def test_enter_from_either_direction_or_jump_over(first):
    (r,), _, _ = simulate([snap(price=first), snap(10_001), snap(10_251)])
    assert r["decision_ms"] == T+10_001 and r["status"] == "filled"
    (r,), _, stats = simulate([snap(price=first), snap(10_001, str(D(".70")-D(first)))])
    assert r["status"] == "outside_band" and stats["signals"] == 0


def test_mapping_single_side_no_synthetic_offer_or_fee_discount():
    books = [snap(t, None, asks=[(".40", "25")]) for t in (10_000, 10_250)]
    (r,), _, stats = simulate(books)
    assert r["status"] == "missing_side" and stats["quote_limited_rounds"] == 1
    (r,), _, stats = simulate(books, [market(up_index=2)])
    assert r["side"] == "DOWN" and r["limit"] == D(".40")
    assert r["gross_shares"] == 25 and r["fee_shares"] == D(".50")
    assert stats["final_cash"] == D("1014.5")
    (r,), _, stats = simulate(books, spec=config(side="UP"))
    assert r["side"] == "UP" and r["pnl"] == -10 and stats["losses"] == 1


@pytest.mark.parametrize("failure,reason", [
    (snap(10_250, ".36"), "price_moved"),
    (snap(10_250, ".35", depth="28"), "insufficient_depth"),
    (snap(10_250, None), "unavailable"),
    (snap(10_250, trading=False), "unavailable"),
    (snap(10_501, age=251), "stale_fill"),
    (snap(10_751), "stale_fill"),
])
def test_first_check_is_final_even_if_later_quote_would_fill(failure, reason):
    (r,), credits, stats = simulate([snap(), failure, snap(10_800, ".20")])
    assert r["status"] == reason and r["fill_check_ms"] == failure.received_ms
    assert r["decision_ms"] == T+10_000
    assert stats["signals"] == 1 and stats["fills"] == 0 and not credits
    if failure.bids:
        assert r["offer"] == 1-failure.bids[0][0] and r["offer_size"] == failure.bids[0][1]


def test_late_improvement_below_lower_bound_and_flat_final_credit():
    (r,), (c,), stats = simulate([snap(239_999), snap(240_248), snap(240_749, ".29", age=250)],
                                [market(outcome="FLAT")])
    assert r["limit"] == D(".35") and r["offer"] == D(".29")
    assert r["eligible_ms"] == T+240_249 and r["fill_check_ms"] == T+240_749
    assert r["gross_shares"] == D("34.482758620689655172")
    assert r["fee_shares"] == D(".689655172413793103")
    assert c["payout"] == r["net_shares"]/2 and stats["flat"] == 1
    assert c["credited_ms"] > config().end_ms and c["cash"] == stats["final_cash"]


def test_window_age_trading_and_mandatory_status():
    bad = snap().model_dump()
    del bad["trading"]
    with pytest.raises(ValueError, match="trading"):
        Book(**bad)
    quotes = [snap(9_999), snap(10_000, trading=False), snap(10_300, age=251),
              snap(10_400, None), snap(240_000)]
    (r,), _, stats = simulate(quotes)
    assert r["usable"] == 0 and stats["signals"] == 0
    (r,), _, _ = simulate(quotes[:-1]+[snap(10_500), snap(10_750)])
    assert r["decision_ms"] == T+10_500


def test_trading_cutoff_and_zero_latency_still_require_an_independent_quote():
    (r,), _, _ = simulate([snap(), snap(10_250)], [market(close_ms=T+10_250)])
    assert r["status"] == "too_late"
    (r,), _, _ = simulate([snap(), snap(10_260, age=10)], [market(close_ms=T+10_260)])
    assert r["status"] == "no_fill_quote"
    (r,), _, _ = simulate([snap(age=1), snap(), snap(10_001, ".29")],
                           [market(delay_ms=0)], config(latency_ms=0))
    assert r["fill_check_ms"] == T+10_001 and r["offer"] == D(".29")


def test_no_publication_gate_but_cash_not_recycled_and_b_still_waits():
    for outcome in ("UP", "DOWN"):
        rounds = [market(0, known_ms=T+ROUND_MS+20_000, outcome=outcome), market(1)]
        quotes = [snap(t, ".40", i=i) for i in range(2) for t in (10_000, 10_250)]
        rows, _, stats = simulate(quotes, rounds, config(2))
        assert stats["fills"] == 2 and rows[1]["cash_at_signal"] == 990
        assert rows[1]["decision_ms"] < rounds[0].known_ms
        rows, _, _ = simulate(quotes, rounds, config(2, initial_cash=10))
        assert rows[1]["status"] == "insufficient_cash"
        rows, _, _ = simulate(quotes, [market(-1), *rounds], frequency(2))
        assert rows[1]["status"] == "unpublished"
    rounds[0] = market(0, credited_ms=T+ROUND_MS+10_000)
    rows, _, _ = simulate(quotes, rounds, config(2, initial_cash=10))
    assert rows[1]["status"] == "filled" and rows[1]["cash_at_signal"] == D("24.5")


@pytest.mark.parametrize("bad", [
    {"price_min":0}, {"price_max":1}, {"price_min":".41"}, {"price_min":"NaN"},
    {"price_max":"Infinity"}, {"price_max":".4000000000000000001"}, {"side":"BOTH"},
    {"min_edge":".1"}, {"n":1}, {"version":FREQUENCY}, {"version":"btc-5m-price-band/v2"},
])
def test_version_discriminates_strict_contracts(bad):
    with pytest.raises(ValueError):
        STUDY_ADAPTER.validate_python({**config().model_dump(), **bad})
    with pytest.raises(ValueError):
        STUDY_ADAPTER.validate_python({**frequency().model_dump(), "side":"DOWN"})


def write(path, values):
    path.write_text("".join(v.model_dump_json()+"\n" for v in values))
    return path


def test_plan_counts_all_rounds_without_history_or_directional_filtering(tmp_path):
    cfg = write(tmp_path/"spec.json", [config(576)])
    rounds = write(tmp_path/"rounds.jsonl", [market(i) for i in range(576)])
    quotes = write(tmp_path/"quotes.jsonl", [snap(price=None), snap(i=2, price=".41")])
    plan = study.plan(cfg, rounds, quotes)
    assert plan["rounds"] == 576 and plan["warmup_rounds"] == 0
    assert plan["rounds_without_book"] == 574 and plan["rounds_without_usable_window_quote"] == 575
    assert plan["fee_bps_range"] == [200, 200] and plan["delay_ms_range"] == [150, 150]
    assert plan["credit_lag_ms_range"] == [300_000, 300_000]
    assert D(plan["max_fee_value_usdt"]) == D("115.20") and "signals" not in plan
    m = load_rounds([rounds], config(576))
    rows, _, stats = simulate(books([quotes], m, config(576)), m.values(), config(576))
    assert len(rows) == stats["rounds"] == 576 and stats["signals"] == 0
    with pytest.raises(ValueError, match="missing round"):
        load_rounds([write(rounds, [market(), market(2)])], config(3))


def test_schema_cli_identifiers_evidence_and_single_report(tmp_path, monkeypatch):
    env = study.capture_environment(study.project_root())
    monkeypatch.setattr(study, "capture_environment", lambda _: env)
    monkeypatch.setattr(study, "project_root", lambda: tmp_path)
    cfg = write(tmp_path/"spec.json", [frequency()])
    rounds = write(tmp_path/"rounds.jsonl", [market(-1), market()])
    quotes = write(tmp_path/"books.jsonl", [snap(), snap(10_250, ".29")])
    paths = cfg, rounds, quotes
    cli = CliRunner()
    schema = json.loads(cli.invoke(app, ["agent", "prediction", "schema"]).stdout)["Study"]
    assert set(schema["discriminator"]["mapping"]) == {FREQUENCY, BAND}
    old = study.plan(*paths)
    assert old["plan_id"] == content_sha256({
        "strategy": FREQUENCY, "config": json.loads(cfg.read_text()),
        "inputs": {"rounds":[sha256_file(rounds)], "books":[sha256_file(quotes)]},
        "environment": asdict(env),
    })
    write(cfg, [config()])
    args = ["--spec",str(cfg),"--rounds",str(rounds),"--books",str(quotes)]
    plan = json.loads(cli.invoke(app, ["agent","prediction","plan",*args]).stdout)
    assert not (tmp_path/"data").exists()
    ids = {plan["plan_id"], old["plan_id"]}
    for edit in ({"price_min":".31"}, {"price_max":".41"}, {"side":"UP"},
                 {"latency_ms":101}, {"stake":"11"}, {"evidence":"scenario"}):
        write(cfg, [config(**edit)])
        ids.add(study.plan(*paths)["plan_id"])
    assert len(ids) == 8
    write(cfg, [config()])
    for edit in ({"fee_bps":201}, {"delay_ms":151}, {"credited_ms":T+600_001}):
        write(rounds, [market(-1), market(**edit)])
        with pytest.raises(ValueError, match="plan mismatch"):
            study.run(*paths, plan_id=plan["plan_id"], allow_research=True, allow_write=True)
    write(rounds, [market(-1), market()])
    with pytest.raises(ValueError, match="plan mismatch"):
        study.run(*paths, plan_id=old["plan_id"], allow_research=True, allow_write=True)
    cmd = ["research","prediction","run",*args,"--plan-id",plan["plan_id"]]
    assert cli.invoke(app, cmd+["--allow-write"]).exit_code == 2
    run = cli.invoke(app, cmd+["--allow-write","--allow-research"])
    assert run.exit_code == 0, run.output
    report = Path(json.loads(run.stdout)["report"])
    manifest = json.loads((report.parent/"manifest.json").read_text())
    assert manifest["strategy"] == BAND and manifest["plan_id"] == plan["plan_id"]
    assert manifest["config"] == json.loads(cfg.read_text())
    assert manifest["run_id"] == "pm-"+plan["plan_id"][:24]
    html = report.read_text()
    assert "只买 DOWN" in html and "[0.30, 0.40]" in html and "历史概率和毛价差不适用" in html
    assert "P(UP)" not in html and "成交价" in html and "后续首档数量" in html
    row = json.loads((report.parent/"rounds.jsonl").read_text())
    assert row["price_min"] == "0.30" and row["price_max"] == "0.40"
    assert row["limit"] == "0.35" and row["offer"] == "0.29"
    assert not {"n", "min_edge"} & manifest["config"].keys()
    assert not {"p_up", "edge", "history_known_ms"} & row.keys()
