# Junction-Based Lift System — Simulation Design & Roadmap

> Living design document. Captures *what* the simulation is, *why* it exists,
> *how* it works, and *where* it goes next. The codebase (`sim.py`,
> `traffic.py`, `plots.py`, `run.py`) is the current implementation of this
> document; `README.md` is the short operator's guide. This file is the
> reference we extend from.

---

## 1. The idea

Model a **junction (sky-lobby) lift system** and compare it, head-to-head,
against an **unrestricted** building where every lift can reach every floor.

In a junction design the building is split into vertical **zones**. **Express**
lifts run the ground to one or more **junction floors** (sky lobbies); **local**
lift banks serve the floors of each zone above/below a junction. A passenger
whose trip crosses a zone boundary rides a local lift to a junction,
**transfers** (changes lifts, which means a fresh wait), then continues.

The design is a **trade-off, not a free win**:

- **Cost saved (why it exists):** express shafts carry the bulk vertical
  distance; local shafts stacked above a junction reuse the footprint below.
  Fewer full-height shafts → less rentable core area consumed. This benefit is
  *structural / financial*.
- **Cost paid (what we measure):** every cross-zone passenger eats a transfer —
  extra wait, extra friction, and a queue that builds in bursts at the junction.

The behaviour is **emergent** (queue lengths, transfer bursts, lift
utilisation interact in ways hard to reason about on paper), which is exactly
why a simulation is the right tool.

---

## 2. Aim

Primary aim — **quantify the passenger-experience cost of the transfer-based
design** relative to an unrestricted baseline, across realistic traffic
situations, and expose *where and why* the junction design hurts.

Concretely, answer:

1. How much extra **wait / journey time** does the transfer add, per situation?
2. **Where do people pile up?** — per-floor queue lengths, with the junction
   called out. (The junction floor is hypothesised to be the bottleneck.)
3. How **bursty** is the junction queue, and why (batch-feeding)?
4. How many **transfers per trip**, and how often is a passenger **left behind**
   by a full car?
5. What is the effect on **throughput** and **lift utilisation**?

Explicit non-aim (kept honest, see §9): we do **not** claim junctions improve
passenger experience — they don't, and the model measures precisely that
penalty. The structural/cost benefit that justifies junctions is **out of
scope** for the current model and is the first planned extension.

---

## 3. Modelling approach

**Discrete-event simulation (DES).** A time-ordered heap of events is processed
in order — the clock jumps from one event to the next rather than ticking a
fixed step. Event kinds:

- `arr` — a passenger arrives (Poisson process).
- `arrive` — a lift reaches its target stop.
- `dwell` — a lift finishes loading/unloading at a stop.

### Core entities

| entity | description |
|--------|-------------|
| **Floor** | indexed `0 … num_floors-1`, floor `0` = ground lobby |
| **Junction** | a configured floor that is a transfer point, shared by adjacent banks |
| **Bank** | a group of lifts sharing a served-floor set. Express serves `{ground} ∪ junctions`; one local bank per zone |
| **Lift** | fixed to a bank: capacity, current floor, direction, onboard list, busy-time accumulator |
| **Person** | origin, destination, arrival time, and a precomputed **route** = list of single-bank **legs** |

### Banks for the default layout (31 floors, junction at 15)

- `express` — floors {0, 15}, fast (`express_v_max`).
- `local0` — floors 0…15 (low zone).
- `local1` — floors 15…30 (high zone).

Floor 15 is shared by express + local0 + local1; floor 0 by express + local0 —
those shared floors are where transfers happen.

`baseline=True` collapses all of this into a single bank serving every floor,
with the **same total fleet**, for an apples-to-apples comparison.

---

## 4. Procedure (how a run unfolds)

1. **Setup.** Build banks from `Config`; park every lift idle; schedule the
   first arrival.
2. **Arrivals.** Inter-arrival times ~ `Exponential(arrival_rate)`. On each
   arrival, draw `(origin, destination)` from the situation's **OD sampler**,
   compute the **route** (see §5), and enqueue the person for their first leg.
   Schedule the next arrival (stops at `sim_duration`).
3. **Routing.** Fewest-transfer path via BFS over the bank graph (two floors are
   one ride apart if a bank serves both). Express is preferred for a leg when it
   serves both endpoints (speed). Transfers land on junctions/ground.
4. **Dispatch — collective control.** A lift sweeps in one direction serving
   onboard car-calls and same-direction hall-calls; reverses when nothing is
   ahead; parks when idle and is **woken** when a new call appears in its bank.
   An empty lift commits to the waiting passenger's direction on arrival.
5. **Motion.** Travel time between stops uses a **trapezoidal velocity profile**
   (accelerate → cruise → decelerate). Short hops stay triangular (never reach
   `v_max`); long express runs cruise at `v_max`. Express banks get a higher
   `v_max`.
6. **Stop servicing.** At a stop: passengers whose current leg ends here
   **alight** (if they have legs left, they re-enqueue in the next bank = a
   transfer, a fresh wait); then waiting passengers **board** in the lift's
   direction up to capacity. Anyone who can't fit is **left behind** and stays
   queued.
7. **Dwell time:**
   ```
   T = door_open
     + n_out · t_alight
     + n_in  · t_board · (1 + α · load_factor)
     + door_close
   ```
   The `(1 + α·load_factor)` term makes boarding into a full car slower.
8. **Bookkeeping.** A time-weighted integrator accumulates the queue length on
   every floor (∫ queue dt), and selected floors log a per-event **trace** for
   burstiness plots.
9. **Termination.** Process events until the queue drains (arrivals already
   stopped at `sim_duration`); compute metrics over completed passengers.

---

## 5. Routing through junctions

A trip is decomposed into **legs**, each a single ride on one bank:

```
origin → [local] → junction → (re-queue) → [express] → junction → (re-queue) → [local] → destination
```

The **fewest-transfer** route is found by BFS over floors, where an edge exists
between any two floors served by a common bank. Transfers naturally fall on
junctions because those are the only floors where banks overlap. A transfer is
modelled by simply re-inserting the passenger into the next bank's queue — a
fresh wait, which is what it is in reality. In-zone trips need **zero**
transfers; cross-zone trips need one (or more, with multiple junctions).

---

## 6. Configurable parameters (`Config` in `sim.py`)

| Group | Parameter | Meaning |
|-------|-----------|---------|
| Layout | `num_floors`, `junctions` | building height, transfer floors |
| Layout | `express_lifts`, `local_lifts_per_zone` | fleet per bank |
| Car | `capacity` | effective boarding cap (~80% of rated) |
| Kinematics | `floor_height_m`, `accel` | geometry, acceleration |
| Kinematics | `local_v_max`, `express_v_max` | top speed per bank type |
| Dwell | `door_open`, `door_close` | fixed door times |
| Dwell | `t_board`, `t_alight`, `congestion_alpha` | per-passenger times + crowding |
| Traffic | `arrival_rate`, `profile` | demand intensity and pattern |
| Run | `sim_duration`, `seed`, `baseline` | length, repeatability, comparison mode |

---

## 7. The situations (traffic profiles, `traffic.py`)

Each is an origin-destination sampler with a `case` and a concrete `example`.

| situation | crowd shape | stresses the junction because… |
|-----------|-------------|--------------------------------|
| **Up-peak (9am)** | ~85% board at ground, ride up | high-zone riders all funnel ground→express→**transfer**→local; sky lobby batch-fed |
| **Down-peak (5pm)** | ~85% upper → ground | two queues in series; sky-lobby queue fed in lumps as locals unload |
| **Inter-floor (midday)** | uniform point-to-point | in-zone trips skip the transfer; cross-zone ones route through the junction |
| **Lunch (two-way + cross-zone)** | ground↔upper + desk-to-desk | the most **transfers per trip** |

---

## 8. Output metrics

- **Throughput** — passengers completed per hour.
- **Wait** — mean and p95 of time queued before boarding, **summed across legs**
  (so transfer waits count).
- **In-vehicle time** — time actually riding, summed across legs.
- **Journey time** — door-to-door (`complete − arrive`), incl. transfer waits.
- **Transfers per trip** — average lift changes.
- **Left-behind events** — how often a full car forced someone to wait.
- **Lift utilisation** — fraction of time lifts are moving or loading.
- **Per-floor average queue** — time-weighted, the direct "how many people on
  each floor" answer; junction floors highlighted.

---

## 9. What the simulation does and does **not** answer  *(keep this honest)*

The model optimises and measures **passenger experience** — wait, journey time,
throughput. On that axis a junction system will usually look **worse** than
unrestricted lifts, because the model is measuring exactly the transfer
friction that junctions introduce. But minimising passenger wait is **not** why
sky lobbies exist. They exist to **save shafts and core area** in tall
buildings, and that benefit lives **outside** this model.

The decision-relevant question is therefore **not** "do junctions reduce wait"
(they don't) but **"for a fixed shaft / core-area budget, what is the best
journey time the layout can buy"** — which requires adding a cost / floor-area
dimension to the objective. That is the headline extension (§11).

Three caveats on the current numbers:

- **Dispatch sensitivity.** Results can change, even flip, under a different
  dispatch algorithm (e.g. destination dispatch / group control). Any
  conclusion should be checked under more than one policy.
- **Arrival realism.** Poisson arrivals understate real burstiness (shift
  changes, a lobby emptying at once) — the regime junctions handle worst — so
  the model may be optimistic there.
- **Calibration.** Without parameters fitted to real measurements, outputs are
  **qualitative intuition**, not numbers to quote.

Used within those limits, the simulation is a strong tool for **building
intuition** about transfer dynamics and for **qualitative what-if** exploration
of zone configurations.

---

## 10. Current findings (baseline implementation)

From `run.py` (31 floors, junction 15, 10 lifts each side, arrival 0.5/s):

- **Junction floor is the queue hot-spot.** In every situation the per-floor
  queue spikes at the junction for the junction system and is flat there for the
  baseline (`per_floor_queue.png`).
- **The junction queue is bursty.** Up-peak trace shows the junction floor
  sawtooth (fill, then dump a carful when an express arrives) while an ordinary
  floor trickles near zero (`junction_burst.png`).
- **Journey time is consistently higher** for the junction design — e.g. up-peak
  ≈ 300 s vs 185 s baseline; inter-floor ≈ 225 s vs 85 s. That gap *is* the
  transfer friction. Transfers ≈ 0.5/trip (about half the trips cross a zone).
- **Baseline has higher utilisation yet lower wait** — one tall bank works its
  lifts harder per trip, but the passenger never pays a second queue.

These confirm the §9 framing: on passenger experience alone, junctions lose; the
justification has to come from the cost axis the model doesn't yet have.

---

## 11. Roadmap / extensions (what we plan next)

Ordered roughly by decision value.

1. **Cost / core-area objective (headline).** Add a shaft-count or core-area
   model so the *real* trade-off is visible: plot journey time **against** shaft
   count / rentable-area for junction vs baseline, and ask "best journey time
   per unit core." Without this the comparison is one-sided.
2. **Alternative dispatch — destination dispatch / group control.** *(done —
   see §11a.)* Dispatch is now a set of pluggable `Config` knobs; six operating
   strategies compared in `run_strategies()` → `strategies.csv`.
3. **Realistic arrivals.** Replace pure Poisson with **batch / time-varying**
   demand traces (shift changes, an event letting out) — the burstiness
   junctions handle worst (§9 caveat 2).
4. **Zone-configuration sweep.** Parameter study over `junctions` (count and
   placement) and fleet split (`express_lifts` vs `local_lifts_per_zone`) to
   find good configurations per traffic mix. Multi-junction routing already
   supported by the BFS.
5. **Modern alternatives.** Model **double-deck** or **multi-car** lifts as
   competing ways to get capacity without transfers.
6. **Richer output.** Per-second CSV trace of queue lengths for plotting /
   animation (the per-event trace is already captured in `metrics["trace"]`);
   add an animation of car positions and queues.
7. **Statistical rigour.** Multiple seeds + confidence intervals on every metric
   (currently single-seed); sensitivity analysis on `congestion_alpha`,
   `capacity`, speeds.
8. **Calibration hook.** Allow fitting `t_board`, `t_alight`, speeds, capacity
   to measured data so outputs become quantitative (§9 caveat 3).

### Implementation notes for the extensions

- Dispatch is already isolated in `Sim._plan` / `_start` — extension 2 means
  making that a strategy object. *(done — see §11a.)*
- Routing (`route()`) is already multi-junction and fewest-transfer, so
  extension 4 is mostly config + a sweep harness + aggregation plots.
- The metrics dict and `plots.py` are additive — new inferences = new metric
  keys + new plot functions, no engine change.

---

## 11a. Operating configurations (implemented)

**Two axes, one comparison.** An operating configuration is a **topology**
(which building — `baseline` one bank · `junction` express+sky-lobby ·
`static_zone`) plus a **dispatch** policy (how the lifts on that building are
controlled — collective sweep, nearest-car, destination dispatch, forecast
parking, max-wait cap). Junction-vs-baseline is just the topology axis with the
default dispatch; the dispatch tweaks are the dispatch axis on the junction.
`run_strategies()` puts all seven configurations on **one** chart
(`plots/strategy_compare.png` + `strategies.csv`) so baseline and junction are
visibly two entries among the rest, not a separate experiment.

Each configuration is one set of `Config` knobs (every default reproduces the
original collective-control / nearest-car junction system):

| label | `Config` knobs | axis |
|-------|----------------|------|
| Baseline (1 bank) | `baseline=True` | topology |
| Junction (collective) | *(defaults)* | topology + default dispatch |
| Junction + dest-dispatch | `dest_dispatch=True` | dispatch |
| Junction + forecast-park | `park="forecast"` | dispatch |
| Junction + max-wait 90s | `max_wait_cap=90` | dispatch |
| Junction + all | the three dispatch knobs together | dispatch |
| Static zoning | `topology="static_zone"` | topology |

**Same people for every configuration.** `make_arrivals()` pre-generates the
passenger stream — a list of `(t_arrive, origin, dest)` — once per scenario;
every `Sim` (the junction-vs-baseline run **and** the strategy sweep) replays
that exact list via the `arrivals=` argument, so the only thing that changes
between runs is the lift logic, not who shows up or when. The stream is
independent of the sim RNG and of topology, so no configuration gets an easier
or harder crowd, and the same config gives identical numbers in both charts.
(Without this, self-scheduled arrivals consume the RNG in a different order and
the two charts disagreed on the very same junction/baseline run.)

The dispatch mechanisms themselves:

| dispatch | `Config` knob | mechanism | hook |
|----------|---------------|-----------|------|
| Collective control | (default planner) | sweep one direction, serve calls in order, reverse at ends | `_plan` / `_needed` |
| Nearest-car | `assign="nearest"` | closest idle lift answers a hall call | `_wake` |
| Destination dispatch | `dest_dispatch=True` | board the tightest destination cluster, not FIFO → fewer stops/trip | `_dest_cluster`, `_service` |
| Forecast parking | `park="forecast"` | idle car drifts to the profile's hot floor (up-peak→lobby, down-peak→top) | `_park_floor`, `_start`, `park` event |
| Static zoning | `topology="static_zone"` | fixed zones, each a bank serving ground + its band; cross-zone trips transfer at the ground | `build_banks` |
| Max-wait cap | `max_wait_cap=<s>` | a call waiting > cap is answered by the next **empty** car ahead of normal order (anti-starvation; empty-only avoids livelock) | `_starved_floors`, `_plan` |

| strategy | `Config` knob | mechanism | hook |
|----------|---------------|-----------|------|
| Collective control | (default planner) | sweep one direction, serve calls in order, reverse at ends | `_plan` / `_needed` |
| Nearest-car | `assign="nearest"` | closest idle lift answers a hall call | `_wake` |
| Destination dispatch | `dest_dispatch=True` | board the tightest destination cluster, not FIFO → fewer stops/trip | `_dest_cluster`, `_service` |
| Forecast parking | `park="forecast"` | idle car drifts to the profile's hot floor (up-peak→lobby, down-peak→top) | `_park_floor`, `_start`, `park` event |
| Static zoning | `topology="static_zone"` | fixed zones, each a bank serving ground + its band; cross-zone trips transfer at the ground | `build_banks` |
| Max-wait cap | `max_wait_cap=<s>` | a call waiting > cap is answered by the next **empty** car ahead of normal order (anti-starvation; empty-only avoids livelock) | `_starved_floors`, `_plan` |

**Parameter tuning.** The one numeric knob, `max_wait_cap`, was swept
(0/45/60/90/120/180 s): **90 s** is the best single value — it cuts the
directional-peak tails hard (up-peak p95 647→150 s) while staying ~neutral on
inter-floor, where forcing empty cars to the oldest call slightly disrupts the
collective sweep. Below ~60 s it over-fires under load; above ~120 s it stops
catching the tail. Topology/fleet (`junctions`, `express_lifts`,
`local_lifts_per_zone`) are held at the junction config so every strategy faces
the same fleet; sweeping those is roadmap item 4. The combined run uses
`max_wait_cap=90`.

Headline findings (DURATION=3000, rate=0.5, identical stream per scenario):
**static zoning** dominates wait / journey / transfers in every scenario (no
sky-lobby transfer to pay — but it is a different building, not a dispatch
tweak). **Destination dispatch** roughly halves up-peak wait (clusters the
lobby crowd by floor) but does nothing in down-peak where every rider shares one
destination (the ground) — it then matches the baseline exactly. **Forecast
parking** helps the directional peaks but *hurts* inter-floor (all idle cars
converge on one predicted-hot floor that the uniform crowd does not want).
**Max-wait cap 90 s** trims the p95 tail at negligible throughput cost.
**All combined** gives the best balanced wait/tail on the junction topology.

---

## 12. File map

| file | role |
|------|------|
| `sim.py` | DES engine: `Config` (incl. strategy knobs §11a), `make_arrivals` (shared stream), banks, BFS routing, lifts, dwell, metrics |
| `traffic.py` | the four situations (OD samplers + `case`/`example`) |
| `plots.py` | plot gallery (per-floor queue, burst, breakdown, box, summary, OD, trade-off, strategy_compare) |
| `run.py` | junction vs baseline → table + plots + `results.csv`; strategy sweep → `strategies.csv` |
| `README.md` | short operator's guide |
| `DESIGN.md` | this document — idea, aim, procedure, roadmap |
