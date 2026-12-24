"""Event-driven network with half-minute dispatch decisions."""
from collections import deque
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import count
from random import Random

from .model import ROUTES, Aircraft, Flight, Pad, Passenger, Scenario, Service, journeys


@dataclass
class Day:
    config: Scenario
    seed: int
    people: list[Passenger]
    flights: list[Flight]
    backlog: list[int]
    charges: list[tuple[int, int, float, float]]
    grid_kwh: float
    final_kwh: float
    holding_kwh: float
    safety_stops: int
    peak_pad: int
    peak_stands: int

    @property
    def equivalent_kwh(self):
        return self.grid_kwh + self.config.fleet * self.config.target - self.final_kwh


class Network:
    """One simulation. Ground allocations count an inbound aircraft on assignment."""

    def __init__(self, config: Scenario, seed: int):
        self.c = config
        self.seed = seed
        # Keep demand independent of service draws and dispatch decisions.
        self.rng = Random(seed + 1_000_000_007)
        self.now = 0.0
        self.agenda = []
        self.serial = count()
        self.pads = [Pad(config.pad_capacity) for _ in range(4)]
        self.aircraft = [Aircraft(i, i % 4, config.target) for i in range(config.fleet)]
        self.stands = [sum(a.port == p for a in self.aircraft) for p in range(4)]
        self.peak_stands = max(self.stands)
        self.busy = [0] * 4
        self.charge_line = [deque() for _ in range(4)]
        self.inbound = [0] * 4
        self.waiting = {route: deque() for route in ROUTES}
        self.pending = []
        self.people = list(journeys(config, seed))
        self.backlog = []
        self.not_departed = 0
        self.last_takeoff = {}
        self.flights = []
        self.charges = []
        self.holding = 0.0
        self.stops = 0

    def at(self, time, callback, *args):
        heappush(self.agenda, (time, next(self.serial), callback, args))

    def run(self) -> Day:
        for person in self.people:
            self.at(person.arrival, self.join, person)
        for i, (a, b) in enumerate(ROUTES):
            due = 10 + i * self.c.interval / len(ROUTES)
            rotation = 0
            while due <= self.c.horizon:
                service = Service(due, a, b, (a + 4 * rotation) % self.c.fleet)
                self.at(due, self.offer, service)
                due += self.c.interval
                rotation += 1

        for tick in range(2 * self.c.horizon + 1):
            t = tick / 2
            while self.agenda and self.agenda[0][0] <= t:
                self.now, _, callback, args = heappop(self.agenda)
                callback(*args)
            self.now = t
            if self.pending and t < self.c.horizon:
                self.dispatch()
            if tick % 2 == 0:
                self.backlog.append(self.not_departed)

        # Credit only the fraction of an unfinished charge delivered by closing.
        grid = partial = 0.0
        for _, _, start, end in self.charges:
            added = (min(end, self.now) - start) * self.c.charger_kw / 60
            grid += added
            if end > self.now:
                partial += added
        final = sum(a.energy for a in self.aircraft) + partial
        return Day(self.c, self.seed, self.people, self.flights, self.backlog,
                   self.charges, grid, final, self.holding, self.stops,
                   max(p.peak for p in self.pads), self.peak_stands)

    def join(self, person):
        self.waiting[person.origin, person.dest].append(person)
        self.not_departed += 1

    def offer(self, job):
        if self.waiting[job.origin, job.dest]:
            self.pending.append(job)

    def candidate(self, src, dst, preferred=-1):
        needed = self.c.required(dst)
        best = None
        for a in self.aircraft:
            if a.state != "idle" or a.port != src or a.energy < needed:
                continue
            if a.id == preferred:
                return a
            if best is None or a.energy > best.energy:
                best = a
        return best

    def dispatch(self):
        """Oldest feasible passenger requests first, then shortage-driven ferries."""
        self.pending = [s for s in self.pending if self.now - s.due <= 30
                        and self.waiting[s.origin, s.dest]]
        served = set()
        for s in self.pending:
            if s in served or not self.waiting[s.origin, s.dest]:
                continue
            a, b = s.origin, s.dest
            if min(self.pads[a].space(self.now), self.pads[b].space(self.now)) < 1:
                continue
            plane = self.candidate(a, b, s.preferred)
            if plane is None:
                continue
            if self.stands[b] < self.c.stands:
                self.launch(plane, b)
            else:
                # A paired transfer releases both stands in the same transaction.
                if min(self.pads[a].space(self.now), self.pads[b].space(self.now)) < 2:
                    continue
                back = self.candidate(b, a)
                if back is None:
                    continue
                reverse = next((r for r in self.pending if r not in served
                                and (r.origin, r.dest) == (b, a)
                                and self.waiting[b, a]), None)
                self.launch(plane, b, swap=True)
                self.launch(back, a, empty=reverse is None, swap=True)
                if reverse is not None:
                    served.add(reverse)
            served.add(s)
        self.pending = [s for s in self.pending if s not in served
                        and self.waiting[s.origin, s.dest]]

        # Seek power if stranded below the trigger at an unequipped port.
        for plane in self.aircraft:
            src = plane.port
            if (plane.state != "idle" or self.c.chargers[src] or
                    plane.energy > self.c.trigger or not self.pads[src].space(self.now)):
                continue
            ports = [p for p in range(4) if self.c.chargers[p] and
                     self.stands[p] < self.c.stands and self.pads[p].space(self.now)
                     and plane.energy >= self.c.required(p)]
            if ports:
                dst = min(ports, key=lambda p: (self.busy[p] + len(self.charge_line[p]))
                          / self.c.chargers[p])
                self.launch(plane, dst, empty=True)

        for s in self.pending:
            dst = s.origin
            if (self.inbound[dst] or self.stands[dst] >= self.c.stands or
                    not self.pads[dst].space(self.now) or self.candidate(dst, s.dest)):
                continue
            donors = [a for a in self.aircraft if a.state == "idle" and a.port != dst
                      and self.pads[a.port].space(self.now) and a.energy >= self.c.required(dst)]
            if donors:
                donor = max(donors, key=lambda a: (self.stands[a.port], a.energy))
                self.launch(donor, dst, empty=True)

    def launch(self, plane, dst, *, empty=False, swap=False):
        src = plane.port
        for p in (src, dst):
            self.pads[p].reserve(self.now)
        if not swap:
            self.stands[src] -= 1
            self.stands[dst] += 1
            self.peak_stands = max(self.peak_stands, self.stands[dst])
        self.inbound[dst] += 1
        queue = self.waiting[src, dst]
        size = 0 if empty else min(len(queue), self.c.seats)
        group = [queue.popleft() for _ in range(size)]
        for person in group:
            person.boarded = self.now
        plane.state = "assigned"
        flight = Flight(plane.id, src, dst, size, self.now)
        self.flights.append(flight)
        ready = self.now + self.c.taxi + (self.c.boarding if size else 0)
        self.at(ready, self.takeoff_request, plane, flight, group)

    def service(self):
        return self.rng.expovariate(1 / self.c.service_mean)

    def takeoff_request(self, plane, flight, group):
        route = flight.origin, flight.dest
        earliest = self.last_takeoff.get(route, -self.c.headway) + self.c.headway
        _, end = self.pads[flight.origin].enter(self.now, self.service(), earliest)
        self.last_takeoff[route] = end
        self.at(end, self.depart, plane, flight, group)

    def depart(self, plane, flight, group):
        flight.departed = self.now
        for person in group:
            person.departed = self.now
        self.not_departed -= len(group)
        plane.energy -= self.c.leg_kwh
        self.at(self.now + self.c.cruise, self.approach, plane, flight, group)

    def approach(self, plane, flight, group):
        start, end = self.pads[flight.dest].enter(self.now, self.service())
        # Debit actual airborne waiting, clipped if the run ends in the queue.
        debit = (min(self.c.horizon, start) - self.now) * self.c.hold_kw / 60
        plane.energy -= debit
        self.holding += debit
        if plane.energy < self.c.reserve:
            self.stops += 1
        self.at(end, self.land, plane, flight, group)

    def land(self, plane, flight, group):
        flight.landed = self.now
        plane.port = flight.dest
        delay = self.c.taxi + (self.c.unloading if group else 0)
        self.at(self.now + delay, self.unload, plane, flight, group)

    def unload(self, plane, flight, group):
        flight.completed = self.now
        for person in group:
            person.completed = self.now
        port = plane.port
        self.inbound[port] -= 1
        if plane.energy < self.c.reserve:
            plane.state = "grounded"
        elif plane.energy <= self.c.trigger and self.c.chargers[port]:
            plane.state = "queued"
            self.charge_line[port].append(plane)
            self.start_charge(port)
        else:
            plane.state = "idle"

    def start_charge(self, port):
        if self.charge_line[port] and self.busy[port] < self.c.chargers[port]:
            plane = self.charge_line[port].popleft()
            plane.state = "charging"
            self.busy[port] += 1
            end = self.now + (self.c.target - plane.energy) * 60 / self.c.charger_kw
            self.charges.append((plane.id, port, self.now, end))
            self.at(end, self.finish_charge, plane)

    def finish_charge(self, plane):
        self.busy[plane.port] -= 1
        plane.energy = self.c.target
        plane.state = "idle"
        self.start_charge(plane.port)


def simulate(config=Scenario(), seed=42) -> Day:
    return Network(config, seed).run()
