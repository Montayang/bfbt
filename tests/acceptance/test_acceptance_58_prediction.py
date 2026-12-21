"""Synthetic only. No market data, network access, or real strategy runs."""

import gzip
import json
from decimal import Decimal as D
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bfbt.cli import app
from bfbt.data.hashing import sha256_file
from bfbt.prediction import study
from bfbt.prediction.contracts import ROUND_MS, Book, Round, Study
from bfbt.prediction.data import books, load_rounds, shards
from bfbt.prediction.replay import replay

T = 1_800_000_000_000


def spec(count=1, **kwargs):
    return Study(**{**dict(version="btc-5m-frequency/v1", n=2, start_ms=T,
                           end_ms=T+count*ROUND_MS, initial_cash="100", stake="10",
                           min_edge="0.1", latency_ms=100, max_age_ms=80,
                           max_wait_ms=300, evidence="synthetic"), **kwargs})


def market(i, outcome="UP", **kwargs):
    start = T + ROUND_MS*i
    end = start + ROUND_MS
    return Round(**{**dict(series="btc-updown-5m", market_id=100+i,
                           start_ms=start, close_ms=end, up_index=1, fee_bps=200,
                           delay_ms=50, outcome=outcome, known_ms=end,
                           credited_ms=end+100), **kwargs})


def quote(offset, i=0, ask=".50", bid=".48", **kwargs):
    now = T + ROUND_MS*i + offset
    return Book(**{**dict(marketId=100+i, updateTimestampMs=now, received_ms=now+10,
                          asks=[] if ask is None else [(ask, 100)],
                          bids=[] if bid is None else [(bid, 100)], trading=True), **kwargs})


def pair(i=0):
    return [quote(0, i), quote(160, i)]


def simulate(data=None, markets=None, config=None):
    records, credits = [], []
    if markets is None:
        markets = [market(i) for i in (-2, -1, 0)]
    summary = replay(config or spec(), {m.market_id:m for m in markets},
                     pair() if data is None else data, records.append, credits.append)
    return summary, records, credits


def test_exact_fee_once_cash_and_next_book():
    s, (row,), (payout,) = simulate([quote(0), quote(159), quote(160), quote(161)])
    assert row["p_up"] == 1 and row["edge"] == D(".5")
    assert row["eligible_ms"] == row["fill_source_ms"] == T+160
    assert row["gross_shares"] == 20 and row["net_shares"] == D("19.6")
    assert row["fee_shares"] == D(".4") and s["fee_value"] == D(".20")
    assert s["final_cash"] == payout["cash"] == D("109.6")
    assert s["return"] == D(".096") and s["fills"] == 1


def test_down_uses_bid_complement_and_retains_side_on_repricing():
    markets = [market(i,"DOWN") for i in (-2,-1,0)]
    s, (row,), _ = simulate([quote(0,ask=".7",bid=".50"),quote(160,bid=".50",ask=".6")], markets)
    assert row["limit"] == D(".50") and row["side"] == "DOWN"
    assert s["wins"] == 1 and s["final_cash"] == D("109.6")
    markets[-1] = market(0, "DOWN", up_index=2)
    _, (row,), _ = simulate(markets=markets)
    assert row["limit"] == D(".5") and row["side"] == "DOWN"


def test_flat_half_history_and_half_payout_not_refund():
    m = [market(-2), market(-1,"FLAT"), market(0,"FLAT")]
    s, (r,), _ = simulate(markets=m)
    assert r["p_up"] == D(".75") and r["payout"] == D("9.8")
    assert r["pnl"] == D("-.2") and s["flat"] == 1 and s["win_rate_ex_flat"] is None
    assert s["realized_drawdown"] == D(".002")


def test_only_last_n_include_skipped_round_and_threshold_is_inclusive():
    markets = [market(-2), market(-1), market(0,"DOWN"),market(1)]
    s, rows, _ = simulate([quote(0,1,".4",".39"),quote(160,1,".4",".39")],markets,spec(2))
    assert rows[0]["status"] == "no_book" and s["quote_limited_rounds"] == 1
    assert rows[1]["p_up"] == D(".5") and rows[1]["edge"] == D(".1")
    assert rows[1]["side"] == "UP" and s["fills"] == 1
    assert rows[1]["fee_shares"] == D(".5")


def test_invisible_outcome_and_future_perturbation():
    for side in ("UP","DOWN"):
        markets = [market(-2), market(-1, side, known_ms=T+1000,credited_ms=T+1100),market(0)]
        s, (r,), _ = simulate(markets=markets)
        assert r["status"] == "unpublished" and "p_up" not in r and s["fills"] == 0
    _, (r,), _ = simulate([quote(0),quote(990),quote(1150)], markets)
    assert r["status"] == "below_edge" and r["p_up"] == D(".5")
    a = simulate()[1][0]
    b = simulate(markets=[market(-2),market(-1),market(0,"DOWN")])[1][0]
    for key in ("decision_ms","limit","edge","net_shares","paid","side"):
        assert a[key] == b[key]
    assert b["pnl"] == -10


def test_delayed_credit_not_reinvested_and_payout_order():
    delayed = T+3*ROUND_MS
    markets = [market(-2),market(-1),market(0,credited_ms=delayed),market(1,"DOWN")]
    s, rows, credits = simulate(pair()+pair(1),markets,spec(2,initial_cash=10))
    assert rows[1]["status"] == "insufficient_cash" and rows[1]["cash_at_signal"] == 0
    assert s["final_cash"] == D("19.6") and credits[0]["credited_ms"] == delayed
    s, rows, credits = simulate(pair()+pair(1),markets,spec(2))
    assert [x["market_id"] for x in credits] == [101,100]
    assert credits[-1]["cash"] == D("99.6") and s["realized_drawdown"] == D(".1")


@pytest.mark.parametrize("data,reason", [
    ([],"no_book"),([quote(5)],"no_fill_quote"),
    ([quote(0),quote(159)],"no_fill_quote"),
    ([quote(0),quote(160,ask=".51"),quote(164)],"price_moved"),
    ([quote(0),quote(160,asks=[(".5",19)])],"insufficient_depth"),
    ([quote(0),quote(160,trading=False)],"unavailable"),
    ([quote(0),quote(160,ask=None)],"unavailable"),
    ([quote(0),quote(560)],"stale_fill"),
    ([quote(0),quote(160,received_ms=T+250)],"stale_fill"),
    ([quote(0,ask=".91")],"below_edge"),
    ([quote(0,trading=False)],"no_usable_quote"),
    ([quote(0,received_ms=T+100)],"no_usable_quote"),
    ([quote(ROUND_MS-100)],"too_late"),
])
def test_no_optimistic_execution(data,reason):
    s, (row,), credits = simulate(data)
    assert not credits and row["status"] == reason and s["pnl"] == 0


def test_entry_window_and_zero_delay_still_needs_later_book():
    config = spec(window_start_ms=10, window_end_ms=11, latency_ms=0)
    markets = [market(-2),market(-1),market(0,delay_ms=0)]
    _, (r,), _ = simulate([quote(0)],markets,config)
    assert r["status"] == "no_fill_quote"
    _, (r,), _ = simulate([quote(0),quote(10,received_ms=T+10),quote(11)],markets,config)
    assert r["fill_check_ms"] == T+21
    assert simulate([quote(1)],markets,config)[1][0]["status"] == "no_window_quote"


@pytest.mark.parametrize("change", [
    {"min_edge":0}, {"n":0}, {"n":True}, {"initial_cash":0}, {"stake":101},
    {"stake":"NaN"}, {"window_end_ms":0}, {"start_ms":T+1}, {"end_ms":T},
    {"latency_ms":-1}, {"unknown":1},
])
def test_strict_config(change):
    with pytest.raises(ValueError):
        spec(**change)


def write(path, items):
    opener = gzip.open if path.suffix==".gz" else open
    with opener(path,"wt") as out:
        for item in items:
            out.write(item.model_dump_json()+"\n")
    return path


def fixture(path):
    return (write(path/"spec.json",[spec()]),
            write(path/"markets.jsonl",[market(-2),market(-1),market(0)]),
            write(path/"books.jsonl.gz",pair()))


def test_bad_inputs(tmp_path):
    _, rounds, book = fixture(tmp_path)
    valid = load_rounds([rounds],spec())
    for items in ([market(-2),market(0)],[market(-2),market(-1)],
                  [market(-2),market(-1),market(0,market_id=99)]):
        with pytest.raises(ValueError):
            load_rounds([write(rounds,items)],spec())
    for items in ([quote(0),quote(0)], [quote(2),quote(1)],[quote(1, i=4)], [quote(ROUND_MS)]):
        with pytest.raises(ValueError):
            list(books([write(book,items)],valid,spec()))
    for bad in ({"asks":[["NaN",1]]},{"bids":[["0.48",0]]},{"ask":"0.1"},
                {"asks":[["0.6",1],["0.5",1]]},{"received_ms":T-1}):
        with pytest.raises(ValueError):
            quote(0, **bad)
    for bad in ({"known_ms":T},{"credited_ms":T},{"series":"eth-updown-5m"},
                {"fee_bps":-1},{"fee_bps":None},{"outcome":"UNKNOWN"}):
        with pytest.raises(ValueError):
            market(0, **bad)


def test_daily_shards_and_trailing_corruption(tmp_path):
    root = tmp_path/"quotes"
    root.mkdir()
    write(root/"02.jsonl.gz",[quote(160)])
    write(root/"01.jsonl",[quote(0)])
    markets = {100:market(0)}
    assert list(books(shards(root),markets,spec())) == pair()
    write(root/"03.jsonl",[quote(150)])
    with pytest.raises(ValueError, match="out-of-order"):
        simulate(books(shards(root),markets,spec()))


def test_readonly_plan_cli_and_immutable_run(tmp_path, monkeypatch):
    # Source identity comes from this real checkout; put synthetic artifacts in an isolated root.
    project = study.project_root()
    environment = study.capture_environment(project)
    monkeypatch.setattr(study, "capture_environment", lambda _: environment)
    monkeypatch.setattr(study, "project_root", lambda: tmp_path)
    cfg, rounds, quotes = fixture(tmp_path)
    cli = CliRunner()
    args = ["--spec",str(cfg),"--rounds",str(rounds),"--books",str(quotes)]
    result = cli.invoke(app,["agent","prediction","schema"])
    assert result.exit_code == 0 and set(json.loads(result.stdout)) == {"Study","Book","Round"}
    result = cli.invoke(app,["research","prediction","plan",*args])
    assert result.exit_code == 0, result.output
    plan = json.loads(result.stdout)
    assert plan["snapshots"] == 2 and D(plan["max_fee_value_usdt"]) == D(".2")
    command = ["agent","prediction","run",*args,"--plan-id",plan["plan_id"]]
    for flags in ([],["--allow-write"],["--allow-research"]):
        assert cli.invoke(app,command+flags).exit_code == 2
    assert not (tmp_path/"data").exists()
    command += ["--allow-research","--allow-write"]
    before = quotes.read_bytes()
    write(quotes,[quote(4)])
    assert "plan mismatch" in cli.invoke(app,command).output
    quotes.write_bytes(before)
    result = cli.invoke(app,command)
    assert result.exit_code == 0, result.output
    report = Path(json.loads(result.stdout)["report"])
    html = report.read_text()
    assert "已成交" in html and "9.600" in html and "逐场决策" in html
    manifest = json.loads((report.parent/"manifest.json").read_text())
    assert "immutable" in cli.invoke(app,command).output
    for name, digest in manifest["files"].items():
        assert sha256_file(report.parent/name) == digest


def test_reuse_longer_rounds_file_across_n(tmp_path):
    path = write(tmp_path/"rounds.jsonl", [
        market(-3), market(-2,"DOWN"), market(-1), market(0), market(1),
    ])
    for n, halves in [(1,2),(2,2),(3,4)]:
        config = spec(n=n)
        markets = load_rounds([path],config)
        assert len(markets) == n+1
        summary, rows, _ = simulate(markets=list(markets.values()),config=config)
        assert rows[0]["up_halves"] == halves
        assert summary["fills"] == (0 if n == 2 else 1)


def test_late_older_observation_cannot_be_skipped():
    m = [market(-2,known_ms=T+2000,credited_ms=T+2000),market(-1),market(0),market(1)]
    _, rows, _ = simulate(pair()+pair(1),m,spec(2))
    assert [r["status"] for r in rows] == ["unpublished","filled"]


def test_fee_above_half_and_better_price():
    s, (r,), _ = simulate([quote(0,ask=".85"),quote(160,ask=".80")])
    assert r["offer"] == D(".80") and r["limit"] == D(".85")
    assert r["gross_shares"] == D("12.5") and r["fee_shares"] == D(".0625")
    assert s["fee_value"] == D(".05") and s["final_cash"] == D("102.4375")


def test_no_lookahead_between_signal_and_arrival():
    m = [market(-2),market(-1),market(0,close_ms=T+160)]
    assert simulate(markets=m)[1][0]["status"] == "too_late"
    m[-1] = market(0,close_ms=T+170)
    assert simulate(markets=m)[1][0]["status"] == "no_fill_quote"
    s, (row,), _ = simulate([quote(0,ask=None),quote(20),quote(180)])
    assert s["fills"] == 1 and row["decision_ms"] == T+30


def test_bad_config_and_partial_input_never_publish(tmp_path,monkeypatch):
    env = study.capture_environment(study.project_root())
    monkeypatch.setattr(study,"capture_environment",lambda _:env)
    monkeypatch.setattr(study,"project_root",lambda:tmp_path)
    cfg, rounds, quotes = fixture(tmp_path)
    initial = study.plan(cfg,rounds,quotes)
    write(cfg,[spec(min_edge=".09")])
    with pytest.raises(ValueError,match="plan mismatch"):
        study.run(cfg,rounds,quotes,plan_id=initial["plan_id"],allow_research=True,allow_write=True)
    assert not (tmp_path/"data").exists()
    with pytest.raises(ValueError,match="no book"):
        study.plan(cfg,rounds,write(quotes,[]))
    write(quotes, pair())
    plan = study.plan(cfg,rounds,quotes)
    original = study.render
    def change_after_render(*args):
        original(*args)
        write(quotes,[quote(5)])
    monkeypatch.setattr(study,"render",change_after_render)
    with pytest.raises(ValueError,match="changed during replay"):
        study.run(cfg,rounds,quotes,plan_id=plan["plan_id"],allow_research=True,allow_write=True)
    assert not list((tmp_path/"data/backtest/research_runs").iterdir())


def test_plan_distinguishes_missing_books_from_unusable_window(tmp_path):
    cfg = write(tmp_path/"config.json", [spec(3, window_start_ms=100)])
    rounds = write(tmp_path/"rounds.jsonl", [market(i) for i in range(-2,3)])
    quotes = write(tmp_path/"books.jsonl", [quote(0),quote(150,2)])
    plan = study.plan(cfg,rounds,quotes)
    assert plan["rounds_without_book"] == 1
    assert plan["rounds_without_usable_window_quote"] == 2


def test_missing_or_invalid_fields_cannot_be_auto_filled(tmp_path):
    cfg, rounds, quotes = fixture(tmp_path)
    row = json.loads(rounds.read_text().splitlines()[0])
    row.pop("known_ms")
    rounds.write_text(json.dumps(row)+"\n")
    with pytest.raises(ValueError,match="known_ms"):
        study.plan(cfg,rounds,quotes)
    cfg.write_text('{"n":1,"n":2}')
    with pytest.raises(ValueError,match="duplicate field"):
        study.plan(cfg,rounds,quotes)


def test_decimal_window_rollover_and_exact_synthetic_payouts():
    # Verify the rolling half-count against an independent slice for every round.
    n = 7
    markets = [market(i, ("UP","DOWN","FLAT","UP","DOWN")[i%5]) for i in range(-n,40)]
    case = spec(40,n=n,min_edge=".01",initial_cash=1000)
    snapshots = (b for i in range(40) for b in pair(i))
    s, rows, credits = simulate(snapshots,markets,case)
    for i, row in enumerate(rows):
        assert row["up_halves"] == sum(m.up_halves for m in markets[i:i+n])
    assert len(credits) == s["fills"] > 0 and len(rows) == 40
    assert s["final_cash"] == 1000 + sum(row.get("pnl",0) for row in rows)


def test_managed_plan_and_run_use_borrowed_writer_and_task_identity(tmp_path):
    import fcntl
    from bfbt.strategy_research.runtime import RuntimeContext, InheritedAdmission
    task = tmp_path / "data/backtest/team/owned"
    task.mkdir(parents=True)
    inputs = fixture(task)
    anonymous = RuntimeContext(task)
    with pytest.raises(PermissionError, match="admitted"):
        study.plan(*inputs, runtime=anonymous)
    lock = task / "state/writer.lock"
    lock.parent.mkdir()
    with lock.open("a+") as stream:
        ctx = RuntimeContext(task, managed=True, borrowed_writer=True, writer_lock=lock,
                             admission=InheritedAdmission(((stream.fileno(), str(lock)),)))
        with pytest.raises(PermissionError, match="flock"):
            study.plan(*inputs, runtime=ctx)
        fcntl.flock(stream, fcntl.LOCK_EX)
        plan = study.plan(*inputs, runtime=ctx)
        assert plan["plan_id"] != study.plan(*inputs)["plan_id"]
        with pytest.raises(PermissionError, match="owning task"):
            study.plan(*fixture(tmp_path), runtime=ctx)
        redirect = task/"research_runs"
        redirect.symlink_to(tmp_path, target_is_directory=True)
        with pytest.raises(PermissionError, match="redirected"):
            study.run(*inputs, runtime=ctx, plan_id=plan["plan_id"], allow_research=True, allow_write=True)
        redirect.unlink()
        result = study.run(*inputs, runtime=ctx, plan_id=plan["plan_id"], allow_research=True, allow_write=True)
        assert Path(result["report"]).is_relative_to(task/"research_runs")
        ctx.admit()
        manifest = json.loads((Path(result["report"]).parent/"manifest.json").read_text())
        assert manifest["task_root"] == str(task)
