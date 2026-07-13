"""
Run the junction (sky-lobby) lift system against the unrestricted baseline
across every traffic situation, print a table, and render the plot gallery.

    python run.py

Outputs (plots/):
    per_floor_queue.png    people waiting on each floor (headline)
    junction_burst.png     the sky-lobby queue fed in lumps
    journey_breakdown.png  wait vs ride time per situation
    wait_box.png           wait distribution / tails
    summary_bars.png       throughput / transfers / left-behind / utilisation
    od_matrix.png          each situation's origin-destination crowd
    tradeoff.png           journey time vs throughput
    results.csv            raw numbers
"""

import csv
import os

from sim import Sim, Config, make_arrivals
import traffic
import plots

NUM_FLOORS = 31
JUNCTIONS = (15,)
ARRIVAL_RATE = 0.5          # passengers/sec (whole building)
DURATION = 3000.0
SEED = 7

OUT = os.path.dirname(os.path.abspath(__file__))
PLOTS = os.path.join(OUT, "plots")
KEYS = ["throughput", "wait_mean", "wait_p95", "inveh_mean", "journey_mean",
        "journey_p95", "transfers_mean", "left_behind", "utilisation"]


def cfg_for(scenario, baseline):
    return Config(num_floors=NUM_FLOORS, junctions=JUNCTIONS,
                  express_lifts=4, local_lifts_per_zone=3, capacity=12,
                  arrival_rate=ARRIVAL_RATE, sim_duration=DURATION,
                  seed=SEED, baseline=baseline, profile=scenario.name)


# Every operating configuration on one axis, each an override on the junction
# default. A label names the TOPOLOGY (which building) and the DISPATCH (how the
# lifts are controlled). "Junction (collective)" is the original behaviour;
# "Baseline (1 bank)" and "Static zoning" are different buildings on that same
# default dispatch; the middle four are dispatch tweaks on the junction.
STRATEGIES = [
    ("Baseline (1 bank)",       {"baseline": True}),
    ("Junction (collective)",   {}),
    ("Junction + dest-dispatch", {"dest_dispatch": True}),
    ("Junction + forecast-park", {"park": "forecast"}),
    ("Junction + max-wait 90s", {"max_wait_cap": 90.0}),
    ("Junction + all",          {"dest_dispatch": True, "park": "forecast",
                                 "max_wait_cap": 90.0}),
    ("Static zoning",           {"topology": "static_zone"}),
]


def cfg_strategy(scenario, overrides):
    return Config(num_floors=NUM_FLOORS, junctions=JUNCTIONS,
                  express_lifts=4, local_lifts_per_zone=3, capacity=12,
                  arrival_rate=ARRIVAL_RATE, sim_duration=DURATION,
                  seed=SEED, profile=scenario.name, **overrides)


def run_strategies():
    """Run every strategy across every scenario; print table, write CSV, plot."""
    res_s = {}
    for sc in traffic.ALL:
        print(f"\n=== strategies: {sc.name} ===")
        res_s[sc.name] = {}
        # one fixed passenger stream for this scenario -> identical people for
        # every strategy; only the lift logic changes between runs.
        arrivals = make_arrivals(cfg_strategy(sc, {}), sc.sampler)
        for label, ov in STRATEGIES:
            m = Sim(cfg_strategy(sc, ov), sc.sampler, arrivals=arrivals).run()
            res_s[sc.name][label] = m
            print(f"    {label:22s} thru={m['throughput']:5.0f}/h  "
                  f"wait={m['wait_mean']:6.1f}s (p95 {m['wait_p95']:6.1f})  "
                  f"journey={m['journey_mean']:6.1f}s  "
                  f"transfers={m['transfers_mean']:.2f}  "
                  f"left-behind={m['left_behind']:3d}  "
                  f"util={m['utilisation']:.2f}")
    path = os.path.join(OUT, "strategies.csv")
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["scenario", "strategy"] + KEYS)
        for sc in res_s:
            for label, _ in STRATEGIES:
                m = res_s[sc][label]
                w.writerow([sc, label] + [f"{m[k]:.2f}" for k in KEYS])
    print(f"\nwrote {path}")
    labels = [label for label, _ in STRATEGIES]
    plots.strategy_compare(res_s, labels, "strategy_compare.png", PLOTS)
    print(f"wrote strategy_compare.png to {PLOTS}/")


def run_all():
    res = {}
    burst_trace = None
    for sc in traffic.ALL:
        print(f"\n=== {sc.name} ===\n{sc.case}\n  e.g. {sc.example}")
        res[sc.name] = {}
        # same pre-generated crowd for both modes (and the same one the strategy
        # sweep uses), so every number in the repo is on the identical stream.
        arrivals = make_arrivals(cfg_for(sc, False), sc.sampler)
        for mode, baseline in [("Junction", False), ("Baseline", True)]:
            sim = Sim(cfg_for(sc, baseline), sc.sampler, arrivals=arrivals)
            watch = [0, 7, JUNCTIONS[0]] if (mode == "Junction"
                                             and sc.name.startswith("Up")) else []
            m = sim.run(watch=watch)
            res[sc.name][mode] = m
            if watch:
                burst_trace = m["trace"]
            print(f"    {mode:9s} thru={m['throughput']:5.0f}/h  "
                  f"wait={m['wait_mean']:6.1f}s (p95 {m['wait_p95']:6.1f})  "
                  f"journey={m['journey_mean']:6.1f}s  "
                  f"transfers={m['transfers_mean']:.2f}  "
                  f"left-behind={m['left_behind']:3d}  "
                  f"util={m['utilisation']:.2f}")
    return res, burst_trace


def sample_od(n=4000):
    samples = {}
    import random
    for sc in traffic.ALL:
        rng = random.Random(99)
        cfg = cfg_for(sc, False)
        samples[sc.name] = [sc.sampler(rng, cfg) for _ in range(n)]
    return samples


def write_csv(res):
    path = os.path.join(OUT, "results.csv")
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["scenario", "mode"] + KEYS)
        for sc in res:
            for mode in plots.MODES:
                m = res[sc][mode]
                w.writerow([sc, mode] + [f"{m[k]:.2f}" for k in KEYS])
    print(f"\nwrote {path}")


def main():
    os.makedirs(PLOTS, exist_ok=True)
    res, burst = run_all()

    plots.per_floor_queue(res, JUNCTIONS, "per_floor_queue.png", PLOTS)
    if burst:
        plots.junction_burst(burst, JUNCTIONS[0], 7, "junction_burst.png", PLOTS)
    plots.journey_breakdown(res, "journey_breakdown.png", PLOTS)
    plots.wait_box(res, "wait_box.png", PLOTS)
    plots.summary_bars(res, "summary_bars.png", PLOTS)
    plots.od_matrix(sample_od(), NUM_FLOORS, "od_matrix.png", PLOTS)
    plots.tradeoff(res, "tradeoff.png", PLOTS)

    write_csv(res)
    npng = len([f for f in os.listdir(PLOTS) if f.endswith(".png")])
    print(f"wrote {npng} plots to {PLOTS}/")

    run_strategies()


if __name__ == "__main__":
    main()
