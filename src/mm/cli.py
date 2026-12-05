"""Command-line interface for the synthetic tournament and opt-in historical replay."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence

from mm.replay import ReplayAdapter, load_replay_csv
from mm.scenarios import run_all_scenarios, run_scenario
from mm.ticks import TickConverter


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mm",
        description="Yubi Problem 3 adversarial market-making simulation and replay.",
    )
    parser.add_argument(
        "--scenario",
        choices=("all", "calm", "jump", "toxic"),
        default="all",
        help="Synthetic scenario to run (default: all).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Optional RNG seed override (for single-scenario runs).",
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=None,
        help="Optional number of steps override.",
    )
    parser.add_argument(
        "--delay-steps",
        type=int,
        default=0,
        help="Order/cancel activation delay in steps (default: 0).",
    )
    parser.add_argument(
        "--q-max",
        type=int,
        default=20,
        help="Hard inventory limit Q_max (default: 20).",
    )
    parser.add_argument(
        "--replay",
        type=str,
        default=None,
        help="Opt-in path to normalized L1/L2/TRADE historical CSV.",
    )
    parser.add_argument(
        "--tick-size",
        type=str,
        default="0.01",
        help="Decimal tick size string for historical replay (default: 0.01).",
    )
    parser.add_argument(
        "--queue-haircut",
        type=float,
        default=1.0,
        help="Fraction in [0, 1] of remaining print size allowed to fill passive orders in replay.",
    )
    parser.add_argument(
        "--ui",
        action="store_true",
        help="Launch the opt-in local web dashboard instead of running headless CLI.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Port for --ui dashboard (default: 8765).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Interface for --ui (default: 127.0.0.1; use 0.0.0.0 in a container).",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not open a browser automatically (useful in a container).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.ui:
        from mm.ui import serve

        return serve(host=args.host, port=args.port, open_browser=not args.no_browser)

    if args.replay is not None:
        converter = TickConverter(args.tick_size)
        events = load_replay_csv(args.replay, converter=converter)
        adapter = ReplayAdapter(
            delay_steps=args.delay_steps,
            queue_haircut=args.queue_haircut,
            tick_value=float(converter.tick_size),
            q_max=args.q_max,
        )
        report = adapter.run(events)
        print(json.dumps(report, indent=2))
        return 0

    if args.scenario == "all":
        report = run_all_scenarios(
            delay_steps=args.delay_steps,
            n_steps=args.steps,
        )
    else:
        report = run_scenario(
            name=args.scenario,
            seed=args.seed,
            delay_steps=args.delay_steps,
            n_steps=args.steps,
            q_max=args.q_max,
        )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
