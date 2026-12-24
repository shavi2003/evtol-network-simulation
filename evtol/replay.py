"""Export a self-contained flight replay that also works on a local filesystem."""
from dataclasses import asdict, replace
import json
from pathlib import Path

from .engine import simulate
from .metrics import measure
from .study import CASES


def serialise(name, day):
    c = day.config
    return {
        "name": name, "fleet": c.fleet, "stands": c.stands,
        "chargers": c.chargers, "interval": c.interval,
        "summary": asdict(measure(day)), "queue": day.backlog,
        "flights": [[f.aircraft + 1, f.origin, f.dest, f.load, f.assigned,
                     f.departed, f.landed, f.completed] for f in day.flights],
        "charges": [[port, start, end] for _, port, start, end in day.charges],
        "completed": sorted(p.completed for p in day.people if p.completed is not None),
    }


def render(path, seed=42, demand=36):
    days = [serialise(name, simulate(replace(cfg, demand=demand), seed))
            for name, cfg in CASES.items()]
    data = dict(days=days, seed=seed, demand=demand)
    template = Path(__file__).with_name("replay.html").read_text(encoding="utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(template.replace("__REPLAY_DATA__", json.dumps(data, separators=(",", ":"))),
                    encoding="utf-8")
