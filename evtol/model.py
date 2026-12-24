"""Inputs, records and resource accounting for a four-vertiport network.

Times are minutes from opening, energies are kWh and powers are kW.
"""
from collections import deque
from dataclasses import dataclass
from functools import cached_property
from math import exp, factorial, isfinite
from random import Random

PORTS = "ABCD"
# Send the first four services round a ring, then change the offset.
ROUTES = tuple((a, (a + step) % 4) for step in (1, 2, 3) for a in range(4))


def holding_minutes(k: int, mean: float) -> float:
    """99th percentile of the sum of K-1 exponential service times."""
    if k == 1:
        return 0.0
    low, high = 0.0, 10.0 * k
    for _ in range(60):
        x = (low + high) / 2
        survival = exp(-x) * sum(x**j / factorial(j) for j in range(k - 1))
        if survival > 0.01:
            low = x
        else:
            high = x
    return mean * high


@dataclass(frozen=True)
class Scenario:
    fleet: int = 8
    stands: int = 4           # per port
    chargers: tuple[int, ...] = (2, 0, 1, 0)
    demand: float = 36.0      # passengers per hour, network-wide
    interval: float = 30.0    # per directed route
    headway: float = 3.0
    demand_minutes: int = 600
    horizon: int = 720
    seats: int = 4
    pad_capacity: int = 4     # includes the one aircraft in service
    service_mean: float = 1.0
    taxi: float = 1.0
    boarding: float = 1.0
    unloading: float = 1.0
    distance: float = 30.0
    speed: float = 200.0
    leg_kwh: float = 20.0
    charger_kw: float = 120.0
    hold_kw: float = 30.0
    target: float = 90.0
    trigger: float = 60.0
    reserve: float = 15.0

    def __post_init__(self):
        counts = (self.fleet, self.stands, self.seats, self.pad_capacity,
                  self.demand_minutes, self.horizon)
        if not all(type(n) is int and n > 0 for n in counts):
            raise ValueError("Counts and observation times must be positive integers.")
        if self.fleet > 4 * self.stands or self.demand_minutes > self.horizon:
            raise ValueError("Fleet exceeds stand capacity or arrivals exceed horizon.")
        if (len(self.chargers) != 4 or not any(self.chargers) or
                any(type(c) is not int or not 0 <= c <= self.stands for c in self.chargers)):
            raise ValueError("Supply four valid charger counts and at least one charger.")
        positive = (self.interval, self.service_mean, self.distance, self.speed,
                    self.leg_kwh, self.charger_kw)
        nonnegative = (self.demand, self.headway, self.taxi, self.boarding,
                       self.unloading, self.hold_kw)
        if (not all(isfinite(x) and x > 0 for x in positive) or
                not all(isfinite(x) and x >= 0 for x in nonnegative)):
            raise ValueError("Invalid times, power, distance or demand.")
        if not 0 <= self.reserve < self.trigger <= self.target <= 100:
            raise ValueError("Require reserve < trigger <= target on a 100 kWh pack.")
        if self.pad_capacity > 64:
            raise ValueError("The Erlang calculation supports 1 to 64 pad places.")

    @cached_property
    def leg_budget(self) -> float:
        hold = holding_minutes(self.pad_capacity, self.service_mean)
        return 1.1 * self.leg_kwh + hold * self.hold_kw / 60

    def required(self, destination: int) -> float:
        """Keep an escape leg in reserve if the destination has no charger."""
        legs = 1 if self.chargers[destination] else 2
        return self.reserve + legs * self.leg_budget

    @property
    def cruise(self) -> float:
        return 60 * self.distance / self.speed


@dataclass
class Passenger:
    arrival: float
    origin: int
    dest: int
    boarded: float | None = None
    departed: float | None = None
    completed: float | None = None


@dataclass
class Aircraft:
    id: int
    port: int
    energy: float
    state: str = "idle"


@dataclass
class Flight:
    aircraft: int
    origin: int
    dest: int
    load: int
    assigned: float
    departed: float | None = None
    landed: float | None = None
    completed: float | None = None


@dataclass(frozen=True)
class Service:
    due: float
    origin: int
    dest: int
    preferred: int


class Pad:
    """One FCFS server. Future commitments use capacity but have no queue rank."""

    def __init__(self, capacity: int):
        self.capacity = capacity
        self.reserved = 0
        self.finishes = deque()
        self.peak = 0

    def space(self, now: float) -> int:
        while self.finishes and self.finishes[0] <= now:
            self.finishes.popleft()
        return self.capacity - len(self.finishes) - self.reserved

    def reserve(self, now: float):
        if self.space(now) < 1:
            raise ValueError("No pad permission available")
        self.reserved += 1
        self.peak = max(self.peak, self.reserved + len(self.finishes))

    def enter(self, now: float, duration: float, release_after: float = 0.0):
        if not self.reserved:
            raise ValueError("Missing pad permission")
        self.reserved -= 1
        start = max(now, self.finishes[-1]) if self.finishes else now
        finish = max(start + duration, release_after)
        self.finishes.append(finish)
        return start, finish


def journeys(cfg: Scenario, seed: int):
    """A marked Poisson process is equivalent to 12 independent route streams."""
    rng = Random(seed)
    now = 0.0
    while cfg.demand:
        now += rng.expovariate(cfg.demand / 60)
        if now >= cfg.demand_minutes:
            break
        yield Passenger(now, *rng.choice(ROUTES))
