# Problem 3: Adversarial Market-Making Agent

- **Candidate:** Harshan Kumar Potti (`VIT Bhopal university | 23BAI10451`)
- **Repository:** [https://github.com/Harshanhkp24/Adversarial-Market-Making-Agent-Yubi-Harshan](https://github.com/Harshanhkp24/Adversarial-Market-Making-Agent-Yubi-Harshan)
- **Target Commit Hash:** `PENDING_FREEZE_SHA`
- **Runtime:** Python `3.12.7` (`python:3.12.7-slim`), `numpy==2.3.4`, `pytest==8.3.4` (`requirements.lock`)
- **Build & Run:** `docker build -t yubi-mm . && docker run --rm yubi-mm`

## 1. System Architecture & Lifecycle Separation
The desk isolates order lifecycle (`OrderRegistry`), matching (`PriceTimeLOB`), causality (`MatchingEngine`), quoting (`ASQuoter`, `ToxicityOFI`), risk (`RiskGate`), and accounting (`LedgerMetrics`). `OrderRegistry` enforces transitions (`NEW -> PENDING -> OPEN -> PARTIALLY_FILLED -> FILLED`, `CANCELED`, `REJECTED`) with an `O(1)` live-ID index. Zero-delay synthetic runs skip `PENDING` (`NEW -> OPEN`) via the same state machine. `PriceTimeLOB` stores integer-tick FIFO `deque` queues; matching refuses zero-remaining or terminal IDs.

## 2. Information Boundary & Determinism
All agents implement `on_event(book_view, own_fills, t) -> list[OrderIntent]`. `BookView` exposes only BBO, anonymous `PublicPrint`s, `last_trade`, own orders/fills, inventory, and cash. `LatentMarketState` (fair value and drift) is passed solely to `InformedFlowAgent`. One `np.random.Generator` stream drives each scenario in fixed registration order (`mm`, `naive_mm`, `uninformed`, `informed`, `herding`, `dump`), ensuring deterministic replay and observer invariance.

## 3. Risk Gate & Accounting Invariant
`RiskGate` validates orders at submit (`NEW`) and activation (`PENDING -> OPEN`) using open-order reservation (`buy_cap = Q_max - q - resting_bids`, `sell_cap = Q_max + q - resting_asks`), notional limits, tick alignment, `max_open_orders`, and passive-only non-crossing rules. Breaches pull risk-increasing quotes without IOC flattening. `LedgerMetrics` marks to uncrossed mid, else `last_trade`, else `previous_mark`, checking `cash + inventory * mark == equity` within `tick_value * 1e-9` on every fill and step.

## 4. Microprice, O(1) Hawkes & VPIN Quoting
`ASQuoter` anchors to spread-damped microprice $P_{\text{micro}}(t) = S_t + g(I_t,\Delta_{\text{spread}})$ with $I_t = V_{\text{bid}}/(V_{\text{bid}}+V_{\text{ask}})$ damped as $\Delta_{\text{spread}}$ widens. `MarkedHawkes` updates buy/sell intensities in $O(1)$ time: $\lambda(t)=\mu+R(t)$, $R(t_i)=e^{-\beta(t_i-t_{i-1})}R(t_{i-1})+\alpha_0+\kappa\ln(1+V_i)$. Using online variance $\sigma^2$, liquidity $k$, and causal `ToxicityOFI` (volume-bucket VPIN, $\text{OFI}=\Delta V_{\text{bid}}-\Delta V_{\text{ask}}$, and completed markouts at `step >= fill.step + 5`):
- $r_t = P_{\text{micro}}(t) - q_t\gamma\sigma^2(T-t) + \eta_{\text{hawkes}}(\lambda_{\text{buy}}-\lambda_{\text{sell}})$ (bounded with anti-sweep guards so quotes back away from toxic sweeps without chasing).
- $\delta_t = \gamma\sigma^2(T-t) + (2/\gamma)\ln(1+\gamma/k) + \phi\cdot\text{VPIN}_t$, quoting $P_{\text{bid}}=r_t-\delta_t/2$ and $P_{\text{ask}}=r_t+\delta_t/2$ on integer ticks with min-spread floors and risk-side size decay to zero at $|q_t|=Q_{\max}$.

## 5. Synthetic Tournament Benchmarks & UI
Assumptions: `1500` steps/regime, `dt=0.01s`, `tick_value=0.01`, `Q_max=20`, `delay_steps=0`, passive-only MM. Sharpe is `mean/std` of per-step equity changes (not annualized). Opt-in web frontend: `python -m mm.cli --ui`.

| Regime (Seed) | Agent | PnL (\$) | Sharpe | Max DD (\$) | TW `\|q\|` | Fill % | Markout h1/h5/h20 |
|---|---|---:|---:|---:|---:|---:|---|
| `calm` (101) | `ASQuoter` | `+2.35` | `+0.1174` | `1.08` | `0.94` | `5.7%` | `+0.45/-0.84/-1.68` |
| `calm` (101) | `NaiveMM` | `+26.56` | `+0.1487` | `7.88` | `9.30` | `68.1%` | `+0.60/+0.53/+0.32` |
| `jump` (202) | `ASQuoter` | `-4.62` | `-0.0914` | `5.52` | `1.55` | `33.1%` | `+0.18/-0.58/-0.53` |
| `jump` (202) | `NaiveMM` | `-5.11` | `-0.0200` | `11.78` | `10.41` | `61.9%` | `+0.18/-0.17/-0.58` |
| `toxic` (303) | `ASQuoter` | `-11.58` | `-0.1756` | `12.10` | `1.85` | `34.3%` | `+0.10/-1.02/-1.18` |
| `toxic` (303) | `NaiveMM` | `-40.66` | `-0.1377` | `42.08` | `11.33` | `62.9%` | `+0.07/-0.69/-1.13` |

Measured: `29` pytest tests in `1.10s`; `65.5kâ€“68.0k` events/sec; latency `p50 â‰ˆ 16â€“18 us`, `p99 â‰ˆ 48â€“61 us`; max accounting error `<= 1.33e-14`.

## 6. Opt-In Historical Replay
`TickConverter` maps price strings via `Decimal` and `ROUND_HALF_UP`, rejecting floats. `ReplayAdapter` replays `L1`/`L2`/`TRADE` CSV events using `ts_ns` deltas, pulls quotes and halts on L2 sequence gaps, and models passive fills behind displayed size with `queue_haircut` in `[0, 1]`.

## 7. 10x Scaling Bottlenecks & Remediation
At 10x scale, bottlenecks are Python `Order` allocations, `dict[int, deque]` lookups, and per-step callbacks. Keeping `AgentProtocol`, remediation uses NumPy structured arrays/ring buffers for book levels, batched risk checks, and a Rust FIFO core behind `OrderIntent`.

## 8. AI Assistance Audit Log
AI tooling (Cursor / Grok and Antigravity) assisted implementation and testing. Bugs caught and fixed: (1) `(bid+ask)//2` caused a `-0.5` tick downward drift in `NaiveMM`; (2) unbounded `(dm^2)/dt` variance triggered spread blowups; (3) large `eta_hawkes` chased buy sweeps until bounded with anti-sweep guards; (4) `O(N^2)` order scanning fixed via an `O(1)` live-ID index.
