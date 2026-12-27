"""Order state machine. The same code manages paper and broker trades.

Trade states: PENDING -> WORKING -> OPEN -> CLOSED, or TORN / EXPIRED / CANCELLED / REJECTED.
Only one protective stop and one target rest at a time, so exits can never add up to more than the
position. The broker's order book is the source of truth on every sync.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from typing import Callable

from ..db import Database, Order, Trade
from ..money import round_tick
from . import costs
from .broker import LIVE_STATUSES, BrokerAdapter, BrokerOrder, OrderReq

log = logging.getLogger("dalal.oms")
ACTIVE = ("PENDING", "WORKING", "OPEN")
STOP_LIMIT_BUFFER = 0.003  # stop-limit price sits 0.3% past the trigger
UNCONFIRMED_ENTRY_S = 30  # how long an order with no reply may take to show up in the broker's book
UNCONFIRMED_EXIT_S = 10  # shorter for exits: the position is waiting for protection
EXIT_BUFFER = 0.005  # marketable exit limit is 0.5% through the market


class EntryBlocked(RuntimeError):
    pass


def _tick_paise(paise: float, mode: str) -> int:
    return int(round(round_tick(paise / 100, mode=mode) * 100))


def split_quantity(qty: int) -> list[int]:
    """50 / 30 / 20 across three targets; a single 2R target when it cannot be split sensibly."""
    if qty < 5:
        return [0, qty, 0]
    first, second = int(qty * 0.5), int(qty * 0.3)
    return [first, second, qty - first - second]


def direction(trade: Trade) -> int:
    return 1 if trade.side == "LONG" else -1


class OrderManager:
    def __init__(self, db: Database, broker_for: Callable[[str], BrokerAdapter], notify=lambda *a: None):
        self.db = db
        self.broker_for = broker_for
        self.notify = notify  # (kind, trade, message)
        self.lock = threading.RLock()
        self.clock = time.monotonic
        self._unconfirmed: dict[str, float] = {}  # tag -> when it was first missing from the book
        self.entry_guard: Callable[[Trade], str | None] = lambda trade: None
        # client order tags must never collide with ones from an earlier database on the same broker account
        self.tag_prefix = db.get("tag_prefix")
        if not self.tag_prefix:
            self.tag_prefix = "D" + secrets.token_hex(2)
            db.put("tag_prefix", self.tag_prefix)

    # ------------------------------------------------------------------ orders
    def _save_from_book(self, row: Order, found: BrokerOrder, now: int) -> None:
        row.status, row.broker_id = found.status, found.broker_id or row.broker_id
        row.filled_qty, row.avg_paise, row.message = found.filled_qty, found.avg_paise, found.message
        row.updated_ts = now
        self.db.save(row)

    def _place(self, trade: Trade, role: str, side: str, kind: str, qty: int, price: int, trigger: int, now: int,
               close_ref: int | None = None) -> Order:
        count = len(self.db.orders(trade.id))
        row = Order(trade_id=trade.id, tag=f"{self.tag_prefix}{trade.id}{role}{count}", role=role, symbol=trade.symbol, side=side,
                    kind=kind, qty=qty, price_paise=price, trigger_paise=trigger, status="NEW",
                    destination=trade.destination, created_ts=now, updated_ts=now)
        row = self.db.save(row)  # written before sending, so a crash can never lose track of it
        req = OrderReq(row.tag, row.symbol, side, kind, qty, price, trigger, group=str(trade.id))
        broker = self.broker_for(trade.destination)
        send = (lambda: broker.close(req, close_ref)) if close_ref is not None else (lambda: broker.place(req))
        try:
            self._save_from_book(row, send(), now)
            return row
        except EntryBlocked:
            raise
        except Exception as exc:
            log.warning("order %s: no clear reply: %s", row.tag, exc)
            row.message = str(exc)[:200]
        try:
            found = broker.orders().get(row.tag)
        except Exception:
            found = None
        if found:
            self._save_from_book(row, found, now)
            return row
        # Never send it again: the book can lag, and the first one may still arrive. `refresh` keeps looking.
        row.status = "UNKNOWN"
        self._unconfirmed[row.tag] = self.clock()
        self.db.save(row)
        return row

    def _cancel(self, trade: Trade, row: Order, now: int) -> None:
        if row.status not in LIVE_STATUSES:
            return
        try:
            self._save_from_book(row, self.broker_for(trade.destination).cancel(row.tag), now)
        except Exception as exc:
            log.warning("cancel %s failed: %s", row.tag, exc)

    def refresh(self, trade: Trade, now: int) -> list[Order]:
        rows = self.db.orders(trade.id)
        if not any(r.status in LIVE_STATUSES for r in rows):
            return rows
        try:
            book = self.broker_for(trade.destination).orders()
        except Exception as exc:
            log.warning("order book unavailable: %s", exc)
            return rows
        for r in rows:
            found = book.get(r.tag)
            if found:
                self._unconfirmed.pop(r.tag, None)
                if (found.status, found.filled_qty, found.avg_paise) != (r.status, r.filled_qty, r.avg_paise):
                    self._save_from_book(r, found, now)
            elif r.status in ("UNKNOWN", "NEW"):  # NEW: the app stopped between saving and sending
                # wall clock, because `now` can be a candle time several minutes old
                waited = self.clock() - self._unconfirmed.setdefault(r.tag, self.clock())
                if waited > (UNCONFIRMED_ENTRY_S if r.role == "ENTRY" else UNCONFIRMED_EXIT_S):
                    self._unconfirmed.pop(r.tag, None)
                    r.status, r.message = "REJECTED", "no reply, and not found in the order book: check your broker app"
                    self.db.save(r)
        return rows

    # ------------------------------------------------------------------ entry
    def submit_entry(self, trade_id: int, now: int) -> Trade:
        with self.lock:
            trade = self.db.trade(trade_id)
            if trade is None or trade.state != "PENDING":
                raise EntryBlocked("This slip is no longer waiting")  # a second click can never send twice
            blocked = self.entry_guard(trade)
            if blocked:
                raise EntryBlocked(blocked)
            trade.state = "WORKING"
            self.db.save(trade)
            side = "BUY" if trade.side == "LONG" else "SELL"
            row = self._place(trade, "ENTRY", side, "LIMIT", trade.qty, trade.entry_paise, 0, now)
            if row.status == "REJECTED":
                trade.state, trade.note, trade.closed_ts = "REJECTED", row.message or "entry order rejected", now
                self.db.save(trade)
                self.notify("rejected", trade, trade.note)
            else:
                self.notify("placed", trade, f"Limit {side} {trade.qty} {trade.symbol} at {trade.entry_paise / 100:.2f}")
                self.sync(trade.id, now)
            return self.db.trade(trade.id)

    def drop(self, trade_id: int, state: str, note: str, now: int) -> Trade:
        """Cancel a slip or resting entry. A partly filled entry keeps its position and stays managed."""
        with self.lock:
            trade = self.db.trade(trade_id)
            if trade.state == "PENDING":
                trade.state, trade.note, trade.closed_ts = state, note, now
                self.db.save(trade)
                self.notify(state.lower(), trade, note)
            elif trade.state == "WORKING":
                trade.note = note
                self.db.save(trade)
                for row in self.db.orders(trade.id):
                    if row.role == "ENTRY":
                        self._cancel(trade, row, now)
                self.sync(trade_id, now)
                trade = self.db.trade(trade_id)
                if trade.state == "CANCELLED":
                    trade.state = state
                    self.db.save(trade)
                    self.notify(state.lower(), trade, note)
            return self.db.trade(trade_id)

    # ------------------------------------------------------------------ sync
    def breakeven_paise(self, trade: Trade) -> int:
        per_share = costs.round_trip(trade.side, trade.filled_qty, trade.entry_fill_paise, trade.entry_fill_paise) / max(1, trade.filled_qty)
        return _tick_paise(trade.entry_fill_paise + direction(trade) * per_share, "up" if trade.side == "LONG" else "down")

    def sync(self, trade_id: int, now: int, price_paise: int | None = None) -> Trade:
        """Reconcile with the broker and make the resting exits match the position. Safe to call repeatedly."""
        with self.lock:
            trade = self.db.trade(trade_id)
            if trade.state not in ("WORKING", "OPEN"):
                return trade
            rows = self.refresh(trade, now)
            entry = next((r for r in rows if r.role == "ENTRY"), None)
            if entry is None:
                trade.state, trade.note, trade.closed_ts = "CANCELLED", trade.note or "entry was never sent", now
                self.db.save(trade)
                return trade
            if entry.filled_qty <= 0:
                if entry.status in ("CANCELLED", "REJECTED"):
                    trade.state, trade.closed_ts = entry.status, now
                    trade.note = trade.note or entry.message
                    self.db.save(trade)
                return trade

            if trade.state == "WORKING":
                trade.state, trade.opened_ts = "OPEN", now
                trade.filled_qty, trade.entry_fill_paise = entry.filled_qty, entry.avg_paise or trade.entry_paise
                self.notify("filled", trade, f"Entry filled: {entry.filled_qty} {trade.symbol}")
            trade.filled_qty, trade.entry_fill_paise = entry.filled_qty, entry.avg_paise or trade.entry_paise
            exits = [r for r in rows if r.role != "ENTRY"]
            trade.open_qty = trade.filled_qty - sum(r.filled_qty for r in exits)
            out_side = "SELL" if trade.side == "LONG" else "BUY"
            back_side = "BUY" if out_side == "SELL" else "SELL"

            if trade.open_qty < 0:  # exits overshot: flatten the unwanted position
                if not any(r.role == "EXIT" and r.side == back_side and r.status in LIVE_STATUSES for r in rows):
                    ref = price_paise or trade.entry_fill_paise
                    self._place(trade, "EXIT", back_side, "LIMIT", -trade.open_qty,
                                self._marketable(back_side, ref), 0, now, close_ref=ref)
                    self.notify("alert", trade, "Exits exceeded the position; flattening")
                trade.note = "over-exit corrected"
                self.db.save(trade)
                return trade

            if trade.open_qty == 0:
                for r in rows:
                    self._cancel(trade, r, now)
                if entry.status not in LIVE_STATUSES:
                    return self._finalize(trade, now)
                self.db.save(trade)
                return trade

            if any(r.role == "EXIT" and r.status in LIVE_STATUSES for r in rows):
                self.db.save(trade)  # an exit is in flight; leave protection to it
                return trade

            self.db.save(trade)
            self._protect(trade, rows, out_side, now, price_paise)
            return self.db.trade(trade_id)

    def _protect(self, trade: Trade, rows: list[Order], out_side: str, now: int, price_paise: int | None) -> None:
        split = self._split(trade)
        filled = {role: sum(r.filled_qty for r in rows if r.role == role) for role in ("T1", "T2", "T3")}
        t1_done = split[0] > 0 and filled["T1"] >= split[0]
        trigger = self.breakeven_paise(trade) if t1_done else trade.stop_paise
        limit = _tick_paise(trigger * (1 - direction(trade) * STOP_LIMIT_BUFFER), "down" if out_side == "SELL" else "up")

        stops = [r for r in rows if r.role == "STOP"]
        live = next((r for r in stops if r.status in LIVE_STATUSES), None)
        if live is None:
            if any(r.status == "REJECTED" for r in stops):
                self.close(trade.id, price_paise or trade.entry_fill_paise, "protective stop rejected", now)
                return
            live = self._place(trade, "STOP", out_side, "SL_LIMIT", trade.open_qty, limit, trigger, now)
            if live.status == "REJECTED":
                self.notify("alert", trade, "Protective stop rejected; closing the position")
                self.close(trade.id, price_paise or trade.entry_fill_paise, "protective stop rejected", now)
                return
        elif live.qty != trade.open_qty or live.trigger_paise != trigger:
            try:
                book = self.broker_for(trade.destination).modify(live.tag, live.filled_qty + trade.open_qty, limit, trigger)
                live.qty, live.price_paise, live.trigger_paise = trade.open_qty, limit, trigger
                self._save_from_book(live, book, now)
            except Exception as exc:
                log.warning("stop modify failed: %s", exc)
                self._cancel(trade, live, now)  # replaced on the next sync
                return
        trade.live_stop_paise = trigger

        # a stop-limit that price has jumped past will never fill: exit instead
        if price_paise and trade.destination == "BROKER" and (price_paise - limit) * direction(trade) < 0:
            self.close(trade.id, price_paise, "stop jumped", now)
            return

        for i, role in enumerate(("T1", "T2", "T3")):
            remaining = split[i] - filled[role]
            if remaining <= 0:
                continue
            resting = next((r for r in rows if r.role == role and r.status in LIVE_STATUSES), None)
            if resting is None and not any(r.role == role and r.status == "REJECTED" for r in rows):
                target = (trade.t1_paise, trade.t2_paise, trade.t3_paise)[i]
                self._place(trade, role, out_side, "LIMIT", min(remaining, trade.open_qty), target, 0, now)
            break
        self.db.save(trade)

    @staticmethod
    def _split(trade: Trade) -> list[int]:
        import json

        planned = json.loads(trade.split or "[]") or split_quantity(trade.qty)
        # partial entry fill: size the targets on what was actually filled
        return planned if sum(planned) == trade.filled_qty else split_quantity(trade.filled_qty)

    # ------------------------------------------------------------------ market data
    def on_candle(self, trade_id: int, candle: tuple, now: int) -> Trade:
        """Paper only: after new protection is placed, the same candle may still hit the stop."""
        trade = self.sync(trade_id, now, int(round(candle[3] * 100)))
        broker = self.broker_for(trade.destination)
        if trade.state == "OPEN" and hasattr(broker, "check_stop") and trade.opened_ts == now:
            for r in self.db.orders(trade.id):
                if r.role == "STOP" and r.status in LIVE_STATUSES and broker.check_stop(r.tag, candle):
                    trade = self.sync(trade_id, now, int(round(candle[3] * 100)))
        return trade

    # ------------------------------------------------------------------ exit
    def _marketable(self, side: str, ref: int) -> int:
        return _tick_paise(ref * (1 + EXIT_BUFFER if side == "BUY" else 1 - EXIT_BUFFER), "up" if side == "BUY" else "down")

    def close(self, trade_id: int, ref_paise: int, reason: str, now: int) -> dict:
        """Get flat. Never blocked by any risk rule or lock."""
        with self.lock:
            trade = self.db.trade(trade_id)
            if trade.state == "PENDING":
                self.drop(trade_id, "CANCELLED", reason, now)
                return {"id": trade_id, "symbol": trade.symbol, "ok": True, "message": "Slip withdrawn"}
            if trade.state == "WORKING":
                trade = self.drop(trade_id, "CANCELLED", reason, now)
            if trade.state != "OPEN":
                ok = trade.state != "WORKING"
                return {"id": trade_id, "symbol": trade.symbol, "ok": ok,
                        "message": "Entry cancelled" if ok else "Cancel not confirmed yet"}
            trade.exit_reason = reason
            self.db.save(trade)
            rows = self.refresh(trade, now)
            out_side = "SELL" if trade.side == "LONG" else "BUY"
            for r in rows:
                if r.role != "EXIT":
                    self._cancel(trade, r, now)
            rows = self.refresh(trade, now)
            entry = next(r for r in rows if r.role == "ENTRY")
            open_qty = entry.filled_qty - sum(r.filled_qty for r in rows if r.role != "ENTRY")
            exit_row = next((r for r in rows if r.role == "EXIT" and r.status in LIVE_STATUSES), None)
            stop_still_live = any(r.role in ("STOP", "T1", "T2", "T3") and r.status in LIVE_STATUSES for r in rows)
            if open_qty > 0 and stop_still_live:
                return {"id": trade_id, "symbol": trade.symbol, "ok": False,
                        "message": "Could not cancel the resting order; retrying"}
            if open_qty > 0:
                price = self._marketable(out_side, ref_paise)
                if exit_row is None:
                    exit_row = self._place(trade, "EXIT", out_side, "LIMIT", open_qty, price, 0, now, close_ref=ref_paise)
                elif exit_row.price_paise != price:  # re-price an unfilled exit
                    try:
                        found = self.broker_for(trade.destination).modify(exit_row.tag, exit_row.qty, price, 0)
                        exit_row.price_paise = price
                        self._save_from_book(exit_row, found, now)
                    except Exception as exc:
                        log.warning("re-price failed: %s", exc)
            trade = self.sync(trade_id, now, ref_paise)
            if trade.state == "CLOSED":
                return {"id": trade_id, "symbol": trade.symbol, "ok": True,
                        "message": f"Closed at {trade.exit_avg_paise / 100:.2f}"}
            failed = exit_row is not None and self.db.orders(trade_id) and any(
                r.tag == exit_row.tag and r.status == "REJECTED" for r in self.db.orders(trade_id))
            if failed:
                return {"id": trade_id, "symbol": trade.symbol, "ok": False, "message": f"Close rejected: {exit_row.message}"}
            return {"id": trade_id, "symbol": trade.symbol, "ok": False, "message": "Exit order sent, waiting for fill"}

    def _finalize(self, trade: Trade, now: int) -> Trade:
        rows = self.db.orders(trade.id)
        sign = direction(trade)
        bought = sold = charges = exit_value = exit_qty = 0
        for r in rows:
            if r.filled_qty <= 0:
                continue
            value = r.filled_qty * r.avg_paise
            charges += costs.order_costs(r.side, value)["total"]
            if r.side == "BUY":
                bought += value
            else:
                sold += value
            if r.role != "ENTRY" and r.side != rows[0].side:
                exit_value += value
                exit_qty += r.filled_qty
        trade.gross_paise = sold - bought
        trade.cost_paise = charges
        trade.net_paise = trade.gross_paise - charges
        trade.exit_avg_paise = int(round(exit_value / exit_qty)) if exit_qty else 0
        trade.risk_paise = abs(trade.entry_fill_paise - trade.stop_paise) * trade.filled_qty
        trade.r_multiple = round(trade.net_paise / trade.risk_paise, 3) if trade.risk_paise else 0.0
        if not trade.exit_reason:
            roles = {r.role for r in rows if r.role != "ENTRY" and r.filled_qty > 0}
            if "STOP" in roles:
                trade.exit_reason = "stop after target" if roles & {"T1", "T2", "T3"} else "stop"
            else:
                trade.exit_reason = "target" if roles & {"T1", "T2", "T3"} else "closed"
        trade.state, trade.closed_ts, trade.open_qty = "CLOSED", now, 0
        self.db.save(trade)
        self.notify("closed", trade, f"{trade.symbol} closed ({trade.exit_reason}), net {trade.net_paise / 100:+.2f}")
        return trade
