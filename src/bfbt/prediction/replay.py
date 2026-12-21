"""Single-attempt BTC 5m replay. No margin, liquidation or perpetual funding."""

from __future__ import annotations

from collections import Counter, deque
from decimal import Decimal, ROUND_DOWN, localcontext
from heapq import heappop, heappush
from itertools import groupby, islice
from typing import Callable, Iterable

from .contracts import Book, PriceBandStudy, Round, Study, StudySpec

UNIT = Decimal("0.000000000000000001")
ZERO = Decimal(0)


def _signal(side, price, size, book, market, spec):
    return {"side": side, "limit": price, "signal_size": size,
            "signal_source_ms": book.updateTimestampMs, "decision_ms": book.received_ms,
            "eligible_ms": book.received_ms + market.delay_ms + spec.latency_ms}


class Frequency:
    """Sliding consecutive slots with a monotone queue for the last publication."""

    def __init__(self, n: int):
        self.n = n
        self.window = deque()
        self.latest = deque()
        self.up = 0

    def append(self, market: Round):
        if len(self.window) == self.n:
            old = self.window.popleft()
            self.up -= old.up_halves
            if self.latest[0] == old:
                self.latest.popleft()
        while self.latest and self.latest[-1].known_ms <= market.known_ms:
            self.latest.pop()
        self.latest.append(market)
        self.window.append(market)
        self.up += market.up_halves

    @property
    def ready_ms(self):
        return self.latest[0].known_ms

    def signal(self, book: Book, market: Round, spec: Study):
        if book.received_ms < self.ready_ms:
            return None
        # Compare by integer half-counts before division, including exact thresholds.
        total = 2 * self.n
        for side, (price, size) in book.offers(market.up_index).items():
            count = self.up if side == "UP" else total - self.up
            if count >= total * (price + spec.min_edge):
                return {**_signal(side, price, size, book, market, spec),
                        "edge": Decimal(count) / total - price}
        return None  # uncrossed quotes and a positive threshold exclude two signals


class Account:
    def __init__(self, cash: Decimal):
        self.cash = self.realized = self.peak = cash
        self.drawdown = self.fees = self.spent = ZERO
        self.pending = []
        self.wins = self.flat = 0
        self.by_side = Counter()

    def release(self, through_ms: int | None, emit: Callable):
        while self.pending and (through_ms is None or self.pending[0][0] <= through_ms):
            stamp, market_id, payout, cost = heappop(self.pending)
            self.cash += payout
            self.realized += payout - cost
            self.peak = max(self.peak, self.realized)
            self.drawdown = max(self.drawdown, 1 - self.realized / self.peak)
            emit({"credited_ms": stamp, "market_id": market_id, "payout": payout,
                  "cash": self.cash, "realized_balance": self.realized})

    def fill(self, row: dict, market: Round, spec: StudySpec, price: Decimal):
        # Budget buys whole 10^-18 share units. Fee paid in shares, never charged twice.
        gross = (spec.stake / price).quantize(UNIT, rounding=ROUND_DOWN)
        cost = gross * price
        fee = (gross * min(price, 1 - price) * market.fee_bps / 10_000 / price
               ).quantize(UNIT, rounding=ROUND_DOWN)
        net = gross - fee
        won = row["side"] == market.outcome
        flat = market.outcome == "FLAT"
        payout = net / 2 if flat else net if won else ZERO
        self.cash -= cost
        self.spent += cost
        self.fees += fee * price
        self.wins += won
        self.flat += flat
        self.by_side[row["side"]] += 1
        heappush(self.pending, (market.credited_ms, market.market_id, payout, cost))
        row.update(status="filled", gross_shares=gross, fee_shares=fee, net_shares=net,
                   paid=cost, payout=payout, pnl=payout - cost, cash_after_fill=self.cash)


def _trigger(spec: StudySpec, market: Round, history: Frequency | None, book: Book, row: dict):
    """Evaluate only the received quote. A price band has no publication clock."""
    if not book.usable_signal_quote(market, spec):
        if (isinstance(spec, PriceBandStudy) and not row["usable"] and book.trading
                and book.received_ms - book.updateTimestampMs <= spec.max_age_ms):
            row["status"] = "missing_side"
        return None
    if isinstance(spec, PriceBandStudy):
        row["usable"] += 1
        row["status"] = "outside_band"
        price, size = book.offers(market.up_index)[spec.side]
        if spec.price_min <= price <= spec.price_max:
            return _signal(spec.side, price, size, book, market, spec)
        return None
    assert history is not None
    if book.received_ms < history.ready_ms:
        row["status"] = "unpublished"
        return None
    row["usable"] += 1
    row["status"] = "below_edge"
    return history.signal(book, market, spec)


def _attempt(spec, market, history, snapshots, account, credit, row):
    row["status"] = "no_book"
    for book in snapshots:
        row["snapshots"] += 1
        if book.received_ms >= market.close_ms:
            continue
        fresh = book.received_ms - book.updateTimestampMs <= spec.max_age_ms
        if not fresh:
            row["stale"] += 1
        if "decision_ms" not in row:
            if not book.in_window(market, spec):
                continue
            row["window_quotes"] += 1
            signal = _trigger(spec, market, history, book, row)
            if not signal:
                continue
            row.update(signal)
            account.release(book.received_ms, credit)
            row["cash_at_signal"] = account.cash
            if account.cash < spec.stake:
                row["status"] = "insufficient_cash"
                return
            if row["eligible_ms"] >= market.close_ms:
                row["status"] = "too_late"
                return
            row["status"] = "no_fill_quote"
            continue

        # One fill-or-kill attempt. Never search a later book for a better execution.
        if book.received_ms <= row["decision_ms"] or book.updateTimestampMs < row["eligible_ms"]:
            continue
        row.update(fill_source_ms=book.updateTimestampMs, fill_check_ms=book.received_ms)
        offer = book.offers(market.up_index).get(row["side"])
        expired = book.received_ms - row["eligible_ms"] > spec.max_wait_ms
        # Preserve rejected quotes for the band audit without changing the v1 frequency ledger.
        if isinstance(spec, PriceBandStudy):
            row.update(fill_trading=book.trading, fill_stale=not fresh, wait_expired=expired)
        if offer and (isinstance(spec, PriceBandStudy) or (fresh and not expired and book.trading)):
            row.update(offer=offer[0], offer_size=offer[1])
        if not fresh or expired:
            row["status"] = "stale_fill"
            return
        if not book.trading or not offer:
            row["status"] = "unavailable"
            return
        price, size = offer
        if price > row["limit"]:
            row["status"] = "price_moved"
        elif size * price < spec.stake:
            row["status"] = "insufficient_depth"
        else:
            account.release(book.received_ms, credit)
            account.fill(row, market, spec, price)
        return
    if row["status"] == "no_book" and row["snapshots"]:
        row["status"] = "no_usable_quote" if row["window_quotes"] else "no_window_quote"


def replay(spec: StudySpec, markets: dict[int, Round], snapshots: Iterable[Book],
           record: Callable, credit: Callable) -> dict:
    """Consume validated round-ordered inputs and stream a decision and settlement ledger."""
    with localcontext() as context:
        context.prec = 60
        rounds = iter(markets.values())
        history = Frequency(spec.n) if isinstance(spec, Study) else None
        if history is not None:
            for market in islice(rounds, history.n):
                history.append(market)
        account = Account(spec.initial_cash)
        groups = groupby(snapshots, lambda book: book.marketId)
        group = next(groups, None)
        statuses = Counter()
        signals = 0
        for market in rounds:
            row = {"market_id": market.market_id, "start_ms": market.start_ms,
                   "snapshots": 0, "window_quotes": 0,
                   "usable": 0, "stale": 0, "fee_bps": market.fee_bps,
                   "delay_ms": market.delay_ms, "close_ms": market.close_ms}
            if isinstance(spec, PriceBandStudy):
                row.update(rule_side=spec.side, price_min=spec.price_min, price_max=spec.price_max)
            else:
                row["history_known_ms"] = history.ready_ms
            active = group is not None and group[0] == market.market_id
            _attempt(spec, market, history, group[1] if active else (), account, credit, row)
            if active:
                group = next(groups, None)  # also validates unneeded tail updates
            if history is not None and row["usable"]:
                row.update(up_halves=history.up, p_up=Decimal(history.up) / (2 * history.n))
            # Ex-post labels enter evidence only after this round's decision has finished.
            row.update(outcome=market.outcome, known_ms=market.known_ms, credited_ms=market.credited_ms)
            record(row)
            statuses[row["status"]] += 1
            signals += "decision_ms" in row
            if history is not None:
                history.append(market)
        if group is not None:
            raise ValueError("unconsumed book group")
        account.release(None, credit)
        fills = statuses["filled"]
        missing = sum(statuses[key] for key in
                      ("no_book", "no_window_quote", "no_usable_quote", "missing_side",
                       "no_fill_quote", "stale_fill"))
        return {
            "rounds": sum(statuses.values()), "signals": signals, "fills": fills,
            "status_counts": dict(statuses), "quote_limited_rounds": missing,
            "by_side": dict(account.by_side), "wins": account.wins, "flat": account.flat,
            "losses": fills - account.wins - account.flat,
            "win_rate_ex_flat": (Decimal(account.wins) / (fills - account.flat)
                                 if fills > account.flat else None),
            "spent": account.spent, "fee_value": account.fees,
            "final_cash": account.cash, "pnl": account.cash - spec.initial_cash,
            "return": account.cash / spec.initial_cash - 1,
            "realized_drawdown": account.drawdown,
        }
