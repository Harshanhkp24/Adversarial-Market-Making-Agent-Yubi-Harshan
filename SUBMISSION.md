# Submission Header: Problem 3 - Adversarial Market-Making Agent

Candidate Name: Harshan Kumar Potti

Institution & Roll Identifier: VIT Bhopal university | 23BAI10451

GitHub Repository Link: https://github.com/Harshanhkp24/Adversarial-Market-Making-Agent-Yubi-Harshan

Target Commit Hash: `3668053`

## 1. Problem Definition

Build a passive market maker that quotes both sides of a limit order book while controlling inventory and adverse selection. It reacts to microprice, volatility, toxicity, and adversarial flow without seeing latent fair value. It is compared with NaiveMM in calm, jump, and toxic regimes.

## 2. Solution Approach with Use Case

The intended use is to evaluate a passive market maker in repeatable simulated regimes and inspect its behavior against a user-supplied historical event stream. The strategy is a fixed, parameterized Avellaneda–Stoikov-style quoter; replay does not train it or automatically search for profitable parameters. Neither workflow connects to a live venue.

1. **Run the synthetic evaluation.** From the repository root, `docker build -t yubi-mm .` followed by `docker run --rm yubi-mm` runs the invariant tests and seeded calm, jump, and toxic scenarios, then prints JSON metrics. `python run.py` provides the same workflow in a local Python 3.12 environment.
2. **Inspect a synthetic run.** On Windows, `./start.ps1` builds the image, runs the tests and seeded tournament, starts the dashboard, and opens it in a browser. The dashboard begins with jump seed 202 and 1,500 steps. Change scenario, seed, step count, simulated order delay, and inventory limit, then use playback to inspect quotes, prices, equity, inventory, and toxicity over time.
3. **Evaluate historical data.** In the dashboard, choose a UTF-8 CSV, specify its decimal price tick size and risk limit, and select **Replay market data**. The upload path uses the same CSV parser and replay adapter as the CLI. The report includes processed-event/sequence status, P&L, per-step Sharpe, drawdown, fill events, filled units, fill ratio, and h1/h5/h20 markouts. From the repository root, the CLI alternative is `python -c "import sys; sys.path.insert(0, 'src'); from mm.cli import main; raise SystemExit(main(['--replay', 'path/to/data.csv', '--tick-size', '0.01', '--queue-haircut', '0.75']))"`.
4. **Interpret the results as model estimates.** The market maker receives causal public `BookView` data, its own fills, and its step number. Only `InformedFlowAgent` in the synthetic environment sees latent fair value/drift. Seeded RNG order enables repeatability; the passive-observer test checks that observing the simulation does not change agent outcomes. Historical replay estimates queue position and passive fills, so it cannot establish live profitability.

## 3. User Interface Design

The CLI prints JSON metrics. The **Market Maker Strategy Lab** UI (`run_ui.py` or `mm.cli --ui`) at `http://127.0.0.1:8765/` supports two workflows. Synthetic runs show summary metrics and playback charts for quotes, microprice, latent fair value, equity, inventory, and toxicity. Historical CSV replay accepts uploads up to 20 MB and presents a replay summary with fill count and quantity separately, fill ratio, drawdown, Sharpe, and markouts. Uploaded CSV text is parsed for the request and is not retained as a file. The historical replay view is a summary; it does not currently provide synthetic-style step playback charts.

## 4. System Architecture & Technical Approach

`MatchingEngine` coordinates `OrderRegistry`, integer-tick FIFO `PriceTimeLOB` (`dict[int, deque]`), callbacks, latency, and metrics. Registry transitions use an O(1) live-ID index. `RiskGate` checks submission/activation and reserves inventory for resting orders. `LedgerMetrics` marks to uncrossed mid, last trade, or prior mark.

`ASQuoter` uses spread-damped microprice and inventory reservation; half-spread includes volatility, liquidity, and VPIN terms. `MarkedHawkes` updates intensities in O(1); `ToxicityOFI` tracks OFI, volume-bucket VPIN, and markouts. Quotes use integer ticks and stay passive. Decimal conversion and CSV replay support L1/L2/trade events from both CLI and dashboard uploads. The replay adapter estimates queue-ahead size and applies a queue haircut; exact historical queue priority and hidden liquidity are unavailable from the supported input alone.

## 5. Invariants, Concurrency & Edge Conditions

Invariants: inventory stays within Q_max; resting orders reserve capacity; prices align to ticks; passive quotes do not cross; terminal orders cannot refill. Delayed orders cannot fill before activation; pending cancellation blocks activation, while an in-flight cancel can race with a fill. Accounting checks `cash + inventory * mark == equity` within `tick_value * 1e-9`. Each HTTP request runs an independent seeded engine.

Tests cover lifecycle/matching, delay and cancel races, risk/accounting, determinism, observer invariance, regime stress, tick conversion, and replay gaps. Replay pulls quotes on L2 sequence gaps.

## 6. Empirical Benchmarks & Performance Metrics

All runs use 1,500 steps/regime, `dt=0.01s`, tick value `$0.01`, Q_max 20, zero delay, and passive-only market making. Sharpe is mean/std of per-step equity changes, not annualized. Markouts are ticks.

| Regime/seed | Agent | PnL $ | Sharpe | Max DD $ | TW abs inventory | Fill ratio | Markout h1/h5/h20 |
|---|---|---:|---:|---:|---:|---:|---|
| Calm/101 | ASQuoter | 2.35 | 0.1174 | 1.08 | 0.94 | 5.7% | 0.45/-0.84/-1.68 |
| Calm/101 | NaiveMM | 26.56 | 0.1487 | 7.88 | 9.30 | 68.1% | 0.60/0.53/0.32 |
| Jump/202 | ASQuoter | -4.62 | -0.0914 | 5.52 | 1.55 | 33.1% | 0.18/-0.58/-0.53 |
| Jump/202 | NaiveMM | -5.11 | -0.0200 | 11.78 | 10.41 | 61.9% | 0.18/-0.17/-0.58 |
| Toxic/303 | ASQuoter | -11.58 | -0.1756 | 12.10 | 1.85 | 34.3% | 0.10/-1.02/-1.18 |
| Toxic/303 | NaiveMM | -40.66 | -0.1377 | 42.08 | 11.33 | 62.9% | 0.07/-0.69/-1.13 |

Reported run: 29 tests in 1.16s; 69.7k-71.9k events/s; p50 decision latency about 19-20 µs and p99 about 32-33 µs; maximum accounting error below `1.4e-14`. These are synthetic seeded results, not live-market performance estimates.

## 7. Trade-Off Analysis & Scalability Limits

Python/NumPy favor clarity and fast iteration over compiled tick speed. Passive-only checks avoid IOC flattening but can leave inventory during persistent moves. At 10x load, likely bottlenecks are `Order` allocations, dictionary/deque operations, and callbacks. Keep `AgentProtocol`, batch risk checks, use NumPy arrays/ring buffers, and consider a Rust FIFO core after profiling. Current figures are not a 10x test.

## 8. AI Assistance Audit Log

Cursor, Grok, and Antigravity assisted implementation/testing. AI debugging found: (1) midpoint rounding caused NaiveMM half-tick drift; midpoint handling was fixed; (2) unbounded squared-change variance blew out spreads; variance was bounded; (3) Hawkes response chased buy sweeps; response limits and anti-sweep guards were added; (4) O(N²) live-order scans became an O(1) ID index. Regression tests and accounting invariants checked the fixes.
