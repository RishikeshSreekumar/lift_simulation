"""
Animated viewer for the junction lift system.

Runs the Junction design and the unrestricted Baseline on the *same* passenger
stream, records a position/queue timeline from each, and animates both
buildings side-by-side: lift cars slide between floors, per-floor queue bars
grow, the junction floor is called out, and you can play / pause / scrub /
change speed.

Two modes:

    python viewer.py --serve               # interactive: tweak time + people
                                            # live in the browser (localhost)
    python viewer.py                       # static file, Up-peak, 1200 s
    python viewer.py "Down-peak (5pm)" 900  # static, pick scenario + duration
    python viewer.py "Up-peak (9am)" 1200 0.8   # ... + arrival rate
    open lift_viewer.html

No new dependencies -- pure Python stdlib + a vanilla-JS/SVG page.
"""

import json
import os
import sys

from sim import Sim, Config, make_arrivals
import traffic

NUM_FLOORS = 31
JUNCTIONS = (15,)
EXPRESS_LIFTS = 4
LOCAL_LIFTS = 3
CAPACITY = 12
ARRIVAL_RATE = 0.5            # passengers / second (whole building), default
SEED = 7

# slider/knob bounds, surfaced in the UI
DUR_MIN, DUR_MAX = 300.0, 3600.0
RATE_MIN, RATE_MAX = 0.1, 3.0

OUT = os.path.dirname(os.path.abspath(__file__))


def cfg(scenario, baseline, duration, rate):
    return Config(num_floors=NUM_FLOORS, junctions=JUNCTIONS,
                  express_lifts=EXPRESS_LIFTS, local_lifts_per_zone=LOCAL_LIFTS,
                  capacity=CAPACITY, arrival_rate=rate,
                  sim_duration=duration, seed=SEED, baseline=baseline,
                  profile=scenario.name)


def record_building(scenario, baseline, duration, rate, arrivals):
    sim = Sim(cfg(scenario, baseline, duration, rate), scenario.sampler,
              arrivals=arrivals)
    metrics = sim.run(record=True)
    rec = sim.rec
    return {
        "lifts": rec.lifts,
        "moves": rec.moves,
        "load": rec.load,
        "queue": {str(f): kf for f, kf in rec.queue.items()},
        "metrics": {
            "throughput": round(metrics["throughput"], 0),
            "wait_mean": round(metrics["wait_mean"], 1),
            "wait_p95": round(metrics["wait_p95"], 1),
            "journey_mean": round(metrics["journey_mean"], 1),
            "transfers_mean": round(metrics["transfers_mean"], 2),
            "left_behind": metrics["left_behind"],
            "utilisation": round(metrics["utilisation"], 2),
            "n": metrics["n"],
        },
    }


def build(scenario, duration, rate):
    # one fixed crowd faced by both buildings -- only the lift logic differs
    arrivals = make_arrivals(cfg(scenario, False, duration, rate),
                             scenario.sampler)
    data = {
        "num_floors": NUM_FLOORS,
        "junctions": list(JUNCTIONS),
        "capacity": CAPACITY,
        "duration": duration,
        "rate": rate,
        "scenario": scenario.name,
        "case": scenario.case,
        "n_arrivals": len(arrivals),
        "buildings": {
            "Junction": record_building(scenario, False, duration, rate,
                                        arrivals),
            "Baseline": record_building(scenario, True, duration, rate,
                                        arrivals),
        },
    }
    return data


def find_scenario(name):
    return next((s for s in traffic.ALL if s.name == name), None)


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def render_html(data, server):
    """Substitute the live data + control config into the page template."""
    return (HTML_TEMPLATE
            .replace("/*DATA*/", json.dumps(data, separators=(",", ":")))
            .replace("/*SCENARIOS*/",
                     json.dumps([s.name for s in traffic.ALL]))
            .replace("/*BOUNDS*/", json.dumps({
                "dur_min": DUR_MIN, "dur_max": DUR_MAX,
                "rate_min": RATE_MIN, "rate_max": RATE_MAX}))
            .replace("/*SERVER*/", "true" if server else "false"))


# ---------------------------------------------------------------------------
# interactive server: re-runs the sim whenever time / rate change
# ---------------------------------------------------------------------------
def serve(host="127.0.0.1", port=8000):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlparse, parse_qs

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass  # quiet

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            if u.path in ("/", "/index.html"):
                first = traffic.ALL[0]
                data = build(first, 1200.0, ARRIVAL_RATE)
                html = render_html(data, server=True).encode()
                self._send(200, html, "text/html; charset=utf-8")
                return
            if u.path == "/api/timeline":
                q = parse_qs(u.query)
                name = q.get("scenario", [traffic.ALL[0].name])[0]
                scenario = find_scenario(name)
                if scenario is None:
                    self._send(400, b'{"error":"unknown scenario"}',
                               "application/json")
                    return
                try:
                    duration = clamp(float(q.get("duration", ["1200"])[0]),
                                     DUR_MIN, DUR_MAX)
                    rate = clamp(float(q.get("rate", [ARRIVAL_RATE])[0]),
                                 RATE_MIN, RATE_MAX)
                except ValueError:
                    self._send(400, b'{"error":"bad params"}',
                               "application/json")
                    return
                data = build(scenario, duration, rate)
                self._send(200, json.dumps(data, separators=(",", ":")).encode(),
                           "application/json")
                return
            self._send(404, b"not found", "text/plain")

    httpd = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}/"
    print(f"lift viewer serving at {url}")
    print("  adjust scenario / duration / arrival-rate live in the page")
    print("  Ctrl-C to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
        httpd.shutdown()


def static_file():
    name = sys.argv[1] if len(sys.argv) > 1 else "Up-peak (9am)"
    duration = float(sys.argv[2]) if len(sys.argv) > 2 else 1200.0
    rate = float(sys.argv[3]) if len(sys.argv) > 3 else ARRIVAL_RATE
    scenario = find_scenario(name)
    if scenario is None:
        print(f"unknown scenario {name!r}; choose from:")
        for s in traffic.ALL:
            print(f"  {s.name!r}")
        sys.exit(1)

    print(f"building timeline: {scenario.name}, {duration:.0f}s, "
          f"rate {rate} pax/s ...")
    data = build(scenario, duration, rate)
    html = render_html(data, server=False)
    path = os.path.join(OUT, "lift_viewer.html")
    with open(path, "w") as f:
        f.write(html)
    kb = len(html) / 1024
    print(f"  {data['n_arrivals']} passengers")
    print(f"wrote {path}  ({kb:.0f} KB)")
    print(f"open it:  open {path}")


def main():
    if "--serve" in sys.argv[1:]:
        serve()
    else:
        static_file()


HTML_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lift system viewer</title>
<style>
  :root {
    --bg:#0e1116; --panel:#171c24; --ink:#e6edf3; --dim:#8b97a6;
    --line:#2a323d; --express:#ff8c42; --local:#4ea1ff; --base:#3fd07d;
    --junction:#ffd23f; --q:#e35d6a;
  }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink);
         font:14px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }
  header { padding:14px 18px; border-bottom:1px solid var(--line); }
  h1 { margin:0 0 2px; font-size:16px; font-weight:600; }
  .sub { color:var(--dim); font-size:12px; }
  .controls { display:flex; align-items:center; gap:14px; flex-wrap:wrap;
              padding:10px 18px; border-bottom:1px solid var(--line);
              position:sticky; top:0; background:var(--bg); z-index:5; }
  .config { display:flex; align-items:center; gap:14px; flex-wrap:wrap;
            padding:10px 18px; border-bottom:1px solid var(--line);
            background:var(--panel); }
  .config label { color:var(--dim); font-size:12px; display:flex;
                  align-items:center; gap:6px; }
  .config .val { color:var(--ink); font-variant-numeric:tabular-nums;
                 min-width:64px; }
  button, select, input[type=number] { background:var(--panel);
    color:var(--ink); border:1px solid var(--line); border-radius:6px;
    padding:6px 12px; font-size:13px; cursor:pointer; }
  input[type=number] { width:84px; cursor:text; }
  button:hover { border-color:var(--dim); }
  button:disabled { opacity:0.5; cursor:default; }
  input[type=range].knob { accent-color:var(--local); width:150px; }
  #scrub { flex:1; min-width:160px; accent-color:var(--local); }
  .clock { font-variant-numeric:tabular-nums; color:var(--dim);
           min-width:120px; }
  .stage { display:flex; gap:18px; padding:18px; align-items:flex-start;
           flex-wrap:wrap; }
  .bld { background:var(--panel); border:1px solid var(--line);
         border-radius:10px; padding:12px 14px 14px; }
  .bld h2 { margin:0 0 2px; font-size:14px; }
  .bld .tag { font-size:11px; color:var(--dim); margin-bottom:8px; }
  .legend { display:flex; gap:14px; flex-wrap:wrap; padding:0 18px 8px;
            color:var(--dim); font-size:12px; }
  .legend i { display:inline-block; width:11px; height:11px; border-radius:2px;
              margin-right:5px; vertical-align:-1px; }
  table.m { border-collapse:collapse; margin-top:10px; width:100%;
            font-variant-numeric:tabular-nums; }
  table.m td { padding:2px 6px; font-size:12px; }
  table.m td:first-child { color:var(--dim); }
  table.m td:last-child { text-align:right; font-weight:600; }
  .live { color:var(--junction); }
  #status { color:var(--junction); font-size:12px; min-width:120px; }
</style>
</head>
<body>
<header>
  <h1>Junction lift system vs unrestricted baseline</h1>
  <div class="sub" id="caption"></div>
</header>
<div class="config" id="config" hidden>
  <label>scenario
    <select id="scenario"></select>
  </label>
  <label>duration
    <input type="range" class="knob" id="dur" step="60">
    <span class="val" id="durVal"></span>
  </label>
  <label>arrival rate
    <input type="range" class="knob" id="rate" step="0.05">
    <span class="val" id="rateVal"></span>
  </label>
  <button id="rebuild">Rebuild</button>
  <span id="status"></span>
</div>
<div class="controls">
  <button id="play">▶ Play</button>
  <input type="range" id="scrub" min="0" max="1000" value="0">
  <span class="clock" id="clock">0 s</span>
  <label class="sub">speed
    <select id="speed">
      <option value="10">10×</option>
      <option value="30" selected>30×</option>
      <option value="60">60×</option>
      <option value="120">120×</option>
    </select>
  </label>
</div>
<div class="legend">
  <span><i style="background:var(--express)"></i>express lift</span>
  <span><i style="background:var(--local)"></i>local lift</span>
  <span><i style="background:var(--base)"></i>baseline lift</span>
  <span><i style="background:var(--junction)"></i>junction floor</span>
  <span><i style="background:var(--q)"></i>people waiting (bar length)</span>
</div>
<div class="stage" id="stage"></div>

<script>
const SCENARIOS = /*SCENARIOS*/;
const BOUNDS = /*BOUNDS*/;
const SERVER = /*SERVER*/;

// ---- geometry (fixed) ------------------------------------------------------
const FH = 15;                 // px per floor
const TOP = 14, BOT = 14;
const SHAFT_W = 16, SHAFT_GAP = 6, BANK_GAP = 14;
const QW = 90;                 // queue-bar zone width
const CAR_H = FH - 3;
const NS = "http://www.w3.org/2000/svg";

// ---- mutable per-timeline state -------------------------------------------
let DATA, NF, JUN, CAP, T_END;
let builds = [], bdataByName = {};
let t = 0, playing = false, last = 0;

function floorY(f) { return TOP + (NF - 1 - f) * FH; }
function svgH() { return TOP + (NF - 1) * FH + BOT; }
function el(tag, attrs) {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  return e;
}

// step-function lookup (queue): last keyframe with kt <= t
function stepAt(kfs, t) {
  let lo = 0, hi = kfs.length - 1, ans = kfs[0][1];
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (kfs[mid][0] <= t) { ans = kfs[mid][1]; lo = mid + 1; }
    else hi = mid - 1;
  }
  return ans;
}
// linear-interp lookup (lift floor)
function lerpAt(kfs, t) {
  if (t <= kfs[0][0]) return kfs[0][1];
  const last = kfs[kfs.length - 1];
  if (t >= last[0]) return last[1];
  let lo = 0, hi = kfs.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (kfs[mid][0] <= t) lo = mid; else hi = mid;
  }
  const a = kfs[lo], b = kfs[hi];
  if (b[0] === a[0]) return b[1];
  const u = (t - a[0]) / (b[0] - a[0]);
  return a[1] + u * (b[1] - a[1]);
}

// ---- build one building's SVG + handles -----------------------------------
function makeBuilding(name, bdata, color) {
  const lifts = bdata.lifts;
  const H = svgH();
  // group lift x positions by bank
  let x = QW + 8, prevBank = null;
  const lx = {};
  for (const L of lifts) {
    if (prevBank !== null && L.bank_i !== prevBank) x += BANK_GAP;
    else if (prevBank !== null) x += SHAFT_GAP;
    lx[L.id] = x;
    x += SHAFT_W;
    prevBank = L.bank_i;
  }
  const W = x + 12;

  const wrap = document.createElement("div");
  wrap.className = "bld";
  const isJ = (name === "Junction");
  wrap.innerHTML = `<h2 style="color:${color}">${name}</h2>
    <div class="tag">${isJ ? "express + local banks, transfers at junction"
                           : "one bank, every lift reaches every floor"}</div>`;
  const svg = el("svg", {width: W, height: H, viewBox: `0 0 ${W} ${H}`});

  // floor guide lines + labels + junction band
  for (let f = 0; f < NF; f++) {
    const y = floorY(f);
    if (JUN.has(f)) {
      svg.appendChild(el("rect", {x:0, y:y - FH/2, width:W, height:FH,
        fill:"var(--junction)", "fill-opacity":0.12}));
    }
    svg.appendChild(el("line", {x1:QW, y1:y + FH/2, x2:W, y2:y + FH/2,
      stroke:"var(--line)", "stroke-width":0.5}));
    if (f % 5 === 0 || JUN.has(f)) {
      const t = el("text", {x:2, y:y + 4, fill: JUN.has(f) ? "var(--junction)"
        : "var(--dim)", "font-size":9});
      t.textContent = JUN.has(f) ? "J" + f : f;
      svg.appendChild(t);
    }
  }

  // shaft backgrounds
  for (const L of lifts) {
    const yTop = floorY(L.hi) - CAR_H/2 - 1;
    const yBot = floorY(L.lo) + CAR_H/2 + 1;
    svg.appendChild(el("rect", {x:lx[L.id], y:yTop, width:SHAFT_W,
      height:yBot - yTop, rx:2, fill:"#0b0e12", stroke:"var(--line)",
      "stroke-width":0.5}));
  }

  // queue bars (one per floor) — start at x=QW going left
  const qbars = [];
  const QMAX = 40;             // people -> full bar
  for (let f = 0; f < NF; f++) {
    const y = floorY(f);
    const r = el("rect", {x:QW, y:y - CAR_H/2, width:0, height:CAR_H, rx:1,
      fill:"var(--q)"});
    svg.appendChild(r);
    qbars.push(r);
  }

  // cars
  const cars = {};
  for (const L of lifts) {
    const fill = isJ ? (L.express ? "var(--express)" : "var(--local)") : color;
    const g = el("g", {});
    const body = el("rect", {x:lx[L.id], y:0, width:SHAFT_W, height:CAR_H,
      rx:2, fill:fill, "fill-opacity":0.30, stroke:fill, "stroke-width":1});
    const loadbar = el("rect", {x:lx[L.id], y:0, width:SHAFT_W, height:0,
      rx:2, fill:fill, "fill-opacity":0.9});
    g.appendChild(body); g.appendChild(loadbar);
    svg.appendChild(g);
    cars[L.id] = {body, loadbar, x:lx[L.id]};
  }
  wrap.appendChild(svg);

  // metrics table
  const m = bdata.metrics;
  const row = (k, v) => `<tr><td>${k}</td><td>${v}</td></tr>`;
  const tbl = document.createElement("table");
  tbl.className = "m";
  tbl.innerHTML =
    row("throughput", m.throughput + " /h") +
    row("wait mean", m.wait_mean + " s") +
    row("wait p95", m.wait_p95 + " s") +
    row("journey mean", m.journey_mean + " s") +
    row("transfers/trip", m.transfers_mean) +
    row("left-behind", m.left_behind) +
    row("utilisation", m.utilisation) +
    `<tr><td>waiting now</td><td class="live" id="now-${name}">0</td></tr>`;
  wrap.appendChild(tbl);

  return {wrap, lifts, cars, qbars, QMAX,
          nowCell: () => document.getElementById("now-" + name)};
}

// ---- render a single frame -------------------------------------------------
function render(t) {
  builds.forEach((b, i) => {
    const name = i === 0 ? "Junction" : "Baseline";
    const bd = bdataByName[name];
    let waiting = 0;
    // queues
    for (let f = 0; f < NF; f++) {
      const kfs = bd.queue[String(f)];
      const q = kfs ? stepAt(kfs, t) : 0;
      waiting += q;
      const w = Math.min(q / b.QMAX, 1) * QW;
      const bar = b.qbars[f];
      bar.setAttribute("x", QW - w);
      bar.setAttribute("width", w);
    }
    // cars
    for (const L of b.lifts) {
      const fl = lerpAt(bd.moves[L.id], t);
      const y = floorY(fl) - CAR_H / 2;
      const car = b.cars[L.id];
      car.body.setAttribute("y", y);
      const load = stepAt(bd.load[L.id], t);
      const lh = (load / CAP) * CAR_H;
      car.loadbar.setAttribute("y", y + (CAR_H - lh));
      car.loadbar.setAttribute("height", lh);
    }
    b.nowCell().textContent = Math.round(waiting);
  });
}

// ---- (re)build the whole stage from a fresh timeline -----------------------
const stage = document.getElementById("stage");
function boot(data) {
  DATA = data;
  NF = data.num_floors; JUN = new Set(data.junctions); CAP = data.capacity;
  T_END = data.duration;
  stage.innerHTML = "";
  builds = [
    makeBuilding("Junction", DATA.buildings.Junction, "var(--local)"),
    makeBuilding("Baseline", DATA.buildings.Baseline, "var(--base)"),
  ];
  for (const b of builds) stage.appendChild(b.wrap);
  bdataByName = {Junction: DATA.buildings.Junction,
                 Baseline: DATA.buildings.Baseline};
  document.getElementById("caption").textContent =
    `${DATA.scenario} — ${DATA.case}  ·  ${DATA.n_arrivals} passengers over `
    + `${T_END.toFixed(0)} s at ${DATA.rate} pax/s  ·  same crowd, both buildings`;
  playing = false;
  playBtn.textContent = "▶ Play";
  setT(0);
}

// ---- transport controls ---------------------------------------------------
const scrub = document.getElementById("scrub");
const clock = document.getElementById("clock");
const playBtn = document.getElementById("play");
const speedSel = document.getElementById("speed");

function setT(v) {
  t = Math.max(0, Math.min(T_END, v));
  scrub.value = (t / T_END) * 1000;
  clock.textContent = t.toFixed(0) + " s";
  render(t);
}
scrub.addEventListener("input", () => setT((scrub.value / 1000) * T_END));
playBtn.addEventListener("click", () => {
  playing = !playing;
  playBtn.textContent = playing ? "⏸ Pause" : "▶ Play";
  if (playing) { last = performance.now(); requestAnimationFrame(loop); }
});
function loop(now) {
  if (!playing) return;
  const dt = (now - last) / 1000;
  last = now;
  setT(t + dt * parseFloat(speedSel.value));
  if (t >= T_END) { playing = false; playBtn.textContent = "▶ Replay"; return; }
  requestAnimationFrame(loop);
}

// ---- config controls (server mode only) ------------------------------------
function setupConfig() {
  const cfgBox = document.getElementById("config");
  cfgBox.hidden = false;
  const scenSel = document.getElementById("scenario");
  for (const s of SCENARIOS) {
    const o = document.createElement("option");
    o.value = s; o.textContent = s;
    if (s === DATA.scenario) o.selected = true;
    scenSel.appendChild(o);
  }
  const durIn = document.getElementById("dur");
  const durVal = document.getElementById("durVal");
  durIn.min = BOUNDS.dur_min; durIn.max = BOUNDS.dur_max;
  durIn.value = DATA.duration;
  const rateIn = document.getElementById("rate");
  const rateVal = document.getElementById("rateVal");
  rateIn.min = BOUNDS.rate_min; rateIn.max = BOUNDS.rate_max;
  rateIn.value = DATA.rate;
  const status = document.getElementById("status");
  const rebuildBtn = document.getElementById("rebuild");

  const showVals = () => {
    durVal.textContent = Math.round(durIn.value) + " s";
    rateVal.textContent = (+rateIn.value).toFixed(2) + " pax/s";
  };
  durIn.addEventListener("input", showVals);
  rateIn.addEventListener("input", showVals);
  showVals();

  async function rebuild() {
    rebuildBtn.disabled = true;
    status.textContent = "running sim…";
    const q = new URLSearchParams({
      scenario: scenSel.value,
      duration: durIn.value,
      rate: rateIn.value,
    });
    try {
      const r = await fetch("api/timeline?" + q.toString());
      if (!r.ok) throw new Error("HTTP " + r.status);
      const data = await r.json();
      boot(data);
      status.textContent = data.n_arrivals + " passengers";
    } catch (e) {
      status.textContent = "error: " + e.message;
    } finally {
      rebuildBtn.disabled = false;
    }
  }
  rebuildBtn.addEventListener("click", rebuild);
  scenSel.addEventListener("change", rebuild);
}

// ---- go --------------------------------------------------------------------
boot(/*DATA*/);
if (SERVER) setupConfig();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    main()
