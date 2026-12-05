# Adversarial Market-Making Agent

A deterministic market-making simulation built for **Problem 3: Adversarial Market-Making Agent** in the Yubi Engineering Campus Challenge. It models a limit order book, a risk-gated quoting agent, and adversarial order flow across calm, price-jump, and toxic-market scenarios.

## Requirements

- Python 3.12 or Docker
- `make` for the local one-command run (optional)

Dependencies are pinned in [`requirements.lock`](requirements.lock). The Docker image uses `python:3.12.7-slim`.

## Run the full submission

From the repository root, run this single command:

```bash
docker build -t yubi-mm . && docker run --rm yubi-mm
```

This builds the image, runs the automated invariant tests, then runs the seeded `calm`, `jump`, and `toxic` simulations and prints metrics. Docker is the recommended route because it uses the pinned Python version and dependencies.

Alternatively, with Python 3.12 and `make` installed:

```bash
make run
```

Or run locally in a virtual environment:

```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.lock
python run.py
```

## View the interactive frontend

The dashboard is part of the project. It lets a reviewer choose a scenario and watch the simulated market and agent behavior in a browser.

With Python dependencies installed, run this from the repository root:

```bash
python run_ui.py
```

Then open [http://127.0.0.1:8765/](http://127.0.0.1:8765/) if it does not open automatically. Keep the terminal running while using the dashboard; press `Ctrl+C` to stop it.

To view it in Docker, first build the image using the full submission command above, then run:

```bash
docker run --rm -p 8765:8765 yubi-mm python run_ui.py --host 0.0.0.0 --no-browser
```

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/) in the host browser. The container command overrides the default test-and-tournament run and serves the frontend until stopped.

## Other useful commands

Run only the test suite:

```bash
python -m pytest -q
```

Replay the included sample historical tape:

```bash
make replay
```

Replay is opt-in and is not part of the default run.

## What the system covers

- FIFO matching with integer-tick prices and an explicit order lifecycle.
- A causal agent interface that separates public book information from latent information given to the informed simulated trader.
- Avellaneda–Stoikov style quotes adjusted for inventory, volatility, order-flow toxicity, and marked Hawkes intensities.
- Risk checks at order submission and activation, including open-order reservations and position limits.
- Deterministic seeded adversaries and scenario metrics.
- Decimal tick conversion and sequence-gap-safe CSV replay.

See [`SUBMISSION.md`](SUBMISSION.md) for the technical report, assumptions, benchmark results, and AI assistance audit. See `src/mm/` for implementation and `tests/` for invariant and edge-case coverage.

## Repository layout

```text
.
├── Dockerfile
├── Makefile
├── README.md
├── SUBMISSION.md
├── pyproject.toml
├── requirements.lock
├── run.py
├── run_ui.py    # launches the interactive dashboard
├── src/mm/       # simulation, strategy, risk, replay, and UI
└── tests/        # automated tests and replay fixtures
```
