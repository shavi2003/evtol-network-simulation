"""Command line entry points. Run python -m evtol --help from the repository root."""
import argparse
from dataclasses import asdict, fields
import json
from pathlib import Path

from .engine import simulate
from .metrics import measure
from .model import Scenario, Flight, Passenger
from .replay import render
from .study import study, write


def main():
    parser = argparse.ArgumentParser(description="eVTOL network and charging experiments")
    modes = parser.add_subparsers(dest="mode")
    for name, help_text in [("replay", "Compare three layouts in a standalone HTML file"),
                            ("day", "Simulate one configurable day and export CSV files"),
                            ("study", "Repeat the full statistical study (several minutes)")]:
        cmd = modes.add_parser(name, help=help_text)
        cmd.add_argument("--out", type=Path, default=Path("results"))
        if name == "study":
            continue
        cmd.add_argument("--seed", type=int, default=42)
        cmd.add_argument("--demand", type=float, default=36, help="Network passengers per hour")
        if name == "day":
            cmd.add_argument("--fleet", type=int, default=8)
            cmd.add_argument("--stands", type=int, default=4, help="Stands per port")
            cmd.add_argument("--chargers", type=int, nargs=4, default=(2, 0, 1, 0),
                             metavar=("A", "B", "C", "D"))
            cmd.add_argument("--interval", type=float, default=30)
            cmd.add_argument("--headway", type=float, default=3)
    args = parser.parse_args()
    if args.mode is None:
        args = parser.parse_args(["replay"])
    out = args.out
    if args.mode == "study":
        study(out)
        print(f"Study outputs in {out}")
        return
    try:
        if args.mode == "replay":
            render(out / "index.html", args.seed, args.demand)
            print(f"Open {(out / 'index.html').resolve()}")
            return
        cfg = Scenario(fleet=args.fleet, stands=args.stands, chargers=tuple(args.chargers),
                       interval=args.interval, demand=args.demand, headway=args.headway)
        day = simulate(cfg, args.seed)
    except ValueError as error:
        parser.error(str(error))
    summary = dict(seed=args.seed, scenario=asdict(cfg), outcome=asdict(measure(day)))
    out.mkdir(parents=True, exist_ok=True)
    text = json.dumps(summary, indent=2)
    (out / "day.json").write_text(text + "\n", encoding="utf-8")
    write(out / "passengers.csv", map(asdict, day.people), [f.name for f in fields(Passenger)])
    write(out / "flights.csv", map(asdict, day.flights), [f.name for f in fields(Flight)])
    write(out / "backlog.csv", (dict(minute=t, awaiting_departure=n)
                                for t, n in enumerate(day.backlog)))
    write(out / "charges.csv", (dict(aircraft=a, port=p, start=s, scheduled_end=e)
                                for a, p, s, e in day.charges),
          ["aircraft", "port", "start", "scheduled_end"])
    print(text)


if __name__ == "__main__":
    main()
