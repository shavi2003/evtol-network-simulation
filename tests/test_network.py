import unittest
from collections import defaultdict
from dataclasses import replace

from evtol import Scenario, simulate
from evtol.engine import Network
from evtol.metrics import first_overload, measure, paired_appraisal, score
from evtol.model import ROUTES, Pad, Passenger, Service, holding_minutes
from evtol.study import BASE, ONE, TWO, candidates, summarise


class ResourceTests(unittest.TestCase):
    def test_inputs(self):
        for kwargs in ({"fleet": 17}, {"stands": 0}, {"chargers": (0,)*4},
                       {"chargers": (5, 0, 0, 0)}, {"horizon": 599},
                       {"interval": -1}, {"demand": float("nan")}, {"seats": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                Scenario(**kwargs)

    def test_geometry(self):
        self.assertEqual(len(set(ROUTES)), 12)
        self.assertTrue(all(a != b for a, b in ROUTES))
        self.assertEqual(BASE.cruise, 9)
        self.assertEqual(Network(ONE, 0).stands, [4, 4, 3, 3])

    def test_erlang_and_escape(self):
        self.assertEqual(holding_minutes(1, 1), 0)
        self.assertAlmostEqual(holding_minutes(4, 1), 8.406, places=3)
        self.assertAlmostEqual(BASE.required(0), 41.20, places=2)
        self.assertAlmostEqual(BASE.required(1), 67.41, places=2)

    def test_pad_fcfs_and_finite_permissions(self):
        pad = Pad(2)
        pad.reserve(0)
        pad.reserve(0)
        with self.assertRaises(ValueError):
            pad.reserve(1)
        self.assertEqual(pad.enter(1, 5), (1, 6))
        self.assertEqual(pad.enter(2, 3), (6, 9))
        self.assertEqual(pad.space(6), 1)
        self.assertEqual(pad.space(9), 2)
        with self.assertRaises(ValueError):
            pad.enter(10, 1)

    def test_atomic_swap(self):
        cfg = replace(BASE, fleet=16)
        n = Network(cfg, 123)
        for a, b in ((0, 1), (1, 0)):
            n.join(Passenger(0, a, b))
            n.offer(Service(0, a, b, a))
        n.dispatch()
        self.assertEqual(n.stands, [4]*4)
        self.assertEqual([f.load for f in n.flights], [1, 1])
        self.assertFalse(n.pending)
        self.assertEqual([p.reserved for p in n.pads], [2, 2, 0, 0])

    def test_missing_service_preserves_passenger(self):
        n = Network(BASE, 123)
        n.offer(Service(0, 0, 1, 0))
        self.assertFalse(n.pending)
        n.join(Passenger(1, 0, 1))
        n.offer(Service(2, 0, 1, 0))
        n.now = 33
        n.dispatch()
        self.assertEqual(len(n.waiting[0, 1]), 1)
        self.assertFalse(n.pending)

    def test_reserve_violation_grounds_aircraft(self):
        n = Network(BASE, 8)
        plane = n.aircraft[0]
        plane.energy = 16
        n.launch(plane, 2, empty=True)
        n.people = []
        self.assertEqual(n.run().safety_stops, 1)
        self.assertEqual(plane.state, "grounded")


class DayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.days = [simulate(config, 77) for config in
                    (BASE, ONE, TWO, replace(BASE, demand=120),
                     replace(BASE, stands=2), replace(BASE, fleet=2))]

    def test_reproducible(self):
        self.assertEqual(self.days[0], simulate(BASE, 77))

    def test_conservation(self):
        for day in self.days:
            r = measure(day)
            self.assertEqual(r.departed, sum(f.load for f in day.flights if f.departed))
            self.assertEqual(r.completed, sum(f.load for f in day.flights if f.completed))
            self.assertEqual(day.backlog[-1], r.arrivals - r.departed)
            self.assertTrue(0 <= r.completed <= r.departed <= r.arrivals)
            self.assertTrue(all(f.load <= day.config.seats for f in day.flights))
            self.assertTrue(all(n >= 0 for n in day.backlog))
            self.assertAlmostEqual(day.equivalent_kwh,
                                   r.flights * day.config.leg_kwh + day.holding_kwh, places=7)

    def test_aircraft_cannot_be_double_booked(self):
        for day in self.days:
            finishes = defaultdict(float)
            for flight in day.flights:
                self.assertGreaterEqual(flight.assigned, finishes[flight.aircraft])
                finishes[flight.aircraft] = flight.completed or float("inf")

    def test_passenger_timestamps(self):
        for day in self.days:
            for p in day.people:
                times = [p.arrival, p.boarded, p.departed, p.completed]
                clipped = [t if t is not None else day.config.horizon for t in times]
                self.assertEqual(clipped, sorted(clipped))
                self.assertLessEqual(clipped[-1], day.config.horizon)

    def test_pad_stands_chargers(self):
        for day in self.days:
            self.assertLessEqual(day.peak_pad, day.config.pad_capacity)
            self.assertLessEqual(day.peak_stands, day.config.stands)
            for port, limit in enumerate(day.config.chargers):
                events = []
                for _, p, start, end in day.charges:
                    if p == port:
                        events.extend([(start, 1), (end, -1)])
                count = 0
                for t, change in sorted(events):
                    count += change
                    self.assertTrue(0 <= count <= limit)

    def test_route_headway(self):
        day = simulate(replace(BASE, headway=12, interval=10, demand=120), 4)
        prior = defaultdict(lambda: -float("inf"))
        for f in sorted((f for f in day.flights if f.departed), key=lambda f: f.departed):
            key = f.origin, f.dest
            self.assertGreaterEqual(f.departed - prior[key], 12 - 1e-9)
            prior[key] = f.departed

    def test_end_of_observation(self):
        day = simulate(replace(BASE, demand=0))
        day.people = [Passenger(20, 0, 1, 30, 80, 95), Passenger(660, 0, 1, 700)]
        r = measure(day)
        self.assertEqual(r.timely, 1)
        self.assertEqual(r.completion_rate, 0.5)
        self.assertEqual(r.wait_min, 60)
        self.assertAlmostEqual(r.preboard_hours, 50/60)
        self.assertAlmostEqual(r.onboard_hours, 85/60)

    def test_idle(self):
        day = simulate(replace(BASE, demand=0))
        self.assertEqual(day.flights, [])
        self.assertEqual(day.equivalent_kwh, 0)
        self.assertIsNone(measure(day).timely_rate)

    def test_paired_demand(self):
        a, b = self.days[1:3]
        result = paired_appraisal(a, b)
        self.assertAlmostEqual(result["extra_kwh"], b.equivalent_kwh - a.equivalent_kwh)
        with self.assertRaises(ValueError):
            paired_appraisal(a, simulate(TWO, 78))


class EvaluationTests(unittest.TestCase):
    def test_overload(self):
        q = [0]*60 + [64]*31
        self.assertEqual(first_overload(q, 90), 90)
        self.assertIsNone(first_overload(q, 89))
        q[-4] = 63
        self.assertIsNone(first_overload(q, 90))
        self.assertIsNone(first_overload([64]*120, 119))

    def test_grid(self):
        grid = list(candidates())
        self.assertEqual(len(set(grid)), 36)
        self.assertEqual(sum(stage == "initial" for stage, _ in grid), 28)

    def test_score(self):
        self.assertEqual(score(BASE, 60), 1)
        self.assertEqual(score(BASE, 60, (4, 4, 4, 4)), 1)
        self.assertEqual(score(replace(BASE, fleet=9), 52.5), 1)
        with self.assertRaises(ValueError):
            score(BASE, 60, (0, 0, 0, 0))

    def test_feasibility_precedes_ranking(self):
        r = measure(simulate(TWO, 1))
        good = replace(r, timely_rate=1, completion_rate=1)
        bad = replace(good, safety_stops=1)
        self.assertTrue(summarise(TWO, [good]*3, True)["eligible"])
        self.assertFalse(summarise(TWO, [good, good, bad], True)["eligible"])
        borderline = [good]*4 + [replace(good, timely_rate=.8)]
        self.assertTrue(summarise(TWO, borderline)["eligible"])
        self.assertFalse(summarise(TWO, borderline, True)["eligible"])
