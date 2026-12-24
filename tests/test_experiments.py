import unittest
from math import log
from pathlib import Path
from tempfile import TemporaryDirectory

from evtol.charging import Request, charge_minutes, compare, priority, serve
from evtol.metrics import benefit
from evtol.queueing import sample, theory
from evtol.replay import render
from evtol.stats import binomial, bootstrap, quantile, student


class Experiments(unittest.TestCase):
    def test_mm1k(self):
        blocking, wait = theory(1, 4)
        self.assertAlmostEqual(blocking, 0.2)
        self.assertAlmostEqual(wait, 1.5)
        for load in (0.2, 1, 1.6):
            blocking, wait = theory(load, 1)
            self.assertAlmostEqual(blocking, load/(1+load))
            self.assertEqual(wait, 0)

    def test_queue_matches_theory(self):
        estimated = sample(1, 4, 42, duration=50_000)
        self.assertAlmostEqual(estimated[0], .2, delta=.012)
        self.assertAlmostEqual(estimated[1], 1.5, delta=.06)

    def test_taper(self):
        self.assertEqual(charge_minutes(.9), 0)
        self.assertAlmostEqual(charge_minutes(.8), 10*log(2), delta=.01)
        self.assertAlmostEqual(charge_minutes(.6) - charge_minutes(.8), 10)
        self.assertGreater(charge_minutes(.25), charge_minutes(.6))

    def test_guard(self):
        long = Request(0, .25, 35)
        short = Request(19, .6, 17)
        self.assertLess(priority(short, "shortest_safe", 19), priority(long, "shortest_safe", 19))
        self.assertLess(priority(long, "shortest_safe", 20), priority(short, "shortest_safe", 20))

    def test_non_preemptive(self):
        jobs = [Request(0, .4, 30), Request(0, .4, 30),
                Request(1, .3, 33), Request(11, .6, 17)]
        regular = list(serve(jobs, "shortest"))
        guarded = list(serve(jobs, "shortest_safe"))
        self.assertEqual(regular[2], (jobs[-1], 30))
        self.assertEqual(guarded[2], (jobs[2], 30))
        self.assertEqual(len(regular), 4)

    def test_matching(self):
        rows = list(compare(.85, 57))
        self.assertEqual(len(rows), 5)
        self.assertEqual(len({r["requests"] for r in rows}), 1)
        self.assertEqual(rows, list(compare(.85, 57)))

    def test_statistics(self):
        self.assertEqual(quantile([10, 0], .95), 9.5)
        self.assertEqual(bootstrap([5]*5, draws=200), (5, 5))
        self.assertEqual(student([7]*6), (7, 7))
        self.assertEqual(binomial(0, 10)[0], 0)
        self.assertEqual(binomial(10, 10)[1], 1)
        lo, hi = binomial(12, 1000)
        self.assertAlmostEqual(lo, 0.006216, places=6)
        self.assertAlmostEqual(hi, 0.020868, places=6)

    def test_report_arithmetic_rounded_inputs(self):
        self.assertAlmostEqual(benefit(31.14, 2.58, 544.34), 383.59, delta=.12)
        self.assertAlmostEqual(benefit(31.14, 2.58, 544.34, "commuting"), 940.33, delta=.25)
        self.assertAlmostEqual(benefit(0, 0, 100), -15.413)

    def test_standalone_replay(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "index.html"
            render(path, 42, 36)
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("__REPLAY_DATA__", text)
            self.assertNotIn("<script src", text)
            self.assertEqual(text.count('"summary":'), 3)
