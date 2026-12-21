"""Synthetic A60 isolated margin, force-transfer, funding and recovery checks."""
from datetime import timedelta
import json
from pathlib import Path

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from bfbt.config.backtest import BacktestConfig
from bfbt.engine.v2 import run_v2_backtest
from bfbt.engine.v2_chunked import run_v2_backtest_chunked
from bfbt.engine.vectorized import BacktestError
from bfbt.metrics.attribution import compute_return_attribution
from bfbt.metrics.performance import compute_performance_metrics
from test_acceptance_54_event_funding import (
    START, VERSION, SYMS, cfg, market, strategy, events, _rankings, _targets,
)

A, B, C = SYMS


def config(*, chunk=False, funded=False, leverage=5., cash=1000., stop=False, fee=0., slip=0.):
    raw = cfg(chunk=chunk).model_dump(mode="python")
    raw["capital"].update(margin_model="isolated", initial_equity=cash, reserved_cost_buffer=0.,
                          isolated=dict(maintenance_margin_rate=.05, liquidation_fee_rate=.01))
    raw["risk"].update(enforce_liquidation=True, leverage=leverage)
    raw["risk"]["symbol_exits"]["stop_loss"]["enabled"] = stop
    raw["valuation"]["price"] = "mark_close"
    raw["portfolio"]["constraints"] = {}
    raw["execution"]["funding"]["enabled"] = funded
    if fee:
        raw["execution"]["fee"] = dict(model="fixed_bps", taker_bps=fee)
    if slip:
        raw["execution"]["slippage"] = dict(model="fixed_bps", bps=slip)
    return BacktestConfig.model_validate(raw)


def bars(changes=()):
    rows = market().collect().to_dicts()
    for hour, symbol, updates in changes:
        for row in rows:
            if row["open_time"] == START + timedelta(hours=hour) and row["symbol"] == symbol:
                row.update(updates)
    return pl.DataFrame(rows).lazy()


def execute(changes=(), *, c=None, signals=None, trade=None, funding=None, mark=None, root=None):
    c = c or config(funded=funding is not None, chunk=root is not None)
    args = (signals if signals is not None else strategy(), _targets(), _rankings(),
            trade if trade is not None else market(), mark if mark is not None else bars(changes), funding)
    kwargs = dict(config=c, base_interval="1h", portfolio_version="a60", bars_dataset_version=VERSION,
                  mark_dataset_version=VERSION, funding_dataset_version="fund-a54" if funding is not None else None)
    if root is not None:
        return run_v2_backtest_chunked(*args, **kwargs, execution_start=START,
                                       execution_end=c.run.end, output_root=root)
    return run_v2_backtest(*args, **kwargs)


def one():
    return strategy().filter(pl.col("symbol") == A)


@pytest.mark.parametrize("side,extreme,level", [("LONG", {"low": 80.}, 80/.95),
                                               ("SHORT", {"high": 120.}, 120/1.05)])
def test_mark_crossing_recovery_and_fees(side, extreme, level):
    signals = one().with_columns(pl.lit(side).alias("side"))
    r = execute([(0, A, extreme)], signals=signals, c=config(fee=4, slip=2))
    event = r.risk_events.row(0, named=True)
    assert event["liquidation_phase"] == "intrabar"
    assert event["trigger_level"] == pytest.approx(level)
    assert event["liquidation_fee"] == pytest.approx(level * .05)
    assert r.linked_trades["priority"].to_list() == [400, 0]
    assert r.linked_trades.item(1, "source_event_id") == event["event_id"]
    assert r.checkpoint.position.cash_balance == pytest.approx(
        1000 + (1 if side == "LONG" else -1) * 5 * (level-100) - 500*.0006 - 5*level*.0106
    )
    assert r.result.returns.collect().item(0, "turnover") == pytest.approx((500+5*level)/1000)
    assert r.result.returns.collect().item(1, "turnover") == 0
    compute_return_attribution(r.result.returns)


def test_gap_priority_pending_stop_and_bankruptcy_do_not_touch_peer():
    r = execute([(2, A, dict(open=30., low=30.))], c=config(stop=True),
                trade=bars([(1, A, dict(low=95.))]), signals=strategy([(2, A, "SHORT")]))
    assert r.checkpoint.position.cash_balance == pytest.approx(900)
    assert set(r.checkpoint.position.positions["symbol"]) == {B, C}
    assert r.checkpoint.risk.pending_intents.is_empty()
    assert r.checkpoint.isolated_state["liquidations"] == 1
    assert r.checkpoint.isolated_state["bankruptcy_offsets"] == pytest.approx(251.5)
    assert r.result.returns.collect().item(2, "bankruptcy_offset") == pytest.approx(.2515)
    assert r.risk_events["reason_code"].to_list() == ["SUPPRESSED_BY_HIGHER_PRIORITY", "ISOLATED_LIQUIDATION"]
    assert r.arbitration_trace.filter(pl.col("outcome") == "SUPPRESSED").height == 2
    assert r.linked_trades.item(-1, "reference_price") == 30.


def test_no_cross_financing_from_winners_and_entry_basis_lock():
    signals = pl.concat([one(), strategy([(1, B, "LONG")]).filter(pl.col("signal_time") == START)])
    r = execute([(1, A, dict(open=200., high=200., close=200.))],
                trade=bars([(1, A, dict(open=200., high=200., close=200.))]),
                signals=signals, c=config(cash=150.))
    positions = r.result.positions.collect().filter(pl.col("timestamp") == START+timedelta(hours=2))
    assert positions["used_margin"].to_list() == pytest.approx([100, 50])
    assert positions.item(0, "available_margin") == pytest.approx(0)
    assert positions.item(0, "maintenance_margin") == pytest.approx(50)


def test_total_loss_stays_flat_and_linked_same_clock():
    r = execute([(0, A, dict(open=50., low=50.))], signals=one(), c=config(cash=100.))
    assert r.linked_trades["fill_time"].n_unique() == 1
    assert r.linked_trades["instruction_id"].n_unique() == 2
    assert r.result.returns.collect()["net_return"].to_list() == [-1.] + [0.]*8
    assert compute_performance_metrics(r.result.returns, base_interval="1h").total_return == -1.
    assert "isolated_account_depleted" in r.result.warnings


def test_funding_triggers_before_next_event_no_recharge():
    r = execute(signals=one(), funding=events([(1.5, A, .16, 100.), (1.75, A, .01, 100.)]))
    assert r.funding_events["status"].to_list() == ["settled", "no_position"]
    assert r.risk_events.item(0, "evaluation_time") == START + timedelta(hours=1.5)
    assert r.risk_events.item(0, "isolated_collateral") == pytest.approx(20)
    assert r.checkpoint.position.cash_balance == pytest.approx(915)


def test_missing_mark_rejected_even_with_trade_close():
    with pytest.raises(BacktestError, match="isolated mark"):
        execute(mark=market().filter((pl.col("symbol") != A) | (pl.col("open_time") != START+timedelta(hours=1))))
    with pytest.raises(BacktestError, match="discontinuous"):
        execute(trade=market().filter(pl.col("open_time") != START+timedelta(hours=2)))


def test_contract_bounds_legacy_and_matrix():
    assert "isolated" not in cfg().model_dump()["capital"]
    for path, changes in [
        ("risk", dict(enforce_liquidation=False)), ("risk", dict(leverage=20.)),
        ("valuation", dict(price="trade_close")), ("capital", dict(isolated=None)),
        ("capital", dict(margin_model="simple_cross")),
        ("capital", dict(isolated=dict(maintenance_margin_rate=.01, liquidation_fee_rate=-1))),
        ("engine", dict(backend="fast_matrix", purpose="research")),
    ]:
        raw = config().model_dump(mode="python")
        raw.setdefault(path, {}).update(changes)
        with pytest.raises(ValueError):
            BacktestConfig.model_validate(raw)


def test_recovery_funding_bucket_and_forced_exit(tmp_path, monkeypatch):
    import bfbt.engine.v2_chunked as module
    root = tmp_path/"data/backtest/a60"
    inputs = dict(changes=[(2, A, dict(low=84.5)), (4, B, dict(open=30., low=30.))],
                  funding=events([(2, A, .01, 100.), (3, A, .02, 100.)]))
    continuous = execute(**inputs)
    original = module._run_supervised_worker

    def interrupt(request, **kwargs):
        if request.chunk.ordinal == 2:
            raise RuntimeError("synthetic interruption")
        return original(request, **kwargs)

    monkeypatch.setattr(module, "_run_supervised_worker", interrupt)
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        execute(**inputs, root=root)
    monkeypatch.setattr(module, "_run_supervised_worker", original)
    resumed = execute(**inputs, root=root)
    assert resumed.audit_result_hash == execute(**inputs, root=root).audit_result_hash
    assert resumed.checkpoint.isolated_state == continuous.checkpoint.isolated_state
    assert resumed.checkpoint.isolated_state["liquidations"] == 2
    assert resumed.checkpoint.position.cash_balance == continuous.checkpoint.position.cash_balance
    for key in ("positions", "costs", "returns", "trades"):
        skip = ["run_id", "instruction_id", "source_event_id"] if key == "trades" else ["run_id"]
        assert_frame_equal(getattr(resumed.result, key).collect().drop(skip),
                           getattr(continuous.result, key).collect().drop(skip))
    assert_frame_equal(resumed.risk_events.collect().drop("run_id", "event_id"),
                       continuous.risk_events.drop("run_id", "event_id"))
    assert_frame_equal(resumed.funding_events.collect().drop("run_id"), continuous.funding_events.drop("run_id"))
    assert {json.loads(p.read_text())["checkpoint_codec_version"] for p in root.rglob("state/engine.json")} == {"event-isolated/v8"}


def test_public_configuration_and_entrypoints():
    import yaml
    from bfbt.strategy_research.rules import capabilities
    assert capabilities()["margin_models"]["isolated"]["settings"]["risk.enforce_liquidation"]
    from bfbt.engine import run_event_backtest, run_event_backtest_chunked
    assert run_event_backtest is run_v2_backtest
    assert run_event_backtest_chunked is run_v2_backtest_chunked
    base = Path(__file__).resolve().parents[2]
    raw = yaml.safe_load((base/"configs/backtest_event.example.yaml").read_text())
    assert raw["config_version"] == "event"
    parsed = BacktestConfig.model_validate(raw)
    assert parsed.risk.enforce_liquidation
    raw["config_version"] = "v2"
    assert parsed.model_dump() == BacktestConfig.model_validate(raw).model_dump()


def test_partial_release_add_and_reversal():
    signals = strategy([(1, A, "LONG"), (2, A, "SHORT"), (3, A, "SHORT")]).filter(pl.col("symbol") == A)
    raw = config(funded=True).model_dump(mode="python")
    raw["portfolio"]["sizing"]["reverse_policy"] = "net_delta"
    r = execute(signals=signals, funding=events([(1, A, .01, 100.)]), c=BacktestConfig.model_validate(raw))
    positions = r.result.positions.collect()
    assert positions["used_margin"].head(3).to_list() == pytest.approx([95., 195., 97.5])
    assert r.checkpoint.position.positions.is_empty()
    assert r.checkpoint.position.cash_balance == 995.


def test_reverse_releases_only_old_bucket_and_starts_new_basis():
    r = execute(signals=strategy([(1, A, "SHORT")]).filter(pl.col("symbol") == A),
                funding=events([(1, A, .01, 100.)]))
    assert r.checkpoint.position.positions.item(0, "isolated_collateral") == 100
    assert r.checkpoint.position.positions.item(0, "quantity") == -5
    assert r.checkpoint.position.cash_balance == 995.


@pytest.mark.parametrize("trigger", ["trade", "mark"])
def test_base_mark_clock_precedes_coarse_risk_and_boundary_payment(trigger):
    raw = config(funded=True, stop=True).model_dump(mode="python")
    raw["risk"].update(evaluation_interval="3h", trigger_price=trigger, fill_model="same_bar_trigger")
    trade = bars([(1, A, dict(low=90.))]).with_columns(
        pl.lit(1).alias("trades"), *[pl.lit(1.).alias(key) for key in
                                    ("volume", "quote_volume", "taker_buy_volume", "taker_buy_quote_volume")]
    )
    r = execute([(1, A, dict(low=80.))], signals=one(), trade=trade,
                funding=events([(2, A, -.1, 100.)]), c=BacktestConfig.model_validate(raw))
    assert r.risk_events["event_type"].to_list() == ["isolated_liquidation"]
    assert r.funding_events.item(0, "status") == "no_position"
    assert r.linked_trades.item(-1, "fill_time") == START + timedelta(hours=2)


def test_standard_strategy_and_report(tmp_path):
    from test_acceptance_51_strategy_research import prepared, grant
    from bfbt.strategy_research.runtime import reference
    from bfbt.strategy_research.service import freeze, load_plan, run_plan
    from bfbt.data.schemas import get_schema_definition
    ctx, request = prepared(tmp_path)
    snapshot_path = Path(request.market["snapshot"].path)
    snapshot = json.loads(snapshot_path.read_text())
    snapshot["datasets"].append({
        **snapshot["datasets"][0], "dataset_name": "mark_bars", "dataset_version": "mark-a60",
        "schema_fingerprint": get_schema_definition("mark_bars", "v1").fingerprint,
    })
    snapshot_path.write_text(json.dumps(snapshot))
    marks = ctx.task_root/"mark.parquet"
    pl.read_parquet(ctx.task_root/"bars.parquet").with_columns(
        pl.lit("mark-a60").alias("dataset_version"), pl.lit(1.).alias("low")
    ).write_parquet(marks)
    raw = request.backtest.model_dump(mode="python")
    raw["execution"]["fee"] = {"model": "fixed_bps", "taker_bps": 4}
    raw["execution"]["slippage"] = {"model": "fixed_bps", "bps": 2}
    raw["capital"] = config().capital.model_dump(mode="python")
    raw["risk"].update(enforce_liquidation=True, leverage=5.)
    raw["valuation"]["price"] = "mark_close"
    request = request.model_copy(update={
        "backtest": BacktestConfig.model_validate(raw), "mark_version": "mark-a60",
        "market": {**request.market, "snapshot": reference(snapshot_path), "mark_bars": reference(marks)},
    })
    ref = freeze(request, ctx, allow_write=True)
    plan, _ = load_plan(ctx, ref)
    result = run_plan(ctx, ref, grant(plan["plan_hash"]), allow_write=True)
    assert result["status"] == "succeeded"
    root = Path(result["native_report"]).parent
    audit = pl.read_parquet(root/"tables/risk_events.parquet")
    assert audit.height and audit["liquidation_fee"].sum() > 0
    trades = pl.read_parquet(root/"tables/trades.parquet")
    assert trades["liquidation_fee_amount"].sum() == pytest.approx(audit["liquidation_fee"].sum())
    assert trades["fee_amount"].sum() == pytest.approx(
        trades["notional"].sum() * .0004 + audit["liquidation_fee"].sum())
    for lang, title in [("en", "Isolated Liquidations"), ("zh-CN", "逐仓强平")]:
        page = (root/f"report.{lang}.html").read_text()
        assert title in page and "ISOLATED_LIQUIDATION" in page
        assert page.count('<div class="point-wide">') == 2
        assert 'id="point-ledger-costs"' in page and 'id="point-costs"' in page
        assert ".point-kpis .point-time-card,.point-kpis .point-wide{grid-column:1/-1}" in page
        assert ".point-kpis{display:grid;grid-template-columns:repeat(3,minmax(0,1fr))" in page
        assert "point-kpis{grid-template-columns:" not in page
        assert page.count('class="point-primary point-time-card"') == 2


def test_replay_sweep_event_parameters():
    from test_acceptance_29_replay_sweep import _config, _bars, _selections, START as start
    from bfbt.research.replay_sweep import ReplaySweepCandidate, run_replay_sweep, run_chunked_replay_sweep
    from bfbt.portfolio.ranking import RANKING_SCHEMA

    def candidates(mode):
        raw = _config(margin=10., mode=mode).model_dump(mode="python")
        raw["risk"]["enforce_liquidation"] = True
        raw["valuation"]["price"] = "mark_close"
        for fee in (.01, .02):
            raw["capital"].update(margin_model="isolated", isolated=dict(
                maintenance_margin_rate=.05, liquidation_fee_rate=fee))
            yield ReplaySweepCandidate(str(fee), BacktestConfig.model_validate(raw))

    common = dict(base_interval="1m", factor_version="factor-a29", universe_version="universe-a29",
                  bars_dataset_version="bars-a29", mark_dataset_version="bars-a29", funding_dataset_version=None)
    marks = _bars().with_columns(pl.lit(1.).alias("low"), pl.lit(1e4).alias("high"))
    ranks = pl.DataFrame(schema=RANKING_SCHEMA)
    a = run_replay_sweep(candidates=tuple(candidates("in_memory")), selections=_selections(), rankings=ranks,
                         trade_bars=_bars(), mark_bars=marks, funding=None, **common)
    b = run_chunked_replay_sweep(candidates=tuple(candidates("chunked")), selections=_selections().lazy(),
                                rankings=ranks.lazy(), trade_bars=_bars().lazy(), mark_bars=marks.lazy(),
                                funding=None, execution_start=start, execution_end=start+timedelta(minutes=5), **common)
    assert a[0].ending_equity > a[1].ending_equity
    for first, second in zip(a, b):
        assert first.ending_equity == pytest.approx(second.ending_equity)
        assert first.trade_count == second.trade_count


def test_same_bar_stop_cannot_win_against_liquidation():
    raw = config(stop=True).model_dump(mode="python")
    raw["risk"].update(fill_model="same_bar_trigger", trigger_price="mark")
    result = execute([(0, A, dict(low=80.))], signals=one(), c=BacktestConfig.model_validate(raw))
    assert result.risk_events["event_type"].to_list() == ["isolated_liquidation"]
    assert result.linked_trades.height == 2
    assert result.result.returns.collect().item(1, "fee_cost") == 0.


def test_no_false_liquidation_from_trade_price_or_mark_above_threshold():
    r = execute([(0, A, {"low": 80/.95 + .001})], trade=bars([(0, A, {"low": 1.})]), signals=one())
    assert r.risk_events.is_empty()
    assert r.checkpoint.position.cash_balance == 1000.
    assert r.result.positions.collect().item(0, "liquidation_threshold") == pytest.approx(80/.95)
    touched = execute([(0, A, {"low": 80/.95})], signals=one())
    assert touched.checkpoint.isolated_state["liquidations"] == 1


@pytest.mark.parametrize("kind", ["cohort_rank", "buffered_rank"])
def test_rank_templates_reconcile_on_transfer(kind):
    from test_acceptance_52_rank_templates import spec, cfg as template_config, bars as minute_bars, signals
    from bfbt.strategy_research.policy import StrategyPolicy
    recipe = spec(kind)
    raw = template_config(recipe).model_dump(mode="python")
    raw["capital"] = config().capital.model_dump(mode="python")
    raw["risk"].update(enforce_liquidation=True, leverage=5.)
    raw["valuation"]["price"] = "mark_close"
    result = run_v2_backtest(
        signals(stop=1), _targets(), _rankings(), minute_bars(),
        minute_bars().with_columns(pl.lit(1.).alias("low")), None,
        config=BacktestConfig.model_validate(raw), base_interval="1m", portfolio_version="a60",
        bars_dataset_version=VERSION, mark_dataset_version=VERSION, funding_dataset_version=None,
        strategy_policy=StrategyPolicy(recipe))
    assert result.risk_events.height and result.checkpoint.position.positions.is_empty()
    assert not result.checkpoint.strategy_state["rank_state"].get("cohorts")


def test_rolling_resets_only_after_settled_transfer():
    raw = config().model_dump(mode="python")
    raw["portfolio"].update(
        holding=dict(mode="single_position_replace", existing_signal="ignore"),
        sizing=dict(mode="rolling_margin", rolling_initial_margin=100, rolling_reset_margin=50,
                    rolling_min_margin=30, rolling_max_margin=200, reverse_policy="flatten_only"))
    result = execute([(0, A, dict(low=70.))], signals=one(), c=BacktestConfig.model_validate(raw))
    assert result.checkpoint.position.rolling_reset_count == 1
    assert result.checkpoint.position.rolling_margin == 50.
    assert result.checkpoint.position.rolling_active_margin is None


@pytest.mark.parametrize("isolated", [True, False])
def test_selected_open_cost_and_same_bar_exit_book_once(tmp_path, isolated):
    from bfbt.reports.renderer import _interactive_payload, _report_metrics, _trade_data
    raw = config(stop=True, fee=4., slip=2.).model_dump(mode="python")
    raw["risk"]["fill_model"] = "same_bar_trigger"
    if not isolated:
        raw["capital"].pop("isolated")
        raw["capital"]["margin_model"] = "simple_cross"
        raw["risk"]["enforce_liquidation"] = False
    signal = one().with_columns(pl.lit(START).alias("signal_time"))
    r = execute(signals=signal, trade=bars([(1, A, dict(low=95.))]), c=BacktestConfig.model_validate(raw))
    returns = r.result.returns.collect()
    trades = r.linked_trades
    assert trades["cost_booking_time"].to_list() == [START+timedelta(hours=2)]*2
    assert trades["fee_amount"].to_list() == pytest.approx([.2, .198])
    assert trades["slippage_amount"].to_list() == pytest.approx([.1, .099])
    assert returns["fee_cost"].to_list() == pytest.approx([0., .398/1000] + [0.]*7)
    assert returns["slippage_cost"].sum() == pytest.approx(.199/1000)
    tables = tmp_path/"tables"
    tables.mkdir()
    returns.write_parquet(tables/"returns.parquet")
    for legacy in (False, True):
        saved = (trades.drop("cost_booking_time", "fee_amount", "slippage_amount", "liquidation_fee_amount")
                 if legacy else trades)
        saved.write_parquet(tables/"trades.parquet")
        data = json.loads(_interactive_payload(tmp_path, returns, source_return_rows=9, execution=raw["execution"]))
        opening = data["points"][0]
        assert opening["fee_cost"] == 0
        rows = data["snapshots"][opening["timestamp"]]["trades"]
        fill = dict(zip(data["row_schemas"]["trades"], rows[0], strict=True))
        assert fill["fee_amount"] == pytest.approx(.2)
        assert fill["slippage_amount"] == pytest.approx(.1)
        assert bool(fill.get("cost_booking_time")) != legacy
        totals = _report_metrics({}, {"backtest": raw}, _trade_data(tmp_path)[0])["attribution"]
        assert totals["fee_cost_amount"] == pytest.approx(.398)
