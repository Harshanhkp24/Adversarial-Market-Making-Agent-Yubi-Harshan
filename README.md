# Adversarial Market-Making Agent

A deterministic market-making simulation built for **Problem 3: Adversarial Market-Making Agent** in the Yubi Engineering Campus Challenge. It models a limit order book, a risk-gated quoting agent, and adversarial order flow across calm, price-jump, and toxic-market scenarios.

The project has two evaluation modes: a seeded synthetic tournament and historical CSV replay. Both run the same passive `ASQuoter` strategy and risk controls. This is a simulator/backtester; it does not connect to an exchange, submit live orders, train a model, or automatically tune the strategy. A replay result measures this fixed strategy under the supplied data and the replay's fill assumptions.

The agent observes the public book, recent trades, its own fills, and its current inventory. It estimates a reference price from the microprice, then adjusts quote prices and sizes using volatility, inventory, order-flow toxicity, and marked Hawkes trade intensities. Risk checks constrain inventory and prevent the market maker from intentionally crossing the spread. In synthetic scenarios, the informed simulated trader can see latent fair value; the market maker cannot.

## Start in the repository root

Run the commands below from the cloned repository's top-level folder. This is the folder containing `Dockerfile`, `run.py`, and this `README.md`. Do not `cd` into a nested project folder.

In PowerShell, move to your clone's folder (adjust the path if needed):

```powershell
Set-Location -LiteralPath 'C:\path\to\Adversarial-Market-Making-Agent-Yubi-Harshan'
Get-Location
Test-Path .\Dockerfile
```

`Test-Path` should print `True`. Docker Desktop must be running for Docker commands.

## One-command Docker run with dashboard

From the repository root, with Docker Desktop running, run this in Windows PowerShell:

```powershell
./start.ps1
```

It builds the pinned Python `3.12.7` image, runs the invariant tests and seeded tournament to completion, then starts the web dashboard in Docker, waits for it to respond, and opens it in your browser. The dashboard automatically runs the full 1,500-step `jump` scenario (seed 202) and presents metrics and charts. Use its controls to switch scenarios or rerun with different settings. Docker Desktop must be running. To stop the dashboard container, run `docker stop yubi-mm-desk`.

The default image command runs tests and the seeded tournament, prints JSON, and exits:

```bash
docker build -t yubi-mm . && docker run --rm yubi-mm
```

To also start the dashboard on macOS/Linux, run `docker run --rm -p 8765:8765 yubi-mm python run_ui.py --host 0.0.0.0 --no-browser`, then open [http://127.0.0.1:8765/](http://127.0.0.1:8765/) in your browser.

If Docker Desktop reports that Virtual Machine Platform is not enabled, Docker cannot start on that Windows installation until the Windows feature is enabled and the machine is restarted. To run without Docker, use the Python setup below; `python run.py` runs the tests and simulation directly.
## Run locally with Python

Install Python 3.12, then create and activate a virtual environment from the repository root:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock
python run.py
```

`python run.py` runs the tests and seeded simulations. You do not need GNU Make for this workflow. On macOS/Linux, create the environment with `python3.12 -m venv .venv` and activate it with `source .venv/bin/activate` before running the pip and Python commands above.

## View the interactive frontend

To launch the dashboard directly from a Python checkout, run `python run_ui.py` and open the local URL it prints.

With Python dependencies installed, start it from the repository root:

```powershell
python run_ui.py
```

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/). Keep the terminal open while using the dashboard; press `Ctrl+C` to stop the server.

## Other useful commands

Run a single scenario with custom parameters (from the repository root):

```powershell
python -c "import sys; sys.path.insert(0, 'src'); from mm.cli import main; raise SystemExit(main(['--scenario', 'toxic', '--seed', '303', '--steps', '1500', '--delay-steps', '2', '--q-max', '20']))"
```

To see all CLI options, replace the argument list with `['--help']` in the command above. The main options are `--scenario`, `--seed`, `--steps`, `--delay-steps`, `--q-max`, `--replay`, `--tick-size`, and `--queue-haircut`.

Run only the test suite:

```powershell
python -m pytest -q
```

Replay the included sample historical tape:

```powershell
python -c "import sys; sys.path.insert(0, 'src'); from mm.cli import main; raise SystemExit(main(['--replay', 'tests/fixtures/replay_ok.csv']))"
```

Historical replay is opt-in and is not part of the default run.

The dashboard also accepts historical CSV files with **Replay market data**. Choose a UTF-8 CSV, set its decimal tick size and risk controls, then upload it to the local dashboard. Uploads are limited to 20 MB and are parsed in memory; uploaded files are not retained. Required columns are `ts_ns,event_type`; supported event types are `L1`, `L2`, and `TRADE`. Rows must already be in timestamp order. Prices are decimal strings converted to integer ticks using the tick size you select.

| Event type | Event-specific columns | Behavior |
|---|---|---|
| `L1` | `bid_price,bid_size,ask_price,ask_size` | Replaces the current best bid/ask snapshot. Leave a side blank when it is unavailable. |
| `L2` | `side,price,size`; optional `seq` | Sets or removes one price level. `side` is `BUY` or `SELL`; `size=0` removes the level. Sequence gaps halt replay and pull quotes when sequence numbers are supplied. |
| `TRADE` | `price,size,aggressor_side` | Adds a public trade print. `aggressor_side` is `BUY` or `SELL`. |

All rows require `ts_ns,event_type`. L2 events require `side`, `price`, and `size`; trades require `price`, `size`, and `aggressor_side`. L1 best prices and sizes may be blank when a side is unavailable. The sample files [`replay_ok.csv`](tests/fixtures/replay_ok.csv) and [`replay_gap.csv`](tests/fixtures/replay_gap.csv) show valid and gap-containing streams.

Historical replay estimates passive fills from trade prints and displayed queue-ahead size. The queue haircut scales the print quantity that is allowed to fill the simulated quote; the dashboard uses `1.0`, while the CLI lets you set `--queue-haircut` from `0.0` to `1.0`. Queue position, hidden liquidity, venue fees, and some venue-specific events may not be observable in a CSV, so replay results depend on these assumptions and are not live-performance claims. The dashboard reports P&L, per-step Sharpe, maximum drawdown, fill count, filled quantity, fill ratio, and h1/h5/h20 markouts. Fill ratio is filled quantity divided by submitted quantity; markouts are measured in ticks and negative values can signal adverse selection.

The synthetic dashboard includes playback charts for quotes, microprice, the simulator's latent fair value, equity, inventory, and toxicity. Historical replay currently presents a summary rather than the synthetic step-by-step charts because its adapter does not produce that synthetic trace format.

### Interpreting metrics

- **P&L / terminal P&L** is the end-of-run mark-to-market equity change.
- **Sharpe** is mean divided by standard deviation of per-step equity changes; it is not annualized.
- **Maximum drawdown** is the largest peak-to-trough decline in marked equity.
- **Fill count** counts fill events; **filled quantity** counts units. **Fill ratio** is filled quantity divided by submitted quantity.
- **Markout h1/h5/h20** is signed price movement after a fill at the corresponding event/step horizon, averaged by filled quantity. Negative markouts can indicate adverse selection.
- **Time-weighted absolute inventory** summarizes the size of inventory exposure during the run; terminal inventory shows the ending position.

## What the system covers

- FIFO matching with integer-tick prices and an explicit order lifecycle.
- A causal agent interface that separates public book information from latent information given to the informed simulated trader.
- Avellaneda-Stoikov style quotes adjusted for inventory, volatility, order-flow toxicity, and marked Hawkes intensities.
- Risk checks at order submission and activation, including open-order reservations and position limits.
- Deterministic seeded adversaries and scenario metrics.
- Decimal tick conversion and sequence-gap-safe CSV replay through both the CLI and dashboard upload.

See [`SUBMISSION.md`](SUBMISSION.md) for the technical report, assumptions, benchmark results, and AI assistance audit. See `src/mm/` for implementation and `tests/` for invariant and edge-case coverage.

## Repository layout

```text
.
|-- Dockerfile
|-- Makefile
|-- README.md
|-- SUBMISSION.md
|-- pyproject.toml
|-- requirements.lock
|-- run.py
|-- run_ui.py
|-- src/mm/       # simulation, strategy, risk, replay, and UI
`-- tests/        # automated tests and replay fixtures
```
