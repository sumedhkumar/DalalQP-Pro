"""Angel One adapter and data against mocked responses. No real login is possible here."""
import datetime as dt

import pytest

from backend.data.angel import AngelError, AngelProvider, Instruments
from backend.db import Database
from backend.trade import gates
from backend.trade.broker import OrderReq
from backend.trade.oms import EntryBlocked

from . import fakes
from .helpers import CONFIRM_BAR, SYM, TODAY, at, make_desk, step

OPEN_ALL = dict(env_enabled=True, broker_tested=True, source_live=True, paper_closed=20, results_viewed=True,
                ip_confirmed=True, phrase_typed=True)


def live_desk(tmp_path, fake, locks=lambda: [], db=None):
    broker = fakes.broker(tmp_path, fake, locks)
    desk = make_desk(live_broker=broker, db=db)
    broker.tag_prefix = desk.oms.tag_prefix
    desk.locks_fn = locks
    desk.provider.badge = "LIVE"
    desk.provider.data_age = lambda t: 1.0
    desk.db.put("destination", "BROKER")
    return desk


def working(desk):
    step(desk, CONFIRM_BAR, CONFIRM_BAR)
    trade = desk.db.trades()[0]
    return desk.approve(trade.id)


def filled(desk, fake, price=101.33):
    trade = working(desk)
    fake.fill(fake.find("ENTRY"), price=price)
    return desk.oms.sync(trade.id, desk.t)


def test_only_limit_and_stoploss_limit_intraday_orders(tmp_path):
    fake = fakes.FakeSmart()
    desk = live_desk(tmp_path, fake)
    trade = filled(desk, fake)
    assert trade.state == "OPEN"
    assert [p["ordertype"] for p in fake.placed] == ["LIMIT", "STOPLOSS_LIMIT", "LIMIT"]
    assert {p["producttype"] for p in fake.placed} == {"INTRADAY"}
    stop = fake.placed[1]
    assert stop["variety"] == "STOPLOSS" and float(stop["triggerprice"]) == 100.79 and float(stop["price"]) < 100.79
    assert len({p["ordertag"] for p in fake.placed}) == 3


@pytest.mark.parametrize("change", [
    {"env_enabled": False}, {"broker_tested": False}, {"source_live": False}, {"paper_closed": 0},
    {"results_viewed": False}, {"ip_confirmed": False}, {"phrase_typed": False},
])
def test_no_real_order_with_any_single_lock_closed(tmp_path, change):
    fake = fakes.FakeSmart()
    locks = lambda: gates.closed_locks(gates.live_locks(**(OPEN_ALL | change)))
    desk = live_desk(tmp_path, fake, locks)
    step(desk, CONFIRM_BAR, CONFIRM_BAR)
    with pytest.raises(EntryBlocked):
        desk.approve(desk.db.trades()[0].id)
    with pytest.raises(EntryBlocked):  # the adapter refuses even if called directly
        desk.live_broker.place(OrderReq(desk.oms.tag_prefix + "x", SYM, "BUY", "LIMIT", 1, 10000))
    with pytest.raises(EntryBlocked):  # and a "close" with no position is not a way in
        desk.live_broker.close(OrderReq(desk.oms.tag_prefix + "y", SYM, "SELL", "LIMIT", 1, 10000), 10000)
    assert fake.placed == []


def test_no_real_order_without_live_data_source(tmp_path):
    fake = fakes.FakeSmart()
    desk = live_desk(tmp_path, fake)
    desk.provider.badge = "DELAYED"
    step(desk, CONFIRM_BAR, CONFIRM_BAR)
    with pytest.raises(EntryBlocked):
        desk.approve(desk.db.trades()[0].id)
    assert fake.placed == []


def test_stale_live_data_blocks_entries(tmp_path):
    fake = fakes.FakeSmart()
    desk = live_desk(tmp_path, fake)
    desk.provider.data_age = lambda t: 16.0
    step(desk, CONFIRM_BAR, CONFIRM_BAR)
    assert desk.db.trades() == [] and "stale" in desk.vetoes[SYM]


def test_closing_is_allowed_after_locks_close(tmp_path):
    fake = fakes.FakeSmart()
    state = {"closed": []}
    desk = live_desk(tmp_path, fake, lambda: state["closed"])
    trade = filled(desk, fake)
    state["closed"] = ["phrase not typed"]
    result = desk.kill()
    assert fake.placed[-1]["transactiontype"] == "SELL" and fake.placed[-1]["ordertype"] == "LIMIT"
    assert float(fake.placed[-1]["price"]) < desk.provider.last_price(SYM, desk.t)  # slightly through the market
    assert not result[0]["ok"]  # resting until the broker fills it
    fake.fill(fake.find("EXIT"))
    desk.retry_kill()
    assert desk.db.trade(trade.id).state == "CLOSED" and fake.net[SYM] == 0


def test_unfilled_exit_is_repriced(tmp_path):
    fake = fakes.FakeSmart()
    desk = live_desk(tmp_path, fake)
    trade = filled(desk, fake)
    desk.oms.close(trade.id, 10100, "closed by you", desk.t)
    first = fake.find("EXIT")["price"]
    desk.oms.close(trade.id, 10000, "closed by you", desk.t)
    assert float(fake.find("EXIT")["price"]) < float(first)
    assert sum(1 for p in fake.placed if "EXIT" in p["ordertag"]) == 1


def test_timeout_after_accept_is_not_sent_twice(tmp_path):
    fake = fakes.FakeSmart()
    fake.fail_place = ["timeout_after_accept"]
    desk = live_desk(tmp_path, fake)
    trade = working(desk)
    assert trade.state == "WORKING" and len(fake.placed) == 1 and len(fake.book) == 1


def test_lost_order_is_never_sent_again(tmp_path):
    fake = fakes.FakeSmart()
    fake.fail_place = ["timeout"]
    desk = live_desk(tmp_path, fake)
    now = [1000.0]
    desk.oms.clock = lambda: now[0]
    trade = working(desk)
    assert trade.state == "WORKING" and len(fake.placed) == 1
    # the candle clock can be minutes ahead of the order; only real time may give up on it
    now[0] += 5
    assert desk.oms.sync(trade.id, desk.t + 600).state == "WORKING"
    now[0] += 30
    done = desk.oms.sync(trade.id, desk.t)
    assert done.state == "REJECTED" and "check your broker app" in done.note and len(fake.placed) == 1


def test_order_that_reaches_the_book_late_is_adopted(tmp_path):
    fake = fakes.FakeSmart()
    fake.fail_place = ["timeout_after_accept"]
    desk = live_desk(tmp_path, fake)
    real, lag = fake.orderBook, [2]

    def lagging():
        lag[0] -= 1
        return {"status": True, "data": []} if lag[0] >= 0 else real()

    fake.orderBook = lagging
    trade = working(desk)
    fake.fill(fake.find("ENTRY"), price=101.33)
    done = desk.oms.sync(trade.id, desk.t + 600)
    assert done.state == "OPEN" and sum("ENTRY" in p["ordertag"] for p in fake.placed) == 1


def test_lost_stop_closes_the_position_instead_of_sending_another(tmp_path):
    fake = fakes.FakeSmart()
    desk = live_desk(tmp_path, fake)
    now = [1000.0]
    desk.oms.clock = lambda: now[0]
    trade = working(desk)
    fake.fill(fake.find("ENTRY"), price=101.33)
    fake.fail_place = ["timeout"]
    desk.oms.sync(trade.id, desk.t)
    now[0] += 11
    desk.oms.sync(trade.id, desk.t)
    assert sum("STOP" in p["ordertag"] for p in fake.placed) == 1
    assert fake.find("EXIT")["transactiontype"] == "SELL"


def test_frozen_feed_is_stale_even_when_the_broker_keeps_answering(tmp_path):
    fake = fakes.FakeSmart()
    ins = fakes.instruments(tmp_path, ["S0"])
    ins.load()
    clock = [float(at(20))]
    provider = AngelProvider(fakes.session(fake), ins, sleep=lambda s: None, clock=lambda: clock[0])
    stamp = dt.datetime.fromtimestamp(at(20), dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime("%d-%b-%Y %H:%M:%S")
    fake.market["1000"] = {"symbolToken": "1000", "ltp": 110, "close": 100, "exchFeedTime": stamp}
    provider.refresh_quotes(["S0"])
    assert provider.data_age(0) == 0
    clock[0] += 60
    provider.refresh_quotes(["S0"])
    assert provider.data_age(0) == 60


def test_rejected_entry(tmp_path):
    fake = fakes.FakeSmart()
    fake.fail_place = ["reject"]
    desk = live_desk(tmp_path, fake)
    trade = working(desk)
    assert trade.state == "REJECTED" and "RMS" in trade.note


def test_rejected_stop_closes_the_position(tmp_path):
    fake = fakes.FakeSmart()
    fake.reject_stops = True
    desk = live_desk(tmp_path, fake)
    trade = filled(desk, fake)
    exit_order = fake.find("EXIT")
    assert exit_order["transactiontype"] == "SELL" and int(exit_order["quantity"]) == trade.filled_qty
    fake.fill(exit_order)
    done = desk.oms.sync(trade.id, desk.t)
    assert done.state == "CLOSED" and done.exit_reason == "protective stop rejected" and fake.net[SYM] == 0


def test_target_fill_reduces_the_stop(tmp_path):
    fake = fakes.FakeSmart()
    desk = live_desk(tmp_path, fake)
    trade = filled(desk, fake)
    fake.fill(fake.find("T1"))
    after = desk.oms.sync(trade.id, desk.t)
    assert int(fake.find("STOP")["quantity"]) == after.open_qty == trade.filled_qty - trade.filled_qty // 2
    fake.fill(fake.find("STOP"))
    done = desk.oms.sync(trade.id, desk.t)
    assert done.state == "CLOSED" and fake.net[SYM] == 0
    assert all(o["status"] != "open" for o in fake.book)


def test_partial_fill_is_protected_for_the_filled_quantity(tmp_path):
    fake = fakes.FakeSmart()
    desk = live_desk(tmp_path, fake)
    trade = working(desk)
    fake.fill(fake.find("ENTRY"), qty=10, price=101.33)
    part = desk.oms.sync(trade.id, desk.t)
    assert part.state == "OPEN" and part.open_qty == 10 and int(fake.find("STOP")["quantity"]) == 10
    fake.fill(fake.find("ENTRY"), qty=20, price=101.33)
    desk.oms.sync(trade.id, desk.t)
    assert int(fake.find("STOP")["quantity"]) == 30
    desk.oms.drop(trade.id, "EXPIRED", "expired", desk.t)
    assert desk.db.trade(trade.id).state == "OPEN"
    desk.kill()
    fake.fill(fake.find("EXIT"))
    desk.retry_kill()
    assert desk.db.trade(trade.id).state == "CLOSED" and fake.net[SYM] == 0
    assert fake.find("ENTRY")["status"] == "cancelled"


def test_rejected_exit_restores_protection(tmp_path):
    fake = fakes.FakeSmart()
    desk = live_desk(tmp_path, fake)
    trade = filled(desk, fake)
    fake.fail_place = ["reject"]
    result = desk.oms.close(trade.id, 10100, "closed by you", desk.t)
    assert not result["ok"]
    assert any(o["variety"] == "STOPLOSS" and o["status"] == "open" for o in fake.book)


def test_restart_reconciles_and_the_broker_record_wins(tmp_path):
    fake = fakes.FakeSmart()
    db = Database(tmp_path / "live.db")
    desk = live_desk(tmp_path, fake, db=db)
    trade = filled(desk, fake)
    fake.fill(fake.find("STOP"))  # filled while the app was closed
    again = live_desk(tmp_path, fake, db=Database(tmp_path / "live.db"))
    done = again.oms.sync(trade.id, at(20))
    assert done.state == "CLOSED" and done.exit_reason == "stop"


def test_orders_placed_elsewhere_are_ignored(tmp_path):
    fake = fakes.FakeSmart()
    fake.book.append({"orderid": "99", "ordertag": "manual", "status": "open", "filledshares": "0", "averageprice": 0,
                      "tradingsymbol": "SBIN-EQ", "transactiontype": "BUY", "quantity": "1", "price": "1", "variety": "NORMAL"})
    assert fakes.broker(tmp_path, fake).orders() == {}


def test_login_errors_never_contain_secrets(tmp_path):
    fake = fakes.FakeSmart()
    fake.login_ok = False
    ok, message = fakes.broker(tmp_path, fake).test()
    assert not ok and "Invalid totp" in message
    for secret in fakes.ENV.values():
        assert secret not in message
    fake.login_ok = True
    ok, message = fakes.broker(tmp_path, fake).test()
    assert ok and "2,50,000" in message or "250,000" in message


def test_instrument_parsing():
    out = Instruments.parse([
        {"exch_seg": "NSE", "symbol": "SBIN-EQ", "token": "3045", "tick_size": "5.000000"},
        {"exch_seg": "NSE", "symbol": "SBIN-BL", "token": "1", "tick_size": "5"},
        {"exch_seg": "BSE", "symbol": "SBIN-EQ", "token": "2", "tick_size": "5"},
    ])
    assert out == {"SBIN": {"token": "3045", "trading": "SBIN-EQ", "tick": 0.05}}


def test_market_quotes_in_batches_of_fifty_and_candles_only_on_request(tmp_path):
    symbols = [f"S{i}" for i in range(120)]
    fake = fakes.FakeSmart()
    ins = fakes.instruments(tmp_path, symbols)
    ins.load()
    for s in symbols:
        token = ins.map[s]["token"]
        fake.market[token] = {"symbolToken": token, "ltp": 110, "close": 100, "open": 101, "high": 111, "low": 99,
                              "tradeVolume": 1000, "avgPrice": 105}
    provider = AngelProvider(fakes.session(fake), ins, sleep=lambda s: None)
    provider.quote_limit.sleep = provider.candle_limit.sleep = lambda s: None
    provider.refresh_quotes(symbols)
    assert fake.calls == ["quotes:50", "quotes:50", "quotes:21"]
    quote = provider.snapshot(["S1"], TODAY, at(20))[0]
    assert quote.change == pytest.approx(10.0) and quote.turnover == 105000


def test_ticks_build_five_minute_candles_and_backfill(tmp_path):
    fake = fakes.FakeSmart()
    provider = AngelProvider(fakes.session(fake), fakes.instruments(tmp_path, ["S0"]), sleep=lambda s: None)
    start = at(3)
    for offset, price, volume in [(1, 100, 10), (60, 102, 30), (200, 99, 45), (299, 101, 60), (301, 103, 80)]:
        provider.on_tick("S0", price, volume, start + offset)
    bar = provider.candle_at("S0", start + 300)
    assert bar == (100.0, 102.0, 99.0, 101.0)
    iso = dt.datetime.fromtimestamp(at(0), dt.timezone(dt.timedelta(hours=5, minutes=30))).isoformat()
    fake.candles = [[iso, 1, 2, 0.5, 1.5, 9]]
    provider.instruments.load()
    provider.backfill("S0", at(10))
    provider.backfill("S0", at(10))
    assert fake.calls.count("candles") == 1 and provider.series["S0"].ts[0] == at(0)


def test_login_requires_all_four_values():
    from backend.data.angel import AngelSession

    with pytest.raises(AngelError):
        AngelSession(lambda: {}).login()
