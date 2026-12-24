"""Isolated M/M/1/K benchmark without reservations, retries or flight schedules."""
from math import exp, log
from random import Random

from .model import Pad


def theory(load: float, k: int, mu: float = 1):
    if load <= 0 or mu <= 0 or k < 1:
        raise ValueError("Offered load, capacity and service rate must be positive.")
    # Shift log weights so rho=1 is regular and large loads do not overflow.
    weights = [exp(i * log(load) - max(0.0, k * log(load))) for i in range(k + 1)]
    total = sum(weights)
    probabilities = [w / total for w in weights]
    waiting = sum((i - 1) * probabilities[i] for i in range(2, k + 1))
    admitted = mu * sum(probabilities[1:])
    return probabilities[-1], waiting / admitted


def sample(load, k, seed, mu=1, duration=12_000, warmup=1_200):
    """Measure blocking and wait among arrivals offered in [warmup, duration)."""
    if not 0 <= warmup < duration or min(load, k, mu) <= 0:
        raise ValueError("Check warmup, horizon, load, capacity and rate.")
    rng = Random(seed)
    pad = Pad(k)
    now = delay = 0.0
    offers = blocked = 0
    while True:
        now += rng.expovariate(load * mu)
        if now >= duration:
            break
        observed = now >= warmup
        offers += observed
        if pad.space(now) == 0:
            blocked += observed
            continue
        pad.reserve(now)
        start, _ = pad.enter(now, rng.expovariate(mu))
        if observed:
            delay += start - now
    if offers == blocked:
        raise ValueError("No admitted requests measured. Increase the horizon.")
    return blocked / offers, delay / (offers - blocked)
