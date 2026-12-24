"""Separate, two-charger experiment with non-preemptive priority rules."""
from dataclasses import dataclass
from random import Random
from statistics import fmean

from .stats import quantile

POLICIES = ("fcfs", "lowest_soc", "shortest", "lowest_soc_safe", "shortest_safe")


def charge_minutes(soc):
    """100 kWh pack, 120 kW to 80%, linear taper to 60 kW at the 90% target."""
    if not 0 <= soc <= 0.9:
        raise ValueError("SoC must be a fraction from 0 to 0.9.")
    minutes = 0.0
    while soc < 0.9:
        end = min(soc + 0.01, 0.9)
        mid = (soc + end) / 2
        kw = 120 * (1 - 5 * max(0, mid - 0.8))
        minutes += (end - soc) * 100 * 60 / kw
        soc = end
    return minutes


@dataclass(frozen=True)
class Request:
    time: float
    soc: float
    duration: float


# Uniform initial SoC on [0.25, 0.60]. Below 80% the time is linear in SoC.
MEAN_MINUTES = charge_minutes(0.425)


def requests(load, seed, duration=960):
    if load <= 0:
        raise ValueError("Offered load must be positive.")
    rng = Random(seed)
    now = 0.0
    while True:
        now += rng.expovariate(2 * load / MEAN_MINUTES)
        if now >= duration:
            return
        soc = rng.uniform(0.25, 0.60)
        yield Request(now, soc, charge_minutes(soc))


def priority(job, policy, now):
    if policy.endswith("_safe") and now - job.time >= 20:
        return 0, job.time, 0
    if policy.startswith("lowest_soc"):
        return 1, job.soc, job.time
    if policy.startswith("shortest"):
        return 1, job.duration, job.time
    return 1, job.time, 0


def serve(jobs, policy):
    """Drain all arrivals. Return (request, service start) pairs in dispatch order."""
    if policy not in POLICIES:
        raise ValueError(f"Unknown policy {policy}")
    jobs = sorted(jobs, key=lambda j: j.time)
    free = [0.0, 0.0]
    waiting = []
    i = 0
    while i < len(jobs) or waiting:
        slot = 0 if free[0] <= free[1] else 1
        now = free[slot] if waiting else max(free[slot], jobs[i].time)
        while i < len(jobs) and jobs[i].time <= now:
            waiting.append(jobs[i])
            i += 1
        chosen = min(waiting, key=lambda j: priority(j, policy, now))
        waiting.remove(chosen)
        free[slot] = now + chosen.duration
        yield chosen, now


def compare(load, seed):
    jobs = list(requests(load, seed))
    for policy in POLICIES:
        waits = [start - job.time for job, start in serve(jobs, policy)]
        yield dict(load=load, seed=seed, policy=policy, requests=len(waits),
                   mean_min=fmean(waits), p95_min=quantile(waits, 0.95))
