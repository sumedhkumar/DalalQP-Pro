<div align="center">

<img src="docs/assets/hero.svg" alt="Dalal Pilot '92 by SUMEDHHKUMAR.ai" width="100%">

[![License: MIT](https://img.shields.io/badge/License-MIT-f0b429?style=for-the-badge)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-0d332c?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![React 19](https://img.shields.io/badge/React-19-0d332c?style=for-the-badge&logo=react&logoColor=white)](frontend/)
[![Paper trading by default](https://img.shields.io/badge/Trading-Paper_by_default-2e7d4f?style=for-the-badge)](#live-trading)

[![YouTube](https://img.shields.io/badge/YouTube-@sumedhhkumar-c4302b?logo=youtube&logoColor=white)](https://www.youtube.com/@sumedhhkumar?sub_confirmation=1)
[![Instagram](https://img.shields.io/badge/Instagram-@sumedhhkumar.ai-833ab4?logo=instagram&logoColor=white)](https://www.instagram.com/sumedhhkumar.ai/)

**[Overview](#overview) · [Demo](#demo) · [Architecture](#architecture) · [Method](#method) · [Quick start](#quick-start) · [Limitations](#evaluation-and-limitations) · [Citation](#citation)**

</div>

## Overview

Dalal Pilot ’92 is a local web app that scans the Nifty 50, 100 or 500, selects the 5 strongest and 5 weakest stocks, searches them for one price-action setup, and draws the entry, stop and targets. A pipeline of specialised agents does the work in the open, and you approve each trade or switch on automation. It trades on paper unless you deliberately open every live lock.

> [!WARNING]
> **Educational software. Not investment advice. Trading can lose money.**
> In the replay sample available while this was built, the strategy **lost money after costs**.

| Transparent | Controlled | Reproducible |
|:---|:---|:---|
| Each agent lights up only when it has really acted, and **Why no trade?** names the rule that failed. | Human approval, risk gates, a kill switch and paper trading by default. | One strategy implementation serves replay, delayed, live, paper and backtest. |

## Demo

<div align="center">
<img src="docs/assets/demo.webp" alt="Recording of the desk replaying a past session" width="100%">
<br>
<sub>A replayed session running the <b>Demo Momentum</b> dummy strategy. Its headlines are made up and its trades never count in results.</sub>
</div>

## Architecture

<img src="docs/assets/pipeline.svg" alt="Price Feed, Stock Picker, News Reader, Chart Marker, Setup Hunter, Second Opinion, Risk Guard, You, Order Desk" width="100%">

Only **Second Opinion** can use AI. The others follow written rules. The AI can approve or reject a setup the rules found, and cannot change prices or quantity.

| Layer | Built with |
|---|---|
| Engine and API | Python, FastAPI, pandas, SQLModel |
| Interface | React, TypeScript, three.js, Lightweight Charts |
| Data and brokers | Yahoo Finance (delayed and replay), Angel One SmartAPI (optional) |

## Method

**The 1992 Sweep** waits for price to poke through an obvious level, snap back, move away with force, and then enters on the pullback.

```mermaid
flowchart LR
    A[Liquidity sweep] --> B[Reclaim] --> C[Displacement] --> D[Structure break] --> E[Fair value gap<br>and retracement] --> F[Score out of 100] --> G[Risk gates] --> H[Trade slip]
```

Every rule, price and score weight is specified in [docs/STRATEGY.md](docs/STRATEGY.md).

## Gallery

| The Ring | Chart Room |
|:---:|:---:|
| <img src="screenshots/04-ring-1920x1080.png" alt="The Ring"> | <img src="screenshots/05-chart-room-1920x1080.png" alt="Chart Room"> |
| **Khata: results after costs** | **Records: backtests** |
| <img src="screenshots/07-khata-1920x1080.png" alt="Khata"> | <img src="screenshots/08-record-room-1920x1080.png" alt="Records"> |

## Quick start

### Windows
1. Install [Python 3.11 or newer](https://www.python.org/downloads/) (tick **Add python.exe to PATH**) and [Node.js 22 LTS](https://nodejs.org/).
2. Open the project folder, click the address bar, type `powershell` and press Enter.
3. Type `python run.py`

### macOS
1. Install [Python 3.11 or newer](https://www.python.org/downloads/) and [Node.js 22 LTS](https://nodejs.org/).
2. Open Terminal, type `cd ` (with a space), drag the project folder onto the window and press Enter.
3. Type `python3 run.py`

The first start installs what it needs and downloads price data, so it takes a few minutes and needs the internet. Your browser then opens. Press **Ctrl+C** in the terminal to stop.

No keys are needed. Without them you get replay of real past sessions, today's delayed prices and paper trading.

## Evaluation and limitations

- In the replay sample available while this was built, the 1992 Sweep **lost money after costs**. Past replays do not predict future results.
- Fewer than 100 trades is too few to judge anything.
- Paper fills are pessimistic on purpose, and still only approximate a real market.
- **The Angel One connection has only been tested against a stand-in, never a real account.**

## User guide

### Replay
The bar at the bottom picks a past session and plays it candle by candle. **Next setup** jumps to the next complete setup. Replay sessions are at least 30 days old.

Every screen says what you are looking at: **REPLAY**, **DELAYED**, **LIVE** or **SYNTHETIC**, with the time in IST. SYNTHETIC means there was no internet and no saved data: the prices are made up and never count in your results.

### The desk
Eight steps run left to right above the river, and each lights up only when it has really acted:

Price Feed → Stock Picker → News Reader → Chart Marker → Setup Hunter → Second Opinion → Risk Guard → **You** → Order Desk

Only Second Opinion can use AI. The others follow written rules.

### News
The News Reader scores recent Yahoo headlines with a word list and adds or takes up to 10 points from a setup's score (**Settings → News weight**). Headlines newer than the time on screen are ignored. Yahoo only serves recent news, so replays of older sessions usually have none. Backtests of the 1992 Sweep do not use news.

### Strategies and demo trades
**Strategies** lets you choose what the desk follows, and shows each strategy's profits and losses.
- **The 1992 Sweep:** the real rules. It trades rarely.
- **Demo Momentum:** a dummy strategy that trades often, for demonstrations. It may show made-up headlines marked "(demo)". Its trades are labelled **DEMO**, can never reach a broker, and are left out of your results. In testing it **lost money**, mostly to costs.

To watch trades happen: choose Demo Momentum, switch automation on, and press **Play**.

### Approval
A complete setup appears as a trade slip with quantity, entry, stop, targets, money at risk, costs and a countdown. **Approve** places a paper order. **Tear up** discards it. If you do nothing, it expires.

A slip is not a fill: the order fills only if price later trades through the entry.

### Automation
Click **Manual** in the top bar and confirm. Setups scoring 75 or more are then placed without a click, within your risk limits. A visible **AUTO** lamp stays on. It switches itself off after the Closing Bell, the daily loss limit, a data failure or a restart.

### The Closing Bell (kill switch)
Press and hold it. It cancels resting orders, closes open positions and blocks new ones until you hold it again to release it.

### The books
- **Khata:** your results after all costs, open positions, history, trade replays and CSV export.
- **Records:** backtests on the saved sessions. Fewer than 100 trades is too few to judge anything.
- **Chart Room:** the setup drawn on the chart, and **Why no trade?**
- **Settings:** universe, data source, strategy and risk numbers.

The rules are in [docs/STRATEGY.md](docs/STRATEGY.md).

### Getting keys (optional)
Enter keys on the **Trunk Call** screen. They are saved to the `.env` file on your computer. Never share that file.

#### Angel One (live prices and real orders)
1. You need an Angel One account.
2. Sign in to [SmartAPI](https://smartapi.angelbroking.com/) and create an app to get an **API key**. It asks for your static IP.
3. Open **Enable TOTP** on the same site and copy the **secret text** shown with the QR code.
4. Enter the API key, client code, PIN and TOTP secret, press **Save**, then **Test connection**.

Angel changes its site from time to time; follow their current instructions if a link has moved.

#### DeepSeek (AI second opinion)
1. Create a key at [platform.deepseek.com](https://platform.deepseek.com/api_keys). It is a paid service, at low cost.
2. Enter it, press **Save**, then **Test connection**.

The AI can only approve or reject a setup the rules found. It cannot change prices or quantity. Without a key, written rules give the second opinion, labelled **RULES**.

### Live trading
**The Angel One connection has only been tested against a stand-in, never a real account.** Treat live mode as untested: watch your broker's own app, and start with one share.

Real orders need all of these, shown on the Trunk Call screen:
1. `LIVE_TRADING_ENABLED=true` in `.env`
2. A passed broker test, with the data source set to Live
3. 20 closed paper trades, and you have opened your net results
4. Your static IP confirmed with the broker
5. **I UNDERSTAND THE RISK** typed in this session

Then choose **BROKER (real money)**. The frame turns red. Automation in live mode asks for a second confirmation. After a restart you are back on paper.

Check the rules that apply to you for API and algorithmic trading with your broker before using it.

### Keyboard
`1` to `8` rooms · `Space` play/pause · `→` step · `J` next setup · `R` recording mode · `M` sound · `T` tour · `Ctrl/Cmd + K` commands · `?` all shortcuts

### Common problems
| Problem | What to do |
|---|---|
| `python` is not recognised | Reinstall Python with **Add to PATH** ticked, or try `py run.py` |
| Python or Node version too old | Install the versions above |
| Install fails | Check your internet, delete the `.venv` folder and `frontend/node_modules`, run again |
| `Already running at ...` | A copy is running. Open that address, or stop it with Ctrl+C first |
| SYNTHETIC banner | No market data could be downloaded. Connect to the internet and restart |
| A real order says "no reply" | The broker did not confirm it and the app will not send it again. Check your broker's own app |
| No trade all day | Normal. Open **Why no trade?** |
| Nifty 100 or 500 is greyed out | Still downloading. Wait a few minutes |
| Broker test fails | Check the four values and that your computer's clock is correct (TOTP depends on it) |
| Want to start over | Stop the app and delete `dalal.db`. This erases your paper history |

## Development

```
.venv/Scripts/python -m pytest          # backend tests (macOS: .venv/bin/python)
cd frontend
npx tsc --noEmit -p . && npm test       # type check and unit tests
npx playwright test                     # browser tests in Google Chrome; starts its own copy of the app
SHOTS=1 npx playwright test screens     # retake screenshots
```
To test in another browser set `PW_CHANNEL=msedge`, or run `npx playwright install chromium` and set `PW_CHANNEL=chromium`.

To add another broker see [docs/ADDING_A_BROKER.md](docs/ADDING_A_BROKER.md). Choices made while building are in [DECISIONS.md](DECISIONS.md).

## Citation

```bibtex
@software{kumar2026dalalpilot,
  author  = {Kumar, Sumedh},
  title   = {Dalal Pilot '92: A Multi-Agent Trading Desk for Price-Action Research on Indian Equities},
  year    = {2026},
  version = {1.0.0},
  url     = {https://github.com/sumedhkumar/DalalQP-Pro}
}
```

## License

Code is released under the [MIT License](LICENSE), © 2026 Sumedh Kumar. The licence does not grant rights to the **SUMEDHHKUMAR.ai** name or branding, or to market data and news from third parties.

<div align="center">
<img src="docs/assets/footer.svg" alt="SUMEDHHKUMAR.ai" width="100%">
</div>
