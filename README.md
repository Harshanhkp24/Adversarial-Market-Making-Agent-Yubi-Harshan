# Adversarial Market-Making Agent

A deterministic market-making simulation built for **Problem 3: Adversarial Market-Making Agent** in the Yubi Engineering Campus Challenge. It models a limit order book, a risk-gated quoting agent, and adversarial order flow across calm, price-jump, and toxic-market scenarios.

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

Run only the test suite:

```powershell
python -m pytest -q
```

Replay the included sample historical tape:

```powershell
python -c "import sys; sys.path.insert(0, 'src'); from mm.cli import main; raise SystemExit(main(['--replay', 'tests/fixtures/replay_ok.csv']))"
```

Historical replay is opt-in and is not part of the default run.

The dashboard also accepts historical CSV files with **Run CSV Replay**. Choose a UTF-8 CSV, set its decimal tick size and risk controls, then upload it to the local dashboard. Uploads are limited to 20 MB and are processed in memory/temp storage for that request. Required columns are `ts_ns,event_type`; supported event types are `L1`, `L2`, and `TRADE`. L1 rows use `bid_price,bid_size,ask_price,ask_size`; L2 rows use `seq,side,price,size` (`side` is `BUY` or `SELL`, and size `0` removes a level); TRADE rows use `price,size,aggressor_side` (`BUY` or `SELL`). Prices are decimal strings in the configured tick size. `tests/fixtures/replay_ok.csv` is a sample. L2 sequence gaps stop replay and pull the agent's quotes. Replay reports are estimates because historical queue position and fills are modeled.

## What the system covers

- FIFO matching with integer-tick prices and an explicit order lifecycle.
- A causal agent interface that separates public book information from latent information given to the informed simulated trader.
- Avellaneda-Stoikov style quotes adjusted for inventory, volatility, order-flow toxicity, and marked Hawkes intensities.
- Risk checks at order submission and activation, including open-order reservations and position limits.
- Deterministic seeded adversaries and scenario metrics.
- Decimal tick conversion and sequence-gap-safe CSV replay.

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
