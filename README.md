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

## One-command run (assignment requirement)

From the repository root, with Docker Desktop running, copy and run this single line in Windows PowerShell:

```powershell
docker build -t yubi-mm .; if ($LASTEXITCODE -eq 0) { docker run --rm yubi-mm }
```

It builds the pinned Python `3.12.7` image, runs the automated invariant tests, then executes the seeded `calm`, `jump`, and `toxic` simulations and prints metrics. The full test-and-simulation run completes well within the assignment's three-minute limit on the development environment; Docker image build time depends on the machine and network.

On macOS/Linux, the equivalent one-line command is:

```bash
docker build -t yubi-mm . && docker run --rm yubi-mm
```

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

The dashboard lets you select a scenario and inspect the simulated market and agent behavior in a browser.

With Python dependencies installed, start it from the repository root:

```powershell
python run_ui.py
```

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/). Keep the terminal open while using the dashboard; press `Ctrl+C` to stop the server.

To run the dashboard in Docker, build the image as shown above, then run:

```powershell
docker run --rm -p 8765:8765 yubi-mm python run_ui.py --host 0.0.0.0 --no-browser
```

Then open [http://127.0.0.1:8765/](http://127.0.0.1:8765/) in your browser. This command serves the frontend instead of running the default tests and tournament.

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
