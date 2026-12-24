"""Independent repeated-day experiments. All reported intervals are pointwise."""
import csv
from dataclasses import asdict, replace
from itertools import product
from pathlib import Path
from statistics import fmean, median

from . import charging, queueing
from .engine import simulate
from .metrics import WEIGHTS, first_overload, measure, paired_appraisal, score
from .model import Scenario
from .stats import binomial, bootstrap, student

BASE = Scenario()
ONE = Scenario(fleet=14, stands=5, interval=15, chargers=(1,) * 4)
TWO = replace(ONE, chargers=(2,) * 4)
CASES = {"Reference": BASE, "One charger": ONE, "Two chargers": TWO}
FINALISTS = dict(CASES, fleet16=replace(ONE, fleet=16),
                 fleet16_six=replace(ONE, fleet=16, stands=6))
RATES = (12, 24, 36, 48, 60, 72, 96, 120)
RULES = {"reference": (64, 30, 16), "threshold32": (32, 30, 16),
         "threshold96": (96, 30, 16), "duration15": (64, 15, 16),
         "duration60": (64, 60, 16), "growth0": (64, 30, 0), "growth32": (64, 30, 32)}


def write(path, rows, columns=()):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = iter(rows)
    first = next(rows, None)
    with path.open("w", newline="", encoding="utf-8") as file:
        fields = list(first) if first is not None else columns
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        if first is not None:
            writer.writerow(first)
            writer.writerows(rows)


def candidates():
    for fleet, stands, plugs, interval in product(
            (8, 10, 12), (2, 3, 4), (BASE.chargers, ONE.chargers), (15, 30)):
        if 4 * stands >= fleet:
            yield "initial", Scenario(fleet, stands, plugs, interval=interval)
    for fleet, stands, count in product((14, 16), (5, 6), (1, 2)):
        yield "expanded", Scenario(fleet, stands, (count,) * 4, interval=15)


def summarise(cfg, runs, confirm=False):
    wait = fmean(r.wait_min for r in runs)
    row = dict(fleet=cfg.fleet, stands_per_port=cfg.stands,
               chargers="-".join(map(str, cfg.chargers)), interval_min=cfg.interval,
               runs=len(runs), mean_wait_min=wait, stops=sum(r.safety_stops for r in runs))
    eligible = row["stops"] == 0
    for key in ("timely_rate", "completion_rate"):
        values = [getattr(r, key) for r in runs]
        row[key] = fmean(values)
        if confirm:
            row[key + "_lo"], row[key + "_hi"] = bootstrap(values)
            eligible &= row[key + "_lo"] >= 0.95
        else:
            eligible &= row[key] >= 0.95
    row["eligible"] = eligible
    for name, weights in WEIGHTS.items():
        row["J_" + name] = score(cfg, wait, weights)
    return row


def designs(out):
    screening = []
    for stage, cfg in candidates():
        start = 1000 if stage == "initial" else 2000
        runs = [measure(simulate(cfg, start + i)) for i in range(12)]
        screening.append(dict(stage=stage, **summarise(cfg, runs)))
    write(out / "screening.csv", screening)
    cohorts = {name: [] for name in FINALISTS}
    pairs, records = [], []
    for seed in range(3000, 3080):
        days = {name: simulate(cfg, seed) for name, cfg in FINALISTS.items()}
        for name, day in days.items():
            result = measure(day)
            cohorts[name].append(result)
            records.append(dict(case=name, seed=seed, **asdict(result)))
        pairs.append(dict(seed=seed, **paired_appraisal(days["One charger"], days["Two chargers"])))
    write(out / "confirmation_runs.csv", records)
    write(out / "confirmation.csv",
          (dict(case=name, **summarise(cfg, cohorts[name], True))
           for name, cfg in FINALISTS.items()))
    write(out / "paired_days.csv", pairs)
    values = []
    for field in pairs[0]:
        if field == "seed":
            continue
        differences = [p[field] for p in pairs]
        lo, hi = bootstrap(differences, draws=5000)
        values.append(dict(metric=field, mean=fmean(differences), lo=lo, hi=hi))
    write(out / "appraisal.csv", values)


def demand(out):
    summary, records, sensitivity = [], [], []
    for phase, rates, n, start in [("pilot", RATES, 30, 4000),
                                   ("confirmation", (36, 48, 120), 1000, 5000),
                                   ("continuous", (36, 48, 120), 100, 6000)]:
        for rate in rates:
            print(f"{phase} | {rate}/h | {n} days", flush=True)
            cfg = replace(BASE, demand=rate)
            if phase == "continuous":
                cfg = replace(cfg, horizon=1440, demand_minutes=1440)
            results, queues = [], []
            for seed in range(start, start + n):
                day = simulate(cfg, seed)
                r = measure(day)
                results.append(r)
                queues.append(day.backlog)
                records.append(dict(phase=phase, rate=rate, seed=seed,
                                    backlog_12h=day.backlog[720], backlog_end=day.backlog[-1],
                                    **asdict(r)))
            events = [r.overload_min for r in results if r.overload_min is not None]
            waits = [r.wait_min for r in results]
            lo, hi = binomial(len(events), n)
            wlo, whi = bootstrap(waits, draws=5000)
            summary.append(dict(phase=phase, rate=rate, runs=n, overload=len(events)/n,
                                overload_lo=lo, overload_hi=hi,
                                event_median_min=median(events) if events else None,
                                mean_wait_min=fmean(waits), wait_lo=wlo, wait_hi=whi,
                                timely_rate=fmean(r.timely_rate for r in results),
                                completion_rate=fmean(r.completion_rate for r in results),
                                backlog_12h=fmean(q[720] for q in queues),
                                backlog_end=fmean(q[-1] for q in queues)))
            if phase == "confirmation":
                for rule, settings in RULES.items():
                    count = sum(first_overload(q, cfg.demand_minutes, *settings) is not None
                                for q in queues)
                    sensitivity.append(dict(rate=rate, rule=rule, overload=count/n))
    write(out / "demand.csv", summary)
    write(out / "demand_runs.csv", records)
    write(out / "sensitivity.csv", sensitivity)


def facilities(out):
    samples, policies = [], []
    for load in (0.65, 0.85, 1.05):
        matched = [list(charging.compare(load, seed)) for seed in range(7000, 7024)]
        samples.extend(row for day in matched for row in day)
        for group in zip(*matched):
            changes = [item["mean_min"] - day[0]["mean_min"]
                       for item, day in zip(group, matched)]
            lo, hi = student(changes)
            policies.append(dict(load=load, policy=group[0]["policy"],
                                 mean_min=fmean(r["mean_min"] for r in group),
                                 mean_p95_min=fmean(r["p95_min"] for r in group),
                                 delta_fcfs=fmean(changes), delta_lo=lo, delta_hi=hi))
    write(out / "policies.csv", policies)
    write(out / "policy_runs.csv", samples)
    verification = []
    for k, i in product((1, 4, 8), range(1, 9)):
        rho = i / 5
        pred_block, pred_wait = queueing.theory(rho, k)
        blocking, waits = zip(*(queueing.sample(rho, k, 8000 + 100*k + 10*i + j)
                               for j in range(6)))
        blo, bhi = student(blocking)
        wlo, whi = student(waits)
        verification.append(dict(k=k, load=rho, exact_block=pred_block, block=fmean(blocking),
                                 block_lo=blo, block_hi=bhi, exact_wait=pred_wait,
                                 wait_min=fmean(waits), wait_lo=wlo, wait_hi=whi))
    write(out / "pad.csv", verification)
    fleet_rows = []
    for fleet in range(2, 9):
        runs = [measure(simulate(replace(BASE, fleet=fleet), s)) for s in range(9000, 9005)]
        row = {"fleet": fleet}
        for name in ("completion_rate", "timely_rate"):
            values = [getattr(r, name) for r in runs]
            row[name] = fmean(values)
            row[name + "_lo"], row[name + "_hi"] = student(values)
        fleet_rows.append(row)
    write(out / "fleet.csv", fleet_rows)


def study(out):
    print("Checking pad, charging and fleet experiments", flush=True)
    facilities(out)
    print("Screening 36 layouts and evaluating the five report designs", flush=True)
    designs(out)
    demand(out)
