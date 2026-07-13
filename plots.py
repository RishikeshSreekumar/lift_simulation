"""
Plots for the junction-vs-baseline comparison. Each view answers a different
question about the transfer-based design.

    per_floor_queue   line     where do people pile up? (the headline)
    junction_burst    step     the sky-lobby is batch-fed -> bursty queue
    journey_breakdown bar      what is journey time made of (wait vs ride)?
    wait_box          box      the tail the mean hides
    summary_bars      bar      throughput / transfers / left-behind / util
    od_matrix         heatmap  what each situation's crowd looks like
    tradeoff          scatter  journey time vs throughput
"""

import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

MODES = ["Junction", "Baseline"]
MCOL = {"Junction": "#d62728", "Baseline": "#5b8def"}


def _save(fig, plots, fname):
    fig.savefig(os.path.join(plots, fname), dpi=120, bbox_inches="tight")
    plt.close(fig)


# ---- 1. per-floor average queue (headline) --------------------------------
def per_floor_queue(res, junctions, fname, plots):
    scs = list(res.keys())
    fig, axes = plt.subplots(2, 2, figsize=(14, 9), sharex=True)
    for ax, sc in zip(axes.flat, scs):
        for mode in MODES:
            q = res[sc][mode]["floor_avg_q"]
            ax.plot(range(len(q)), q, label=mode, color=MCOL[mode], lw=2)
        for j in junctions:
            ax.axvline(j, color="k", ls="--", alpha=0.4)
            ax.text(j, ax.get_ylim()[1], " junction", fontsize=8,
                    va="top", rotation=90, alpha=0.6)
        ax.set_title(sc, fontsize=11)
        ax.grid(alpha=0.3)
        ax.legend(fontsize=9)
    for ax in axes[-1]:
        ax.set_xlabel("floor")
    for ax in axes[:, 0]:
        ax.set_ylabel("avg people waiting (time-weighted)")
    fig.suptitle("People waiting on each floor -- the junction floor becomes "
                 "a queue hot-spot", fontsize=13)
    fig.tight_layout()
    _save(fig, plots, fname)


# ---- 2. junction burstiness (time trace) ----------------------------------
def junction_burst(trace, junction, normal, fname, plots):
    fig, ax = plt.subplots(figsize=(12, 5))
    for f, col, lbl in [(junction, "#d62728", f"junction floor {junction}"),
                        (normal, "#2ca02c", f"ordinary floor {normal}"),
                        (0, "#5b8def", "ground floor 0")]:
        if f not in trace:
            continue
        ts = np.array([t for t, _ in trace[f]]) / 60.0
        qs = [q for _, q in trace[f]]
        ax.step(ts, qs, where="post", color=col, lw=1.3, label=lbl)
    ax.set_xlabel("time (min)")
    ax.set_ylabel("people waiting")
    ax.set_title("Why junctions bottleneck: the sky-lobby queue is fed in "
                 "lumps (a carful at a time)\nUp-peak, junction system")
    ax.legend()
    ax.grid(alpha=0.3)
    _save(fig, plots, fname)


# ---- 3. journey breakdown (stacked bar) -----------------------------------
def journey_breakdown(res, fname, plots):
    scs = list(res.keys())
    x = np.arange(len(scs))
    w = 0.36
    fig, ax = plt.subplots(figsize=(13, 6))
    for i, mode in enumerate(MODES):
        wait = np.array([res[sc][mode]["wait_mean"] for sc in scs])
        ride = np.array([res[sc][mode]["inveh_mean"] for sc in scs])
        off = (i - 0.5) * w
        ax.bar(x + off, wait, w, color=MCOL[mode], alpha=0.95,
               label=f"{mode} -- waiting (incl. transfers)")
        ax.bar(x + off, ride, w, bottom=wait, color=MCOL[mode], alpha=0.45,
               hatch="//", label=f"{mode} -- in vehicle")
    ax.set_xticks(x)
    ax.set_xticklabels(scs, rotation=15, ha="right")
    ax.set_ylabel("seconds")
    ax.set_title("Journey time = queue wait + ride time\n"
                 "(junction bars are taller: the transfer wait is the price)")
    ax.legend(ncol=2, fontsize=9)
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    _save(fig, plots, fname)


# ---- 4. wait distribution (box) -------------------------------------------
def wait_box(res, fname, plots):
    scs = list(res.keys())
    fig, axes = plt.subplots(1, len(scs), figsize=(4.5 * len(scs), 5),
                             sharey=True)
    for ax, sc in zip(axes, scs):
        data = [res[sc][m]["waits"] for m in MODES]
        bp = ax.boxplot(data, labels=MODES, patch_artist=True, widths=0.6,
                        showfliers=True)
        for patch, m in zip(bp["boxes"], MODES):
            patch.set_facecolor(MCOL[m])
            patch.set_alpha(0.6)
        ax.set_title(sc, fontsize=10)
        ax.tick_params(axis="x", rotation=15)
        ax.grid(axis="y", alpha=0.3)
    axes[0].set_ylabel("wait (s)")
    fig.suptitle("Wait-time distribution: the junction adds a fat upper tail",
                 fontsize=13)
    fig.tight_layout()
    _save(fig, plots, fname)


# ---- 5. summary bars (4 metrics) ------------------------------------------
def summary_bars(res, fname, plots):
    scs = list(res.keys())
    metrics = [("throughput", "Throughput (pax/h)"),
               ("transfers_mean", "Transfers / trip"),
               ("left_behind", "Left-behind events"),
               ("utilisation", "Lift utilisation")]
    fig, axes = plt.subplots(2, 2, figsize=(13, 8))
    x = np.arange(len(scs))
    w = 0.36
    for ax, (key, title) in zip(axes.flat, metrics):
        for i, mode in enumerate(MODES):
            vals = [res[sc][mode][key] for sc in scs]
            ax.bar(x + (i - 0.5) * w, vals, w, color=MCOL[mode], label=mode)
        ax.set_xticks(x)
        ax.set_xticklabels(scs, rotation=15, ha="right", fontsize=8)
        ax.set_title(title)
        ax.grid(axis="y", alpha=0.3)
        ax.legend(fontsize=8)
    fig.suptitle("System-level metrics: junction vs unrestricted baseline",
                 fontsize=13)
    fig.tight_layout()
    _save(fig, plots, fname)


# ---- 6. OD matrices (the situations) --------------------------------------
def od_matrix(samples, nf, fname, plots):
    scs = list(samples.keys())
    fig, axes = plt.subplots(1, len(scs), figsize=(5 * len(scs), 4.6))
    for ax, sc in zip(axes, scs):
        M = np.zeros((nf, nf))
        for o, d in samples[sc]:
            M[d, o] += 1                       # rows=dest, cols=origin
        im = ax.imshow(M, origin="lower", aspect="auto", cmap="magma_r")
        ax.set_title(sc, fontsize=10)
        ax.set_xlabel("origin floor")
        ax.set_ylabel("dest floor")
    fig.suptitle("Each situation's origin-destination crowd "
                 "(bright = popular floor pair)", fontsize=13)
    fig.colorbar(im, ax=axes, label="passengers", fraction=0.025)
    _save(fig, plots, fname)


# ---- 7. trade-off scatter --------------------------------------------------
def tradeoff(res, fname, plots):
    fig, ax = plt.subplots(figsize=(9, 7))
    for sc in res:
        for mode in MODES:
            m = res[sc][mode]
            ax.scatter(m["throughput"], m["journey_mean"], s=180,
                       color=MCOL[mode], edgecolor="k", zorder=3)
            ax.annotate(f"{sc.split()[0]}", (m["throughput"], m["journey_mean"]),
                        xytext=(6, 4), textcoords="offset points", fontsize=8)
    for mode in MODES:
        ax.scatter([], [], color=MCOL[mode], label=mode, s=120)
    ax.set_xlabel("throughput (passengers / hour handled)")
    ax.set_ylabel("mean journey time (s)")
    ax.set_title("Speed vs handling: baseline (blue) sits lower-left "
                 "(faster) at similar throughput;\njunction (red) trades "
                 "journey time away")
    ax.legend()
    ax.grid(alpha=0.3)
    _save(fig, plots, fname)


# ---- 8. operating-strategy comparison -------------------------------------
def strategy_compare(res_s, labels, fname, plots):
    """Grouped bars: every strategy side by side, per scenario, per metric.

    res_s[scenario][label] -> metrics dict.  `labels` fixes bar order.
    """
    scs = list(res_s.keys())
    metrics = [("wait_mean", "Mean wait (s)"),
               ("wait_p95", "Wait p95 -- the tail (s)"),
               ("journey_mean", "Mean journey (s)"),
               ("throughput", "Throughput (pax/h)")]
    cols = plt.get_cmap("tab10").colors
    fig, axes = plt.subplots(2, 2, figsize=(15, 9))
    x = np.arange(len(scs))
    w = 0.8 / len(labels)
    for ax, (key, title) in zip(axes.flat, metrics):
        for i, lab in enumerate(labels):
            vals = [res_s[sc][lab][key] for sc in scs]
            off = (i - (len(labels) - 1) / 2) * w
            ax.bar(x + off, vals, w, color=cols[i % len(cols)], label=lab)
        ax.set_xticks(x)
        ax.set_xticklabels([s.split()[0] for s in scs], fontsize=9)
        ax.set_title(title)
        ax.grid(axis="y", alpha=0.3)
    handles, lbls = axes.flat[0].get_legend_handles_labels()
    fig.legend(handles, lbls, loc="upper center", ncol=len(labels),
               fontsize=9, bbox_to_anchor=(0.5, 1.02))
    fig.suptitle("Operating configurations compared -- topology + dispatch, "
                 "all on the same passenger stream", fontsize=13, y=0.97)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    _save(fig, plots, fname)
