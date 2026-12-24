# eVTOL network simulation

How much does an extra charger reduce the time passengers spend waiting for an air taxi? This Python model follows individual aircraft and passengers across four vertiports. It keeps the same passenger requests when comparing different fleets, timetables and charger layouts.

![Reference flight replay and mean waiting times across 80 matched days. The reference averages 40.6 minutes. With 14 aircraft, the one-charger and two-charger layouts average 23.7 and 14.0 minutes.](docs/overview.svg)

**Explore a day** · Download the repository and open [docs/index.html](docs/index.html) in your browser. Press play, drag the clock or switch layouts at the same minute. The replay works offline and includes all three runs. GitHub's file viewer shows the HTML source.

**Study context** · Independent implementation of the methods in Shavarsh Melikyan’s University of Bristol MDM3 report on the NATS eVTOL project. The [team repository](https://github.com/TomT2006/MDM3---NATS-project) is credited in the report. All results below come from new simulations. [Model assumptions and differences from the report](docs/methods.md).

## What changed with more charging capacity?

With 14 aircraft and five stands per port, a second charger at each port cut mean time to take-off by **9.7 minutes** across 80 matched days. The fleet used an extra **851 kWh per day** on average after accounting for the energy left in its batteries.

| Layout | Aircraft | Stands per port | Route interval | Mean wait | Off within 60 min | 95% interval for timely departure |
|---|---:|---:|---:|---:|---:|---:|
| Reference, 2 / 0 / 1 / 0 chargers | 8 | 4 | 30 min | 40.6 min | 81.18% | 80.17–82.18% |
| One charger per port | 14 | 5 | 15 min | 23.7 min | 94.51% | 93.78–95.23% |
| Two chargers per port | 14 | 5 | 15 min | 14.0 min | 99.99% | 99.97–100.00% |

Only the last two rows isolate charging capacity. Both serve the same demand with the same number of aircraft, stands and scheduled departures. These are synthetic results. The one-charger case falls below the 95% target here, whereas the original report recorded 96.51% timely departures for that design.

[All five layouts](examples/confirmation.csv) · [Matched days](examples/paired_days.csv) · [Charging policy results](examples/policies.csv) · [Demand experiments](examples/demand.csv)

## Run locally

Use Python 3.10 or newer from the folder containing this README. The model, statistics and command line use the standard library. On systems where the interpreter is called `python3`, use that in place of `python`.

```bash
# Generate a three-layout replay at a higher demand level
python -m evtol replay --demand 48 --seed 42

# Export one day, including passenger, flight, charge and backlog records
python -m evtol day --fleet 14 --stands 5 --chargers 1 1 1 1 --interval 15

# Run the tests
python -m unittest discover -s tests -v

# Rebuild the statistical tables. Allow several minutes.
python -m evtol study
```

By default, new files go to `results/`. Pass `--out my-run` after any subcommand to change the folder. Open `results/index.html` after generating a replay. The [example tables](examples/) are kept separately so you can compare runs.

## Use the model in Python

```python
from dataclasses import replace
from evtol import Scenario, simulate
from evtol.metrics import measure, paired_appraisal

one = Scenario(fleet=14, stands=5, chargers=(1, 1, 1, 1), interval=15)
two = replace(one, chargers=(2, 2, 2, 2))

a = simulate(one, seed=42)
b = simulate(two, seed=42)
print(measure(a))
print(paired_appraisal(a, b))
```

## Inside the model

| Question | Implementation |
|---|---|
| Which aircraft can depart? | [Event loop and dispatch](evtol/engine.py) reserve both pads, check battery range and commit a destination stand. |
| Does a finite pad queue behave as expected? | [Queue benchmark](evtol/queueing.py) compares simulated waiting and blocking with the exact M/M/1/K distribution. |
| Which aircraft should charge first? | [Charging experiment](evtol/charging.py) replays the same requests under five policies, with an optional 20-minute priority rule. |
| What happens to unfinished trips? | [Passenger metrics](evtol/metrics.py) include waiting up to closing and distinguish boarding, departure and completion. |
| How stable are the results? | [Experiments](evtol/study.py) and [intervals](evtol/stats.py) use independent days, matched comparisons and whole-day resampling. |

The [methods guide](docs/methods.md) lists the seeds, units, experiment sizes, source attribution and limits of the analysis. This is an academic simulation with synthetic demand. It has no operational role at NATS.
