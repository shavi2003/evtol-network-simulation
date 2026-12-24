"""Passenger outcomes, service constraints and paired economic appraisal."""
from dataclasses import dataclass
from math import isfinite

from .engine import Day
from .model import Scenario

VALUES = {"other": 7.207, "commuting": 15.791}
ELECTRICITY = 0.15413  # GBP per kWh, report Appendix C, 2023 prices
WEIGHTS = {"balanced": (1, 1, 1, 1), "passenger": (4, 1, 1, 1),
           "fleet": (1, 4, 1, 1), "infrastructure": (1, 1, 2, 2)}


def first_overload(backlog, demand_minutes, threshold=64, duration=30, growth=16):
    """Require a full elapsed duration and a full hour of growth history."""
    since = None
    for minute, value in enumerate(backlog):
        if minute > demand_minutes:
            break
        if value < threshold:
            since = None
            continue
        if since is None:
            since = minute
        if (minute >= 60 and minute - since >= duration
                and value - backlog[minute - 60] >= growth):
            return minute
    return None


@dataclass(frozen=True)
class Outcome:
    arrivals: int
    departed: int
    completed: int
    timely: int
    wait_min: float | None
    completion_rate: float | None
    timely_rate: float | None
    overload_min: int | None
    flights: int
    empty_flights: int
    preboard_hours: float
    onboard_hours: float
    equivalent_kwh: float
    safety_stops: int


def measure(day: Day) -> Outcome:
    h = day.config.horizon
    n = len(day.people)
    wait = before = onboard = 0.0
    departed = completed = timely = 0
    for p in day.people:
        board = p.boarded if p.boarded is not None else h
        end = p.completed if p.completed is not None else h
        departure = p.departed if p.departed is not None else h
        wait += departure - p.arrival
        before += board - p.arrival
        onboard += end - board
        departed += p.departed is not None
        completed += p.completed is not None
        timely += p.departed is not None and p.departed - p.arrival <= 60
    flights = [f for f in day.flights if f.departed is not None]
    return Outcome(n, departed, completed, timely, wait / n if n else None,
                   completed / n if n else None, timely / n if n else None,
                   first_overload(day.backlog, day.config.demand_minutes),
                   len(flights), sum(f.load == 0 for f in flights),
                   before / 60, onboard / 60, day.equivalent_kwh, day.safety_stops)


def score(cfg: Scenario, wait_min: float, weights=WEIGHTS["balanced"]):
    """Operational score J, equation 6. Screen for service before ranking."""
    if (len(weights) != 4 or any(w < 0 or not isfinite(w) for w in weights)
            or sum(weights) == 0):
        raise ValueError("Supply four nonnegative weights with positive sum.")
    terms = (wait_min / 60, cfg.fleet / 8, 4 * cfg.stands / 16, sum(cfg.chargers) / 3)
    return sum(v * w for v, w in zip(terms, weights)) / sum(weights)


def benefit(saved_before, saved_onboard, extra_kwh, purpose="other", multiplier=2):
    """Value of time saved less electricity cost per simulated day, equation 7."""
    hours = multiplier * saved_before + saved_onboard
    return VALUES[purpose] * hours - ELECTRICITY * extra_kwh


def paired_appraisal(one: Day, two: Day):
    """Compare matched requests. Reject an accidental comparison of different days."""
    def requests(day):
        return [(p.arrival, p.origin, p.dest) for p in day.people]

    if one.config.horizon != two.config.horizon or requests(one) != requests(two):
        raise ValueError("Match journey requests and observation horizons first.")
    a, b = measure(one), measure(two)
    before = a.preboard_hours - b.preboard_hours
    onboard = a.onboard_hours - b.onboard_hours
    energy = b.equivalent_kwh - a.equivalent_kwh
    return dict(saved_preboard_h=before, saved_onboard_h=onboard, extra_kwh=energy,
                extra_unfinished=a.completed - b.completed,
                other_gbp=benefit(before, onboard, energy),
                commuting_gbp=benefit(before, onboard, energy, "commuting"),
                other_equal_weight_gbp=benefit(before, onboard, energy, multiplier=1))
