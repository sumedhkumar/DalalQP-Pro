"""Risk, paper fills, order state machine, restart recovery and the kill switch."""
import pytest

from backend.db import Database, Trade
from backend.params import AppParams, RiskParams, StrategyParams
from backend.trade import costs, gates, metrics, risk
from backend.trade.broker import OrderReq, PaperBroker
from backend.trade.oms import EntryBlocked, split_quantity

from .helpers import AFTER, CONFIRM_BAR, SYM, TODAY, at, make_desk, reflect, rows, step

NOON = at(33)


def slip(desk):
    step(desk, CONFIRM_BAR, CONFIRM_BAR)
    trades = desk.db.trades()
    assert len(trades) == 1 and trades[0].state == "PENDING", desk.analyses[SYM].reason
    return trades[0]


def open_position(desk):
    trade = slip(desk)
    desk.approve(trade.id)
    step(desk, 16, 16)  # candle 15 trades through the entry
    trade = desk.db.trade(trade.id)
    assert trade.state == "OPEN"
    return trade


def roles(desk, trade_id):
    return {(o.role, o.status): o for o in desk.db.orders(trade_id)}


# ------------------------------------------------------------------ costs and sizing
def test_costs_by_hand():
    buy = costs.order_costs("BUY", 2_500_000)  # Rs 25,000
    assert buy["brokerage"] == 2000 and buy["stt"] == 0 and buy["stamp"] == 75
    assert buy["exchange"] == 77 and buy["sebi"] == 2 or buy["sebi"] == 3
    assert buy["gst"] == round((2000 + 76.75 + 2.5) * 0.18)
    sell = costs.order_costs("SELL", 2_500_000)
    assert sell["stt"] == 625 and sell["stamp"] == 0
    assert costs.order_costs("BUY", 100_000)["brokerage"] == 500  # Rs 5 minimum
    assert costs.order_costs("BUY", 10_000_000)["brokerage"] == 2000  # Rs 20 cap


def test_position_size_and_caps():
    p = RiskParams()
    assert risk.position_size(100, 99, p, 100000, 0) == (250, "size set by position cap")   # 500 by risk, 250 by 25%
    assert risk.position_size(100, 98, p, 100000, 0)[0] == 250
    assert risk.position_size(100, 95, p, 100000, 0) == (100, "size set by risk per trade")
    assert risk.position_size(100, 95, p, 100000, 95000)[0] == 50                           # margin
    assert risk.position_size(100000, 99000, p, 100000, 0)[0] == 0
    assert split_quantity(100) == [50, 30, 20] and split_quantity(7) == [3, 2, 2] and split_quantity(4) == [0, 4, 0]


def t(state="CLOSED", net=0, symbol="X", sector="S", closed=NOON - 3600, filled=10, **kw):
    return Trade(key=symbol + state, session_date=TODAY, symbol=symbol, side="LONG", sector=sector, state=state,
                 net_paise=net, closed_ts=closed, filled_qty=filled if state in ("OPEN", "CLOSED") else 0, qty=10,
                 entry_paise=10000, entry_fill_paise=10000, **kw)


def verdict(day_trades=(), **kw):
    args = dict(symbol="NEW", sector="IT", entry=100.0, stop=99.0, now=NOON, day_trades=list(day_trades),
                p=RiskParams(), s=StrategyParams())
    args.update(kw)
    return risk.evaluate(**args)


@pytest.mark.parametrize("kwargs,trades,expected", [
    ({}, [t("OPEN", symbol="A"), t("OPEN", symbol="B"), t("WORKING", symbol="C")], "Maximum 3 open"),
    ({}, [t("OPEN", symbol="A", sector="IT"), t("WORKING", symbol="B", sector="IT")], "positions in IT"),
    ({}, [t(net=100, symbol=f"S{i}") for i in range(5)], "Maximum 5 trades"),
    ({}, [t("OPEN", symbol="NEW")], "Already holding"),
    ({}, [t(net=-160000, symbol="A")], "Daily loss limit"),
    ({}, [t(net=-100, symbol="A", closed=NOON - 600), t(net=-100, symbol="B", closed=NOON - 300)], "losses in a row"),
    ({"killed": True}, [], "kill switch"),
    ({"halted": True}, [], "Daily loss limit"),
    ({"stale": True}, [], "stale"),
    ({"now": at(5)}, [], "only 09:45 to 14:30"),
    ({"now": at(70)}, [], "only 09:45 to 14:30"),
])
def test_every_risk_limit(kwargs, trades, expected):
    out = verdict(trades, **kwargs)
    assert not out.ok and expected in out.reason


def test_cooldown_ends_after_thirty_minutes_and_a_win_resets_it():
    losses = [t(net=-100, symbol="A", closed=NOON - 4000), t(net=-100, symbol="B", closed=NOON - 1801)]
    assert verdict(losses).ok
    mixed = [t(net=-100, symbol="A", closed=NOON - 900), t(net=200, symbol="B", closed=NOON - 600)]
    assert verdict(mixed).ok


# ------------------------------------------------------------------ paper fills
def req(tag, side, kind, price, trigger=0, qty=10, group="1"):
    return OrderReq(tag, "X", side, kind, qty, price, trigger, group)


def test_limit_fills_only_when_traded_through():
    broker = PaperBroker(lambda: 0.0)
    broker.place(req("e", "BUY", "LIMIT", 10000))
    broker.on_candle("X", (101, 101, 100.00, 100.5))
    assert broker.orders()["e"].status == "OPEN"
    broker.on_candle("X", (101, 101, 99.99, 100.5))
    assert broker.orders()["e"].status == "FILLED" and broker.orders()["e"].avg_paise == 10000


@pytest.mark.parametrize("side,stop,target,candle", [
    ("SELL", (9900, 9900), 10100, (100, 101.5, 98.5, 100)),
    ("BUY", (10100, 10100), 9900, (100, 101.5, 98.5, 100)),
])
def test_same_candle_stop_and_target_counts_the_stop(side, stop, target, candle):
    broker = PaperBroker(lambda: 0.0)
    broker.place(req("s", side, "SL_LIMIT", stop[0], stop[1]))
    broker.place(req("t", side, "LIMIT", target))
    broker.on_candle("X", candle)
    assert broker.orders()["s"].status == "FILLED" and broker.orders()["t"].status == "OPEN"


def test_stop_slippage_and_gap():
    broker = PaperBroker(lambda: 0.1)
    broker.place(req("s", "SELL", "SL_LIMIT", 9870, 9900))
    broker.on_candle("X", (97.0, 97.5, 96.0, 97.0))  # gaps past the stop
    assert broker.orders()["s"].avg_paise <= 9700 - 9


def test_paper_broker_never_duplicates_a_tag():
    broker = PaperBroker()
    broker.place(req("e", "BUY", "LIMIT", 10000))
    broker.place(req("e", "BUY", "LIMIT", 10000))
    assert len(broker.book) == 1


# ------------------------------------------------------------------ full lifecycle
def test_setup_to_three_targets():
    desk = make_desk()
    trade = slip(desk)
    assert trade.entry_paise == 10133 and trade.stop_paise == 10079 and trade.qty == 246  # 25% cap of Rs 1,00,000
    desk.approve(trade.id)
    assert desk.db.trade(trade.id).state == "WORKING"
    step(desk, 16, 16)
    now = desk.db.trade(trade.id)
    assert now.state == "OPEN" and now.entry_fill_paise == 10133
    live = roles(desk, trade.id)
    assert live[("STOP", "OPEN")].trigger_paise == 10079 and ("T1", "OPEN") in live and ("T2", "OPEN") not in live
    step(desk, 17, 17)  # T1
    now = desk.db.trade(trade.id)
    assert now.open_qty == 246 - 123
    stop = roles(desk, trade.id)[("STOP", "OPEN")]
    assert stop.qty == now.open_qty and stop.trigger_paise > now.entry_fill_paise  # entry plus costs
    step(desk, 18, 19)  # T2 then T3
    done = desk.db.trade(trade.id)
    assert done.state == "CLOSED" and done.exit_reason == "target" and done.open_qty == 0
    assert done.net_paise == done.gross_paise - done.cost_paise and done.cost_paise > 0
    assert done.gross_paise == 123 * (done.t1_paise - 10133) + 73 * (done.t2_paise - 10133) + 50 * (done.t3_paise - 10133)
    assert sum(desk.paper.positions().values()) == 0


def test_short_lifecycle():
    data = {SYM: reflect(rows(AFTER))}
    desk = make_desk(data)
    step(desk, CONFIRM_BAR, CONFIRM_BAR)
    trade = desk.db.trades()[0]
    assert trade.side == "SHORT"
    desk.approve(trade.id)
    step(desk, 16, 19)
    done = desk.db.trade(trade.id)
    assert done.state == "CLOSED" and done.gross_paise > 0 and sum(desk.paper.positions().values()) == 0


def test_stop_out_after_entry_on_the_same_candle():
    desk = make_desk({SYM: rows([(102.0, 102.1, 100.00, 100.2)])})
    trade = slip(desk)
    desk.approve(trade.id)
    step(desk, 16, 16)
    done = desk.db.trade(trade.id)
    assert done.state == "CLOSED" and done.exit_reason == "stop" and done.net_paise < 0


def test_slip_expires_unapproved_and_entry_expires_unfilled():
    quiet = [(102.05, 102.08, 101.90, 102.00)] * 13
    desk = make_desk({SYM: rows(quiet)})
    trade = slip(desk)
    step(desk, 16, 27)
    assert desk.db.trade(trade.id).state == "EXPIRED"
    with pytest.raises(EntryBlocked):
        desk.approve(trade.id)
    desk = make_desk({SYM: rows(quiet)})
    trade = slip(desk)
    desk.approve(trade.id)
    step(desk, 16, 27)
    assert desk.db.trade(trade.id).state == "EXPIRED" and desk.paper.positions().get(SYM, 0) == 0


def test_tear_up():
    desk = make_desk()
    trade = slip(desk)
    assert desk.tear(trade.id).state == "TORN"
    step(desk, 16, 19)
    assert len(desk.db.trades()) == 1 and desk.db.orders() == []


def test_a_slip_cannot_be_sent_twice():
    desk = make_desk()
    trade = slip(desk)
    desk.approve(trade.id)
    with pytest.raises(EntryBlocked):
        desk.approve(trade.id)
    with pytest.raises(EntryBlocked):
        desk.oms.submit_entry(trade.id, desk.t)
    assert sum(1 for o in desk.db.orders() if o.role == "ENTRY") == 1
    desk.process(TODAY, desk.t)  # the same setup never produces a second slip
    assert len(desk.db.trades()) == 1


def test_automation_places_without_a_click_and_respects_the_bar():
    desk = make_desk()
    desk.set_auto(True)
    step(desk, CONFIRM_BAR, CONFIRM_BAR)
    assert desk.db.trades()[0].state == "WORKING" and desk.db.trades()[0].mode == "AUTO"
    p = AppParams()
    p.scanner.min_turnover_cr = 0
    p.strategy.auto_score = 100
    desk = make_desk(p=p)
    desk.set_auto(True)
    step(desk, CONFIRM_BAR, CONFIRM_BAR)
    assert desk.db.trades()[0].state == "PENDING"


def test_time_exit_at_quarter_past_three():
    flat = [(102.05, 102.08, 101.25, 101.6)] + [(101.6, 101.8, 101.4, 101.6)] * 56
    desk = make_desk({SYM: rows(flat)})
    trade = open_position(desk)
    step(desk, 17, 72)
    done = desk.db.trade(trade.id)
    assert done.state == "CLOSED" and done.exit_reason == "time exit" and done.closed_ts == at(72)


def test_daily_loss_limit_halts_and_switches_automation_off():
    desk = make_desk()
    desk.day, desk.t = TODAY, NOON
    desk.set_auto(True)
    desk.db.save(Trade(key="l", run_id=desk.run_id, session_date=TODAY, symbol="Z", side="LONG", state="CLOSED",
                       net_paise=-160000, filled_qty=1))
    desk.manage(NOON)
    assert desk.halted() and not desk.auto


# ------------------------------------------------------------------ restart
def test_restart_restores_positions_orders_and_kill_switch(tmp_path):
    path = tmp_path / "t.db"
    desk = make_desk(db=Database(path))
    trade = open_position(desk)
    again = make_desk(db=Database(path))
    assert again.run_id == desk.run_id and again.db.trade(trade.id).state == "OPEN"
    assert set(again.paper.orders()) == set(desk.paper.orders())
    step(again, 17, 19)
    assert again.db.trade(trade.id).state == "CLOSED"
    again.kill()
    assert make_desk(db=Database(path)).killed


# ------------------------------------------------------------------ kill switch, every state
def test_kill_with_nothing_open():
    desk = make_desk()
    desk.day, desk.t = TODAY, NOON
    desk.set_auto(True)
    assert desk.kill() == [] and desk.killed and not desk.auto
    with pytest.raises(EntryBlocked):
        desk.set_auto(True)


@pytest.mark.parametrize("stage", ["pending", "working", "open", "after_t1"])
def test_kill_in_every_trade_state(stage):
    desk = make_desk()
    trade = slip(desk)
    if stage != "pending":
        desk.approve(trade.id)
    if stage in ("open", "after_t1"):
        step(desk, 16, 16 if stage == "open" else 17)
    results = desk.kill()
    assert len(results) == 1 and results[0]["ok"], results
    final = desk.db.trade(trade.id)
    assert final.state in ("CANCELLED", "CLOSED") and final.open_qty == 0
    assert not [o for o in desk.db.orders(trade.id) if o.status in ("OPEN", "NEW", "PARTIAL")]
    assert sum(desk.paper.positions().values()) == 0
    desk.release_kill()
    assert not desk.killed and not desk.auto


def test_kill_blocks_new_entries():
    desk = make_desk()
    desk.db.put("kill", True)
    step(desk, CONFIRM_BAR, CONFIRM_BAR)
    assert desk.db.trades() == [] and "kill" in desk.vetoes[SYM]


def test_kill_is_never_blocked_by_risk_rules():
    desk = make_desk()
    open_position(desk)
    desk.db.put("halted", f"{desk.run_id}|{TODAY}")
    assert all(r["ok"] for r in desk.kill())


def test_kill_retries_a_failed_close():
    desk = make_desk()
    trade = open_position(desk)
    real = desk.paper.close
    desk.paper.close = lambda *a: (_ for _ in ()).throw(ConnectionError("down"))
    desk.paper.orders, book = (lambda: (_ for _ in ()).throw(ConnectionError("down"))), desk.paper.orders
    results = desk.kill()
    assert not results[0]["ok"] and desk.db.trade(trade.id).state == "OPEN"
    with pytest.raises(EntryBlocked):
        desk.release_kill()
    desk.paper.close, desk.paper.orders = real, book
    for _ in range(3):
        desk.retry_kill()
        desk.db.trades()
    # an order left UNKNOWN is resolved once the book is readable again
    now = desk.oms.clock()
    desk.oms.clock = lambda: now + 60
    desk.retry_kill()
    assert desk.db.trade(trade.id).state == "CLOSED"


# ------------------------------------------------------------------ statistics and locks
def test_statistics_exclude_fixture_and_synthetic():
    real = t(net=500, gross_paise=700, cost_paise=200, r_multiple=1.0)
    fake = t(net=99999, fixture=True)
    synth = t(net=99999, badge="SYNTHETIC")
    out = metrics.summarise([real, fake, synth], 100000)
    assert out["trades"] == 1 and out["net"] == 5.0 and out["win_rate"] == 100.0
    desk = make_desk()
    open_position(desk)
    step(desk, 17, 19)
    assert metrics.summarise(desk.db.trades(), 100000)["trades"] == 0  # TEST FIXTURE


OPEN_ALL = dict(env_enabled=True, broker_tested=True, source_live=True, paper_closed=20, results_viewed=True,
                ip_confirmed=True, phrase_typed=True)


@pytest.mark.parametrize("change", [
    {"env_enabled": False}, {"broker_tested": False}, {"source_live": False}, {"paper_closed": 19},
    {"results_viewed": False}, {"ip_confirmed": False}, {"phrase_typed": False},
])
def test_any_closed_lock_blocks_live(change):
    assert gates.closed_locks(gates.live_locks(**OPEN_ALL)) == []
    assert gates.closed_locks(gates.live_locks(**(OPEN_ALL | change)))
