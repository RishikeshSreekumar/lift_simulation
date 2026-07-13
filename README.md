# Junction-based ("sky-lobby") lift simulation

A discrete-event simulation of a transfer-based lift system, built to the
design in the shared thread. The building is split into vertical zones: an
**express** bank connects the ground to a **junction** (sky-lobby) floor, and
**local** banks serve the floors of each zone. A passenger whose trip crosses
a zone rides a local lift to the junction, **transfers** (a fresh wait), then
continues. Set `baseline=True` to collapse everything into one unrestricted
bank with the same total fleet — the apples-to-apples comparison.

The point of the model (see *What it does / doesn't answer* below): it measures
**passenger experience**, where junctions look *worse* by design. The real
reason sky-lobbies exist — saving shaft/core area — lives outside this model.

## Run

```bash
pip install -r requirements.txt
python run.py
```

Default building: 31 floors, junction at 15, express bank (4 cars, 7 m/s),
two local banks (3 cars each, 2.5 m/s), capacity 12. Edit the constants at the
top of `run.py` / the `Config` defaults in `sim.py`.

## Files

| file | role |
|------|------|
| `sim.py`     | DES engine: Config, banks, BFS routing, lifts, dwell model, metrics |
| `traffic.py` | the four situations (origin-destination samplers + examples) |
| `plots.py`   | the plot gallery |
| `run.py`     | runs junction vs baseline across all situations; table + plots + CSV |

## How it works (model)

- **Discrete-event**: a heap of `(time, …)` events (person arrives, lift
  reaches a stop, dwell finishes); the clock jumps event to event.
- **Banks & routing**: express serves `{ground} ∪ junctions`; each local bank
  serves one contiguous zone. A trip is decomposed into single-bank **legs** by
  a fewest-transfer BFS over the bank graph; transfers fall on the junctions
  (the only shared floors). A transfer re-queues the passenger in the next
  bank — modelled as a fresh wait, which is what it is.
- **Dispatch**: collective control (the classic elevator algorithm) — sweep in
  one direction serving car/hall calls, reverse when nothing is ahead, park
  when idle and wake on a new call.
- **Motion**: trapezoidal velocity (accelerate → cruise → decelerate); short
  hops stay triangular, long express runs reach top speed. Express has the
  higher `v_max`.
- **Dwell** at each stop:
  `T = door_open + n_out·t_alight + n_in·t_board·(1 + α·load_factor) + door_close`
  — boarding into a full car is slower (`α` crowding term). Capacity is the
  *effective* cap (~80% of rated); riders who can't fit are **left behind** and
  counted.

## The four situations (in `traffic.py`)

Each carries a `case` and a concrete `example`, printed on run.

| situation | crowd shape | why it stresses the junction |
|-----------|-------------|------------------------------|
| **Up-peak (9am)** | ~85% board at ground, ride up | high-zone riders all funnel ground→express→**sky-lobby transfer**→local; the sky lobby is batch-fed |
| **Down-peak (5pm)** | ~85% upper floors → ground | two queues in series; the sky-lobby queue is fed in lumps as each local unloads |
| **Inter-floor (midday)** | uniform point-to-point | in-zone trips need no transfer; cross-zone ones route through the junction |
| **Lunch (two-way + cross-zone)** | ground↔upper both ways + desk-to-desk | the most **transfers per trip** |

`plots/od_matrix.png` draws each situation's origin→destination matrix so you
can see the imbalance.

## Output metrics (per run)

throughput (pax/h) · wait mean & p95 (summed across legs) · in-vehicle time ·
journey time (door-to-door) · transfers/trip · left-behind events ·
lift utilisation · **per-floor time-weighted queue** (the "how many people on
each floor" answer, junction called out).

## The plot gallery

| plot | type | question |
|------|------|----------|
| `per_floor_queue` | line ×4 | **headline** — where do people pile up? |
| `junction_burst` | step | the sky-lobby queue fed in lumps (burstiness) |
| `journey_breakdown` | stacked bar | journey = queue wait + ride time |
| `wait_box` | box | the upper tail the mean hides |
| `summary_bars` | bar ×4 | throughput / transfers / left-behind / utilisation |
| `od_matrix` | heatmap ×4 | each situation's crowd |
| `tradeoff` | scatter | journey time vs throughput |

### What the runs show

- **`per_floor_queue`**: the junction floor (15) is a red spike in *every*
  situation while the baseline stays flat there — the transfer point becomes
  the queue hot-spot.
- **`junction_burst`** (up-peak): floor 15 sawtooths (fills, then dumps a
  carful when an express arrives) while an ordinary floor trickles smoothly
  near zero. That burstiness is the junction's core weakness.
- Junction journey time is consistently **higher** (e.g. up-peak ≈ 300 s vs
  185 s baseline; inter-floor ≈ 225 s vs 85 s) — that gap *is* the transfer
  friction, measured. Transfers run ≈ 0.5/trip (about half the trips cross a
  zone).
- The baseline shows **higher utilisation** yet **lower wait**: one tall bank
  works its lifts harder per trip, but the passenger never pays a second queue.

## What it does and does not answer  *(keep honest)*

The model optimises **passenger experience**, on which a junction system loses
— it is measuring exactly the transfer friction junctions add. But sky-lobbies
exist to **save shafts and core area** in tall buildings, a benefit *outside*
this model. The decision question isn't "do junctions cut wait" (they don't)
but "for a fixed shaft/core budget, what journey time can the layout buy" —
which needs a cost/floor-area dimension added.

Caveats: results can flip under a different dispatch policy (e.g. destination
dispatch); Poisson arrivals understate real burstiness (the regime junctions
handle worst); without calibration the numbers are qualitative intuition, not
figures to quote.

## Extensions (from the design)

cost/core-area objective · destination-dispatch vs collective · batch /
time-varying arrival traces · double-deck or multi-car lifts · per-second CSV
trace for animation (the queue trace is already captured in `metrics["trace"]`).
