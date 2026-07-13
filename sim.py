"""
Junction-based ("sky-lobby") lift system -- discrete-event simulation.

The building is split into vertical zones. An EXPRESS bank connects the ground
to the junction (sky-lobby) floor(s); LOCAL banks serve the floors of each
zone. A passenger whose trip crosses a zone boundary rides a local lift to a
junction, *transfers* (a fresh wait in the next bank's queue), then continues.

Set Config.baseline = True to collapse the whole thing into one bank that
serves every floor -- an apples-to-apples "unrestricted lifts" comparison with
the same total fleet.

Event-driven: a heap of (time, ...) events is processed in order
(person arrives, lift reaches a stop, dwell finishes). See design notes in
README.md.
"""

import heapq
import math
import random
from collections import defaultdict, deque
from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
@dataclass
class Config:
    num_floors: int = 31
    junctions: tuple = (15,)          # transfer floors (sky lobbies)
    express_lifts: int = 4
    local_lifts_per_zone: int = 3
    capacity: int = 12                # effective cap (~80% of rated)
    floor_height_m: float = 3.4
    accel: float = 1.0                # m/s^2
    local_v_max: float = 2.5          # m/s
    express_v_max: float = 7.0        # m/s
    door_open: float = 2.0
    door_close: float = 2.0
    t_board: float = 1.2              # s per boarding passenger
    t_alight: float = 0.9            # s per alighting passenger
    congestion_alpha: float = 0.6     # crowding slowdown coefficient
    arrival_rate: float = 1.2         # passengers / second (whole building)
    profile: str = "uppeak"
    sim_duration: float = 3600.0
    seed: int = 0
    baseline: bool = False

    # -- operating strategies (defaults reproduce the original behaviour) ----
    # topology: how floors are split into banks of lifts.
    #   "junction"   -- express + local sky-lobby banks (transfers)   [default]
    #   "baseline"   -- one bank serving every floor (set by .baseline)
    #   "static_zone"-- fixed zones, each a bank serving ground + its band
    topology: str = "junction"
    # assignment: which lift answers a hall call.
    #   "nearest" -- closest idle lift (collective sweep planner)      [default]
    assign: str = "nearest"
    # dest_dispatch: board a contiguous destination cluster instead of
    #   plain direction-FIFO, cutting stops per trip (destination dispatch).
    dest_dispatch: bool = False
    # park: where an idle lift waits.
    #   "none"     -- stays where it finished                          [default]
    #   "forecast" -- repositions to the profile's predicted-hot floor
    park: str = "none"
    # max_wait_cap: fairness. If >0, any call waiting longer than this many
    #   seconds is promoted ahead of nearest/sweep order (anti-starvation).
    max_wait_cap: float = 0.0

    def __post_init__(self):
        if self.baseline:
            self.topology = "baseline"


# ---------------------------------------------------------------------------
class Bank:
    def __init__(self, name, floors, nlifts, v_max, express=False):
        self.name = name
        self.floors = sorted(floors)
        self.fset = set(floors)
        self.v_max = v_max
        self.express = express
        # queues[floor][dir] = deque of waiting persons
        self.q = {f: {1: deque(), -1: deque()} for f in self.floors}
        self.lifts = [Lift(self) for _ in range(nlifts)]
        self.idle = set()

    def waiting_at(self, f, d):
        return len(self.q[f][d])


class Lift:
    _n = 0

    def __init__(self, bank):
        self.bank = bank
        self.id = Lift._n
        Lift._n += 1
        self.floor = bank.floors[0]
        self.dir = 0
        self.target = self.floor
        self.onboard = []
        self.state = "idle"
        self.busy = 0.0          # accumulated moving + dwell time


@dataclass
class Leg:
    bank: object
    board: int
    alight: int

    @property
    def dir(self):
        return 1 if self.alight > self.board else -1


class Person:
    _n = 0

    def __init__(self, origin, dest, t):
        self.id = Person._n
        Person._n += 1
        self.origin = origin
        self.dest = dest
        self.t_arrive = t
        self.legs = []
        self.leg_idx = 0
        self.t_enqueue = t
        self.t_board_leg = 0.0
        self.wait = 0.0          # summed queue wait across legs
        self.in_vehicle = 0.0    # summed riding time
        self.t_complete = -1.0

    @property
    def cur(self):
        return self.legs[self.leg_idx]

    @property
    def done(self):
        return self.leg_idx >= len(self.legs)

    @property
    def transfers(self):
        return len(self.legs) - 1

    @property
    def journey(self):
        return self.t_complete - self.t_arrive


# ---------------------------------------------------------------------------
def build_banks(cfg):
    nf = cfg.num_floors
    zones = len(cfg.junctions) + 1
    total = cfg.express_lifts + cfg.local_lifts_per_zone * zones
    if cfg.topology == "baseline":
        return [Bank("all", range(nf), total, cfg.local_v_max)]
    if cfg.topology == "static_zone":
        # Fixed zones split at the junction floors. Each zone is its own bank
        # that ALSO serves the ground, so an in-zone or zone<->ground trip
        # needs no transfer; a cross-zone trip transfers at the ground (the
        # one floor every bank shares). Same total fleet, divided evenly.
        bounds = [1] + [j + 1 for j in sorted(cfg.junctions)] + [nf]
        per = max(1, total // zones)
        banks = []
        for i in range(len(bounds) - 1):
            lo, hi = bounds[i], bounds[i + 1]          # [lo, hi)
            floors = {0} | set(range(lo, hi))
            banks.append(Bank(f"zone{i}", floors, per, cfg.local_v_max))
        return banks
    js = sorted(cfg.junctions)
    banks = [Bank("express", {0} | set(js), cfg.express_lifts,
                  cfg.express_v_max, express=True)]
    bounds = [0] + js + [nf - 1]
    for i in range(len(bounds) - 1):
        lo, hi = bounds[i], bounds[i + 1]
        banks.append(Bank(f"local{i}", range(lo, hi + 1),
                          cfg.local_lifts_per_zone, cfg.local_v_max))
    return banks


def route(origin, dest, banks, cache):
    """Fewest-transfer path of legs from origin to dest (BFS over banks)."""
    if origin == dest:
        return []
    key = (origin, dest)
    if key in cache:
        return cache[key]
    # floor -> banks serving it
    serving = defaultdict(list)
    for b in banks:
        for f in b.fset:
            serving[f].append(b)
    # BFS; state = floor, remember (prev_floor, bank_used)
    prev = {origin: (None, None)}
    Q = deque([origin])
    while Q:
        f = Q.popleft()
        if f == dest:
            break
        for b in serving[f]:
            for nf in b.fset:
                if nf not in prev:
                    prev[nf] = (f, b)
                    Q.append(nf)
    if dest not in prev:
        cache[key] = None
        return None
    # reconstruct floor path
    path = []
    f = dest
    while f is not None:
        pf, b = prev[f]
        path.append((f, b))
        f = pf
    path.reverse()                      # [(origin,None),(f1,b1),...]
    legs = []
    for (fa, _), (fb, bb) in zip(path, path[1:]):
        # prefer express when it also serves this pair (faster)
        chosen = bb
        for b in banks:
            if b.express and fa in b.fset and fb in b.fset:
                chosen = b
                break
        legs.append(Leg(chosen, fa, fb))
    cache[key] = legs
    return legs


# ---------------------------------------------------------------------------
def travel_time(nfloors, v_max, accel, floor_h):
    d = abs(nfloors) * floor_h
    if d == 0:
        return 0.0
    d_to_vmax = v_max * v_max / accel        # accel-up + decel-down distance
    if d >= d_to_vmax:
        return 2 * v_max / accel + (d - d_to_vmax) / v_max
    v_peak = math.sqrt(d * accel)            # triangular profile
    return 2 * v_peak / accel


# ---------------------------------------------------------------------------
def make_arrivals(cfg, profile_fn, seed=None):
    """Pre-generate the passenger stream as a list of (t_arrive, origin, dest).

    Generated once and replayed identically into every strategy so they all
    face the *same* people; only the lift logic differs. Independent of the
    sim's own RNG and of topology, so the distribution is fixed.
    """
    rng = random.Random(cfg.seed if seed is None else seed)
    out = []
    t = 0.0
    while True:
        t += rng.expovariate(cfg.arrival_rate)
        if t > cfg.sim_duration:
            break
        o, d = profile_fn(rng, cfg)
        if o == d:
            continue
        out.append((t, o, d))
    return out


class Recorder:
    """Opt-in timeline log for animation. Captures lift position keyframes,
    per-lift onboard count, and per-floor queue length over time. Off by
    default; the sim only writes here when run(record=True)."""

    def __init__(self, cfg, banks):
        self.cfg = cfg
        # static description of the fleet for the viewer
        self.lifts = []
        for bi, b in enumerate(banks):
            for L in b.lifts:
                self.lifts.append({"id": L.id, "bank": b.name, "bank_i": bi,
                                   "express": b.express,
                                   "lo": b.floors[0], "hi": b.floors[-1]})
        # id -> [[t, floor], ...]   (linear-interp keyframes)
        self.moves = {L["id"]: [[0.0, _lift_start_floor(banks, L["id"])]]
                      for L in self.lifts}
        # id -> [[t, n_onboard], ...]
        self.load = {L["id"]: [[0.0, 0]] for L in self.lifts}
        # floor -> [[t, qlen], ...]
        self.queue = defaultdict(lambda: [[0.0, 0]])

    def move(self, lift, t0, f0, t1, f1):
        self.moves[lift.id].append([round(t0, 2), f0])
        self.moves[lift.id].append([round(t1, 2), f1])

    def loadkf(self, lift, t):
        self.load[lift.id].append([round(t, 2), len(lift.onboard)])

    def queuekf(self, t, f, q):
        self.queue[f].append([round(t, 2), q])


def _lift_start_floor(banks, lid):
    for b in banks:
        for L in b.lifts:
            if L.id == lid:
                return L.floor
    return 0


class Sim:
    def __init__(self, cfg, profile_fn, arrivals=None):
        Lift._n = 0
        Person._n = 0
        self.cfg = cfg
        self.rec = None
        self.rng = random.Random(cfg.seed)
        self.profile_fn = profile_fn
        # Optional fixed passenger stream (list of (t, o, d)); when given the
        # sim replays it verbatim instead of sampling its own arrivals.
        self.arrivals = list(arrivals) if arrivals is not None else None
        self.banks = build_banks(cfg)
        self.route_cache = {}
        self.now = 0.0
        self.evq = []
        self.seq = 0
        self.completed = []
        self.left_behind_events = 0
        self.left_behind_people = 0
        self.transfers_total = 0
        # per-floor waiting integrator (time-weighted queue length)
        self.floor_wait = [0] * cfg.num_floors
        self.floor_area = [0.0] * cfg.num_floors
        self.floor_last = [0.0] * cfg.num_floors
        # time-series watch (floor -> list[(t, qlen)])
        self.trace = defaultdict(list)
        self.watch = set()

    # -- event helpers ------------------------------------------------------
    def push(self, t, kind, payload):
        heapq.heappush(self.evq, (t, self.seq, kind, payload))
        self.seq += 1

    def _floor_touch(self, f, delta):
        self.floor_area[f] += self.floor_wait[f] * (self.now - self.floor_last[f])
        self.floor_last[f] = self.now
        self.floor_wait[f] += delta
        if f in self.watch:
            self.trace[f].append((self.now, self.floor_wait[f]))
        if self.rec:
            self.rec.queuekf(self.now, f, self.floor_wait[f])

    # -- queue management ---------------------------------------------------
    def enqueue(self, p):
        leg = p.cur
        b = leg.bank
        p.t_enqueue = self.now
        b.q[leg.board][leg.dir].append(p)
        self._floor_touch(leg.board, +1)
        self._wake(b, leg.board)

    def _wake(self, bank, floor):
        if not bank.idle:
            return
        lift = min(bank.idle, key=lambda L: abs(L.floor - floor))
        bank.idle.discard(lift)
        self._start(lift)

    # -- strategy helpers ---------------------------------------------------
    def _starved_floors(self, bank):
        """Floors in this bank with a call waiting longer than max_wait_cap."""
        cap = self.cfg.max_wait_cap
        if cap <= 0:
            return []
        out = []
        for f in bank.floors:
            for d in (1, -1):
                q = bank.q[f][d]
                if q and (self.now - q[0].t_enqueue) > cap:
                    out.append(f)
                    break
        return out

    def _park_floor(self, bank):
        """Predicted-hot floor for an idle lift, from the traffic profile."""
        prof = self.cfg.profile.lower()
        if "up" in prof:                      # up-peak: wait at the lobby
            return bank.floors[0]
        if "down" in prof:                    # down-peak: wait up high
            return bank.floors[-1]
        return bank.floors[len(bank.floors) // 2]   # else: middle

    def _dest_cluster(self, q, space, d):
        """Destination dispatch: pick the `space` riders whose destinations
        are tightest together (fewest stops), not plain FIFO."""
        ppl = sorted(q, key=lambda p: p.cur.alight, reverse=(d < 0))
        if len(ppl) <= space:
            return ppl
        best = ppl[:space]
        best_spread = abs(best[-1].cur.alight - best[0].cur.alight)
        for i in range(1, len(ppl) - space + 1):
            w = ppl[i:i + space]
            s = abs(w[-1].cur.alight - w[0].cur.alight)
            if s < best_spread:
                best, best_spread = w, s
        return best

    # -- lift control -------------------------------------------------------
    def _needed(self, lift, d):
        cur, B = lift.floor, lift.bank
        space = self.cfg.capacity - len(lift.onboard)
        res = [p.cur.alight for p in lift.onboard if (p.cur.alight - cur) * d > 0]
        if space > 0:
            for f in B.floors:
                if (f - cur) * d > 0 and B.q[f][d]:
                    res.append(f)
        return res

    def _plan(self, lift):
        cur, B = lift.floor, lift.bank
        space = self.cfg.capacity - len(lift.onboard)
        # Fairness: a starved call (waited > cap) pre-empts normal order.
        # Only an EMPTY car diverts -- it can commit to the starved call's own
        # direction and is guaranteed to board there, so no livelock; a loaded
        # car keeps its sweep so it never strands its passengers.
        if not lift.onboard:
            starved = self._starved_floors(B)
            if starved:
                tgt = min(starved, key=lambda f: abs(f - cur))
                if tgt != cur:
                    lift.dir = 1 if tgt > cur else -1
                else:                              # already here: take its dir
                    lift.dir = 1 if B.q[cur][1] else -1
                return tgt
        if lift.dir == 0:
            cands = [p.cur.alight for p in lift.onboard]
            if space > 0:
                for f in B.floors:
                    if B.q[f][1] or B.q[f][-1]:
                        cands.append(f)
            if not cands:
                return None
            tgt = min(cands, key=lambda f: abs(f - cur))
            if tgt == cur:
                lift.dir = 1 if B.q[cur][1] else -1
            else:
                lift.dir = 1 if tgt > cur else -1
            return tgt
        ahead = self._needed(lift, lift.dir)
        if ahead:
            return min(ahead, key=lambda f: abs(f - cur))
        back = self._needed(lift, -lift.dir)
        if back:
            lift.dir = -lift.dir
            return min(back, key=lambda f: abs(f - cur))
        if space > 0 and B.q[cur][-lift.dir]:
            lift.dir = -lift.dir
            return cur
        return None

    def _start(self, lift):
        tgt = self._plan(lift)
        if tgt is None:
            # Demand-forecast parking: drift the idle car to the predicted-hot
            # floor so it is pre-positioned for the next surge. While drifting
            # it is not in the idle set; on arrival it replans (and re-parks if
            # still no calls), so any call that appeared is served then.
            if self.cfg.park == "forecast":
                home = self._park_floor(lift.bank)
                if home != lift.floor:
                    dist = home - lift.floor
                    tt = travel_time(dist, lift.bank.v_max, self.cfg.accel,
                                     self.cfg.floor_height_m)
                    lift.state = "parking"
                    lift.dir = 0
                    lift.target = home
                    lift.busy += tt
                    if self.rec:
                        self.rec.move(lift, self.now, lift.floor, self.now + tt, home)
                    self.push(self.now + tt, "park", lift)
                    return
            lift.state = "idle"
            lift.dir = 0
            lift.bank.idle.add(lift)
            return
        if tgt == lift.floor:
            self._service(lift)
        else:
            dist = tgt - lift.floor
            tt = travel_time(dist, lift.bank.v_max, self.cfg.accel,
                             self.cfg.floor_height_m)
            lift.target = tgt
            lift.state = "moving"
            lift.busy += tt
            if self.rec:
                self.rec.move(lift, self.now, lift.floor, self.now + tt, tgt)
            self.push(self.now + tt, "arrive", lift)

    def _service(self, lift):
        cfg = self.cfg
        f, B = lift.floor, lift.bank
        # alight
        out = [p for p in lift.onboard if p.cur.alight == f]
        for p in out:
            lift.onboard.remove(p)
            p.in_vehicle += self.now - p.t_board_leg
            p.leg_idx += 1
            if p.done:
                p.t_complete = self.now
                self.completed.append(p)
            else:
                self.transfers_total += 1
                self.enqueue(p)                   # transfer = fresh wait
        n_out = len(out)
        # board: empty lift commits to the waiting direction
        if not lift.onboard:
            if B.q[f][lift.dir]:
                pass
            elif B.q[f][1]:
                lift.dir = 1
            elif B.q[f][-1]:
                lift.dir = -1
        d = lift.dir
        q = B.q[f][d]
        space = cfg.capacity - len(lift.onboard)
        n_q = len(q)
        if cfg.dest_dispatch and n_q > space:
            # destination dispatch: board the tightest destination cluster,
            # not the FIFO front, so this car makes fewer stops.
            picks = self._dest_cluster(q, space, d)
            for p in picks:
                q.remove(p)
                self._floor_touch(f, -1)
                p.wait += self.now - p.t_enqueue
                p.t_board_leg = self.now
                lift.onboard.append(p)
            n_in = len(picks)
        else:
            n_in = 0
            while q and n_in < space:
                p = q.popleft()
                self._floor_touch(f, -1)
                p.wait += self.now - p.t_enqueue
                p.t_board_leg = self.now
                lift.onboard.append(p)
                n_in += 1
        if n_q > space:                          # capacity bound -> left behind
            self.left_behind_events += 1
            self.left_behind_people += n_q - n_in
        load_factor = len(lift.onboard) / cfg.capacity
        dwell = (cfg.door_open + n_out * cfg.t_alight
                 + n_in * cfg.t_board * (1 + cfg.congestion_alpha * load_factor)
                 + cfg.door_close)
        lift.state = "dwell"
        lift.busy += dwell
        if self.rec:
            self.rec.loadkf(lift, self.now)
        self.push(self.now + dwell, "dwell", lift)

    # -- arrivals -----------------------------------------------------------
    def _schedule_arrival(self):
        gap = self.rng.expovariate(self.cfg.arrival_rate)
        t = self.now + gap
        if t <= self.cfg.sim_duration:
            self.push(t, "arr", None)

    def _do_arrival(self):
        o, d = self.profile_fn(self.rng, self.cfg)
        if o == d:
            return
        p = Person(o, d, self.now)
        legs = route(o, d, self.banks, self.route_cache)
        if not legs:
            return
        p.legs = legs
        self.enqueue(p)

    # -- main loop ----------------------------------------------------------
    def run(self, watch=(), record=False):
        self.watch = set(watch)
        if record:
            self.rec = Recorder(self.cfg, self.banks)
        # park lifts idle
        for b in self.banks:
            for L in b.lifts:
                b.idle.add(L)
        # seed arrivals: replay the fixed stream if given, else self-schedule
        if self.arrivals is not None:
            for (t, o, d) in self.arrivals:
                self.push(t, "arr_fixed", (o, d))
        else:
            self.push(0.0, "arr", None)
        guard = 0
        while self.evq:
            guard += 1
            if guard > 5_000_000:
                break
            t, _, kind, payload = heapq.heappop(self.evq)
            self.now = t
            if kind == "arr":
                self._do_arrival()
                self._schedule_arrival()
            elif kind == "arr_fixed":
                o, d = payload
                p = Person(o, d, self.now)
                legs = route(o, d, self.banks, self.route_cache)
                if legs:
                    p.legs = legs
                    self.enqueue(p)
            elif kind == "arrive":
                lift = payload
                lift.floor = lift.target
                self._service(lift)
            elif kind == "park":
                lift = payload
                lift.floor = lift.target
                self._start(lift)            # replan from the home floor
            elif kind == "dwell":
                self._start(payload)
        # flush integrator
        for f in range(self.cfg.num_floors):
            self.floor_area[f] += self.floor_wait[f] * (self.now - self.floor_last[f])
        return self._metrics()

    # -- metrics ------------------------------------------------------------
    def _metrics(self):
        c = self.completed
        n = len(c)
        waits = sorted(p.wait for p in c)
        jour = sorted(p.journey for p in c)
        inveh = [p.in_vehicle for p in c]
        trans = [p.transfers for p in c]
        makespan = max(self.now, 1e-9)
        dur_h = makespan / 3600.0
        nlifts = sum(len(b.lifts) for b in self.banks)
        busy = sum(L.busy for b in self.banks for L in b.lifts)
        return {
            "n": n,
            "throughput": n / dur_h if dur_h else 0,
            "wait_mean": mean(waits),
            "wait_p95": pctl(waits, 0.95),
            "inveh_mean": mean(inveh),
            "journey_mean": mean(jour),
            "journey_p95": pctl(jour, 0.95),
            "transfers_mean": mean(trans),
            "left_behind": self.left_behind_events,
            "utilisation": busy / (nlifts * makespan) if nlifts else 0,
            "floor_avg_q": [a / makespan for a in self.floor_area],
            "trace": dict(self.trace),
            "waits": waits,
            "journeys": jour,
        }


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def pctl(sorted_xs, q):
    if not sorted_xs:
        return 0.0
    return sorted_xs[int(q * (len(sorted_xs) - 1))]
