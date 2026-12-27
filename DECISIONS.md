# Decisions

Choices made where the build prompt was silent, unclear or impractical. The safer option was taken.

## Strategy
- A level is used only if untouched before the sweep.
- Level kinds are opening range, previous day, swing and equal highs/lows. Score weights are listed in [docs/STRATEGY.md](docs/STRATEGY.md).
- T3 is the nearest opposing level beyond 2R, otherwise 3R.
- Default minimum turnover is ₹5 crore.
- A stock that looks circuit-locked is excluded by a heuristic, because free data carries no circuit flag.

## Orders and paper fills
- Only the stop and the next target rest at the broker at any time.
- In paper, the next target becomes active from the following candle.
- Exit orders in paper fill at once, with slippage.
- Under 5 shares there is a single 2R exit instead of three parts.
- The replay date cannot be changed while positions are open.

## AI review
- An AI rejection blocks only automation. In approval mode it is shown on the slip and you decide.
- With no DeepSeek key, a fixed rules review is used and labelled RULES.

## Backtest
- It runs the same desk code as replay, with its own minimum score.
- A run is labelled IN-SAMPLE when you already tested overlapping dates with different settings, else OUT-OF-SAMPLE.
- Test fixtures and synthetic data never count in statistics.

## Engineering
- Plain threads run the replay and market loops, so APScheduler was not added.
- TypeScript 5.9 is used instead of 7, for tool compatibility.
- `run.py` serves a production build with `vite preview`, not the dev server.
- Angel's SDK logs request headers and login details on errors, and its socket skips TLS verification. Its logging is silenced and verification is kept on.
- Prices are rounded with NSE tick bands.

## Added after the first handover (requested)
- The desk members were renamed to say what they do, and moved into a left-to-right flow above the river.
- News is scored by a word list, not AI, with a default weight of 10 points. Only headlines older than the clock on screen are used.
- "Dummy trades" are a separate Demo Momentum strategy rather than loosened 1992 Sweep rules, so real results stay honest.
- Demo trades reuse the test-fixture flag: excluded from statistics and the live lock count, and blocked from any broker.
- Demo trading has looser limits (5 open, 40 a day, 5% daily loss, no cooldown).

## Changes made in this copy
This folder is based on [DalalQP-Pro](https://github.com/sumedhkumar/DalalQP-Pro), commit `6e45e11` (MIT, Sumedh Kumar). It was checked against the build prompt on Windows 11 with Python 3.15 and these things were changed:
- **Non-English folder names.** Yahoo downloads failed when the project path had letters such as 文档, because the download library cannot open its certificate file there. A copy of the file is kept in the temporary folder. Certificate checks stay on.
- **Python 3.15.** It gets a newer numpy, because the pinned version has no build for it.
- **A real order is never sent twice.** An order with no reply used to be sent once more if the broker's order book did not show it yet. The book can lag, so it is now only looked for: 30 seconds for an entry, 10 for an exit. An entry that never appears is marked rejected with a note to check the broker's app. A protective stop that never appears closes the position.
- **Those waits use the real clock.** They used the candle time, which can be minutes old, so the app could give up on a live order too early.
- **Stale live prices.** Age is measured from the exchange's time on the quote, not from when the reply arrived, so a frozen feed blocks new entries. The computer's clock must be right.
- `run.py` installs interface packages with `npm ci`, so the lock file is followed exactly and not rewritten.
- Browser tests use the installed Google Chrome by default.
- The hall at the end of the opening is furnished (quote boards, desks, telephones, slips). The boards carry chalk strokes, not figures, so no made-up price is shown.
- Tick boxes and time fields use light controls on cream paper. An empty tick box used to look ticked, which mattered for the static IP lock.
- The strategy guide now says what the code does: after T1 the stop moves to entry plus costs and stays there.
