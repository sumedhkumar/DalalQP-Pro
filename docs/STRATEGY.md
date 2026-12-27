# The 1992 Sweep

One implementation ([backend/engine/strategy.py](../backend/engine/strategy.py)) is used by replay, delayed, live, paper and backtest. It reads only candles that have closed. All numbers below are the defaults; most can be changed in Settings.

## The idea
Stops cluster just beyond obvious prices. The strategy waits for price to poke through one of those prices, snap back, move away with force, and then enters on the pullback.

Rules are written for longs. Shorts are the exact mirror: prices are negated, the same code runs, and the result is negated back.

## Candles and levels
5-minute candles, IST. The opening range is the first 15 minutes (09:15 to 09:30).

A sell-side level (for longs) is one of:
- opening range low
- previous day's low
- a swing low (2 candles on each side), from the previous session or today
- equal lows (two swing lows within 0.05% of each other)

A level counts only while untouched: if price has already traded through it, it is skipped.

## The rules, in order
"Why no trade?" shows the first one that fails.

| Rule | Passes when |
|---|---|
| TIME | The time is between 09:45 and 14:30 |
| TREND | The 15-minute close is above a rising EMA 20 |
| STRENGTH | The stock's change today is at least Nifty 50's change |
| SWEEP | The first touch of a level goes 0.03% to 0.40% through it |
| RECLAIM | A candle closes back above the level on the sweep candle or within 2 more |
| DISPLACEMENT | Within 6 candles of the sweep, a bullish candle with a body at least 1.3 times the 20-candle average body |
| STRUCTURE | A close above the latest swing high, inside the same window |
| FVG | A three-candle gap (first high below third low) at least 0.10 ATR wide, not yet filled |
| FIB | The gap overlaps the 0.50 to 0.786 retracement of the move up from the sweep low |
| FRESH | The entry has not traded, the sweep low holds, and fewer than 12 candles have passed |
| STOP | The stop is 0.20% to 1.50% from entry |
| SCORE | The score is at least 60 |

## Prices
- **Entry:** the middle of the gap/retracement overlap, rounded to the NSE tick. A limit order.
- **Stop:** below the sweep low by the larger of 0.05% or 0.10 ATR, rounded down.
- **Targets:** 1R, 2R, and T3. T3 is the nearest opposing level beyond 2R, or 3R if there is none. R is entry minus stop.

## Score out of 100
| Part | Points | From |
|---|---|---|
| Trend | 12 to 20 | How far the stock is ahead of Nifty |
| Sweep | 12 to 20 | Kind of level (previous day 16, opening range or equal 15, swing 12), plus 4 if reclaimed on the same candle |
| Displacement | 10 to 20 | Size of the candle body against its average |
| Overlap | 10 to 20 | How much of the gap sits inside the retracement zone |
| Relative volume | 0 to 10 | Full marks at twice the usual volume |
| Opening range break | 0 or 10 | An earlier close beyond the range on 1.5 times volume |

60 or more is shown as a slip. Automation needs 75 or more.

## News
After a setup is found, recent headlines can add or take up to 10 points (news that agrees with the trade adds). The adjusted score decides whether the slip is shown and whether automation may take it. News never changes entry, stop, targets or quantity.

## Demo Momentum
A separate dummy strategy ([backend/engine/momentum.py](../backend/engine/momentum.py)) for demonstrations: a picked stock whose last candle moved its way, with a 0.4% stop and looser risk limits. It is not a tested edge and its trades never count in results.

## Managing the trade
- Quantity comes from risk: 0.5% of capital per trade, capped at 25% of capital in one position.
- Exits are split 50% at T1, 30% at T2, 20% at T3. Under 5 shares, one exit at 2R.
- After T1 the stop moves to entry plus costs, and stays there.
- One stop and one target rest at a time.
- Everything is closed at 15:15.

## Risk gates (checked before every entry)
At most 3 open positions, 2 per sector, 5 trades a day. No new entries after a 1.5% daily loss, or for 30 minutes after 2 losses in a row. See [backend/trade/risk.py](../backend/trade/risk.py).

## How paper fills work
Pessimistic on purpose:
- A limit order fills only when price trades through it, not when it merely touches.
- A stop fills at the worse of its trigger and the candle open, minus 0.05% slippage.
- If one candle reaches both the stop and the target, only the stop counts.
- Brokerage, taxes and fees come from [config/charges.json](../config/charges.json).

## What this does not show
Past replays do not predict future results. In the replay sample available while building this, the strategy lost money after costs. Treat it as something to study, not a way to earn.
