"use strict";
/* Archive Protocol reading-room demo.
   In-browser simulation mirroring CONTRACT.md; bench numbers are authoritative.
   Zero external resources. Deterministic per (scenario, seed); policy replays
   identical seeded demand. */

var N_ITEMS = 48, N_REQUESTS = 90, N_ARCHIVISTS = 2, N_RESTORERS = 1;
var FRAGILE_AT = 0.7, RESTORE_BELOW = 0.45, MAX_TICK = 900;

function mulberry32(seed) {
  var a = seed >>> 0;
  return function () {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    var t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function generateDemand(scenario, seed) {
  var rnd = mulberry32(seed * 7919 + scenario.length * 131);
  var fragileFrac = scenario === "fragile_heavy" ? 0.7 : 0.25;
  var items = [];
  for (var i = 0; i < N_ITEMS; i++) {
    var fragile = rnd() < fragileFrac;
    items.push({
      id: "A-" + String(i + 1).padStart(3, "0"),
      fragility: fragile ? 0.7 + rnd() * 0.3 : rnd() * 0.69,
      condition: 0.45 + rnd() * 0.5,
      depth: 1 + Math.floor(rnd() * 5),
      digitised: false, state: "stacks", provenance: []
    });
  }
  // Popularity ranks shuffled once, so demand shape is scenario-driven.
  var ranks = items.map(function (_, i) { return i; });
  for (var s = ranks.length - 1; s > 0; s--) {
    var j = Math.floor(rnd() * (s + 1)), tmp = ranks[s]; ranks[s] = ranks[j]; ranks[j] = tmp;
  }
  function pickItem() {
    if (scenario === "popular") {
      if (rnd() < 0.82) return ranks[Math.floor(rnd() * 5)];
      return Math.floor(rnd() * N_ITEMS);
    }
    // Zipf-ish over ranks: most items untouched under rare access.
    var u = rnd(), acc = 0, total = 0, w = [];
    for (var r = 0; r < N_ITEMS; r++) { w.push(1 / Math.pow(r + 1, 1.1)); total += w[r]; }
    for (var k = 0; k < N_ITEMS; k++) { acc += w[k] / total; if (u <= acc) return ranks[k]; }
    return ranks[N_ITEMS - 1];
  }
  var requests = [];
  for (var q = 0; q < N_REQUESTS; q++) {
    var arrival;
    if (scenario === "bursty") {
      var burst = Math.floor(q / 15);
      arrival = burst * 34 + Math.floor(rnd() * 4);
    } else if (scenario === "popular") {
      arrival = Math.floor(rnd() * 150);
    } else {
      arrival = Math.floor(rnd() * 220);
    }
    requests.push({
      n: q + 1, itemIdx: pickItem(), arrival: arrival,
      reader: "Reader " + (1 + Math.floor(rnd() * 12))
    });
  }
  requests.sort(function (a, b) { return a.arrival - b.arrival || a.n - b.n; });
  return { items: items, requests: requests };
}

function freshState(policy, scenario, seed) {
  var demand = generateDemand(scenario, seed);
  return {
    policy: policy, scenario: scenario, seed: seed,
    tick: 0, items: demand.items, pending: demand.requests.slice(),
    waiting: [], reading: [], restoreQueue: [], provenance: [],
    archivists: Array.from({ length: N_ARCHIVISTS }, function (_, i) {
      return { name: "Archivist " + (i + 1), job: null, remaining: 0, total: 0 };
    }),
    restorers: Array.from({ length: N_RESTORERS }, function (_, i) {
      return { name: "Restorer " + (i + 1), job: null, remaining: 0, total: 0 };
    }),
    latencies: [], fulfilled: 0, cost: 0, handling: 0,
    digitisedCount: 0, restorations: 0, done: false,
    demandFingerprint: demand.requests.slice(0, 6).map(function (r) {
      return demand.items[r.itemIdx].id + "@" + r.arrival;
    }).join(", ")
  };
}

function logProv(st, item, event) {
  var entry = "tick " + st.tick + " · " + item.id + " · " + event;
  item.provenance.push(entry);
  st.provenance.unshift(entry);
  if (st.provenance.length > 14) st.provenance.pop();
}

function wear(item, amount) {
  item.condition = Math.max(0, Math.min(1, item.condition - amount));
}

function maybeQueueRestoration(st, item) {
  if (st.policy === "hot") return; // hot: no restoration queue (stated in UI)
  if (item.condition < RESTORE_BELOW && item.state === "stacks" &&
      st.restoreQueue.indexOf(item) === -1) {
    item.state = "restore-queued";
    st.restoreQueue.push(item);
    logProv(st, item, "condition " + Math.round(item.condition * 100) +
      "% — entered restoration queue (backlog " + st.restoreQueue.length + ")");
  }
}

function deliver(st, req, how) {
  st.fulfilled++;
  st.latencies.push(st.tick - req.arrival);
  var item = st.items[req.itemIdx];
  if (how === "digital") {
    logProv(st, item, "served digitally to " + req.reader + " (zero wear)");
    return;
  }
  item.state = "reading";
  st.reading.push({ item: item, reader: req.reader, remaining: 6, how: how });
}

function step(st) {
  if (st.done) return;
  st.tick++;
  // Standing cost every tick.
  st.cost += st.policy === "hot" ? N_ITEMS * 0.06 : N_ITEMS * 0.008;

  // Arrivals.
  while (st.pending.length && st.pending[0].arrival <= st.tick) {
    st.waiting.push(st.pending.shift());
  }

  // Reading room returns.
  st.reading = st.reading.filter(function (r) {
    if (--r.remaining > 0) return true;
    r.item.state = "stacks";
    logProv(st, r.item, "returned to stacks by " + r.reader +
      " (condition " + Math.round(r.item.condition * 100) + "%)");
    maybeQueueRestoration(st, r.item);
    return false;
  });

  // Restoration work.
  st.restorers.forEach(function (w) {
    if (w.job) {
      if (--w.remaining <= 0) {
        var item = w.job; w.job = null;
        item.condition = Math.min(1, item.condition + 0.45);
        item.state = "stacks"; st.restorations++;
        logProv(st, item, "restoration complete, condition " +
          Math.round(item.condition * 100) + "%");
      }
    } else if (st.restoreQueue.length) {
      w.job = st.restoreQueue.shift();
      w.job.state = "restoring"; w.total = w.remaining = 12;
      st.cost += 10;
      logProv(st, w.job, "restoration started by " + w.name);
    }
  });

  // Serve waiting slips.
  if (st.policy === "hot") {
    // No archivist bottleneck: everything near-instant, wear every access.
    var stillHot = [];
    st.waiting.forEach(function (req) {
      var item = st.items[req.itemIdx];
      if (item.state === "reading") { stillHot.push(req); return; }
      st.handling++; st.cost += 0.5;
      wear(item, 0.03 * (0.5 + item.fragility));
      logProv(st, item, "hot access by " + req.reader + " (wear applied, no restoration queue)");
      deliver(st, req, "hot");
    });
    st.waiting = stillHot;
  } else {
    // Digital copies are served at the desk without an archivist.
    st.waiting = st.waiting.filter(function (req) {
      var item = st.items[req.itemIdx];
      if (st.policy === "archive" && item.digitised) {
        st.cost += 0.1; deliver(st, req, "digital"); return false;
      }
      return true;
    });
    // Archivists fetch physical items whose slip is waiting and item is free.
    st.archivists.forEach(function (w) {
      if (w.job) {
        if (--w.remaining <= 0) {
          var job = w.job; w.job = null;
          var item = st.items[job.req.itemIdx];
          if (job.digitising) {
            item.digitised = true; st.digitisedCount++;
            logProv(st, item, "digitised on first retrieval (extra latency + cost, once)");
          }
          deliver(st, job.req, "physical");
        }
        return;
      }
      var idx = st.waiting.findIndex(function (req) {
        return st.items[req.itemIdx].state === "stacks";
      });
      if (idx === -1) return;
      var req = st.waiting.splice(idx, 1)[0];
      var it = st.items[req.itemIdx];
      var fragile = it.fragility >= FRAGILE_AT;
      var digitising = st.policy === "archive" && !it.digitised;
      var duration = 2 + it.depth + (fragile ? 3 : 0) + (digitising ? 4 : 0);
      it.state = "fetching";
      st.handling++;
      st.cost += 2 + it.depth + (digitising ? 8 : 0);
      wear(it, fragile ? 0.015 : 0.045 * (0.5 + it.fragility));
      logProv(st, it, (fragile ? "supervised handling" : "unsupervised handling") +
        " — fetched by " + w.name + " for " + req.reader +
        " (stack depth " + it.depth + ")");
      w.job = { req: req, digitising: digitising };
      w.total = w.remaining = duration;
    });
  }

  if ((st.fulfilled >= N_REQUESTS && !st.reading.length &&
       !st.restoreQueue.length && st.restorers.every(function (w) { return !w.job; })) ||
      st.tick >= MAX_TICK) {
    st.done = true;
  }
}

function metrics(st) {
  var lat = st.latencies.slice().sort(function (a, b) { return a - b; });
  var mean = lat.length ? lat.reduce(function (a, b) { return a + b; }, 0) / lat.length : 0;
  var p95 = lat.length ? lat[Math.min(lat.length - 1, Math.floor(0.95 * lat.length))] : 0;
  var conds = st.items.map(function (i) { return i.condition; });
  return {
    meanLatency: mean, p95: p95, cost: st.cost,
    meanCond: conds.reduce(function (a, b) { return a + b; }, 0) / conds.length,
    minCond: Math.min.apply(null, conds)
  };
}

/* ---------- rendering ---------- */
var $ = function (id) { return document.getElementById(id); };
var state = null, timer = null;

function esc(s) { return String(s).replace(/[&<>"]/g, function (c) {
  return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }

function badge(text, cls) { return '<span class="badge ' + (cls || "") + '">' + esc(text) + "</span>"; }

function render() {
  var st = state, m = metrics(st);
  $("demandNote").textContent =
    "Identical seeded demand for every policy: scenario “" + st.scenario + "”, seed " +
    st.seed + ", " + N_ITEMS + " items, " + N_REQUESTS + " request slips. First slips: " +
    st.demandFingerprint + ". Switching policy replays this exact demand.";
  $("stacksHint").textContent = "(" + N_ITEMS + " items, tick " + st.tick + ")";

  var cells = [
    ["Tick", st.tick, st.done ? "run finished" : "simulation time"],
    ["Fulfilled slips", st.fulfilled + " / " + N_REQUESTS,
      (N_REQUESTS - st.fulfilled) + " unfulfilled so far"],
    ["Mean latency", m.meanLatency.toFixed(1) + " ticks", "slip arrival to reader"],
    ["p95 latency", m.p95 + " ticks", "95% of slips served within this"],
    ["Total cost", m.cost.toFixed(1) + " units",
      st.policy === "hot" ? "mostly standing cost" : "standing + retrieval + digitise + restore"],
    ["Mean condition", Math.round(m.meanCond * 100) + "%", "across the collection"],
    ["Worst condition", Math.round(m.minCond * 100) + "%",
      m.minCond < RESTORE_BELOW ? "below the 45% restoration threshold" : "above the 45% threshold"],
    ["Digitised items", st.digitisedCount + " / " + N_ITEMS,
      st.policy === "archive" ? "served digitally afterwards, zero wear" : "digitisation off in this policy"],
    ["Restorations done", st.restorations,
      st.policy === "hot" ? "hot storage has no restoration queue" : "completed by the restorer"],
    ["Restoration backlog", st.restoreQueue.length + " waiting",
      st.restoreQueue.length ? "backlog is reported, never hidden" : "queue is empty"],
    ["Handling events", st.handling, "each appends to provenance"],
    ["Slips waiting", st.waiting.length, st.pending.length + " not yet arrived"]
  ];
  $("counterGrid").innerHTML = cells.map(function (c) {
    return '<div class="cell"><dt>' + esc(c[0]) + "</dt><dd>" + esc(c[1]) +
      "<small>" + esc(c[2]) + "</small></dd></div>";
  }).join("");

  $("statusLine").textContent = st.done
    ? "Run finished at tick " + st.tick + ": " + st.fulfilled + " of " + N_REQUESTS +
      " slips fulfilled, mean latency " + m.meanLatency.toFixed(1) + " ticks, total cost " +
      m.cost.toFixed(1) + " units, mean condition " + Math.round(m.meanCond * 100) +
      "%, " + st.digitisedCount + " items digitised, restoration backlog " +
      st.restoreQueue.length + ". Switch policy to replay the same demand."
    : "Tick " + st.tick + ": " + st.fulfilled + " of " + N_REQUESTS + " slips fulfilled, " +
      st.waiting.length + " waiting, " + st.reading.length + " in the reading room, " +
      "restoration backlog " + st.restoreQueue.length + ".";

  $("stackGrid").innerHTML = st.items.map(function (it) {
    var pct = Math.round(it.condition * 100);
    var badges = "";
    if (it.fragility >= FRAGILE_AT) badges += badge("fragile", "fragile");
    if (it.digitised) badges += badge("digitised", "digital");
    if (it.state === "fetching") badges += badge("fetching");
    if (it.state === "reading") badges += badge("in reading room");
    if (it.state === "restoring") badges += badge("restoring", "restore");
    if (it.state === "restore-queued") badges += badge("queued for restoration", "restore");
    var cls = it.state + (it.digitised ? " digitised" : "");
    var barCls = pct < 45 ? "low" : pct < 65 ? "mid" : "";
    return '<div class="spine ' + cls + '" role="img" aria-label="Item ' + it.id +
      ", fragility " + it.fragility.toFixed(2) + ", condition " + pct +
      " percent, stack depth " + it.depth + ", status " + it.state +
      (it.digitised ? ", digitised" : "") + '">' +
      '<span class="id">' + it.id + "</span>" +
      '<span class="meta">depth ' + it.depth + " · fragility " + it.fragility.toFixed(2) +
      " · condition " + pct + "%</span>" +
      '<span class="badges">' + badges + "</span>" +
      '<span class="condbar"><i class="' + barCls + '" style="width:' + pct + '%"></i></span></div>';
  }).join("");

  $("slipList").innerHTML = st.waiting.length
    ? st.waiting.slice(0, 10).map(function (r) {
        return "<li>Slip #" + r.n + " — " + st.items[r.itemIdx].id + " for " + esc(r.reader) +
          ", arrived tick " + r.arrival + ", waiting " + (st.tick - r.arrival) + " ticks</li>";
      }).join("") + (st.waiting.length > 10
        ? '<li class="empty">…and ' + (st.waiting.length - 10) + " more slips waiting</li>" : "")
    : '<li class="empty">No slips waiting. ' + st.pending.length + " still to arrive.</li>";

  $("archivistList").innerHTML = st.policy === "hot"
    ? '<p class="empty">Hot storage has no archivist bottleneck — access is near-instant.</p>'
    : st.archivists.map(function (w) {
        var what = w.job
          ? "fetching " + st.items[w.job.req.itemIdx].id + " for " + esc(w.job.req.reader) +
            (w.job.digitising ? " and digitising it" : "") +
            " — " + w.remaining + " ticks left"
          : "idle, waiting for a slip";
        var pct = w.job ? Math.round(100 * (1 - w.remaining / w.total)) : 0;
        return '<div class="worker"><span class="who">' + w.name + "</span>: " + what +
          '<div class="progress" role="progressbar" aria-label="' + w.name +
          ' fetch progress" aria-valuenow="' + pct + '" aria-valuemin="0" aria-valuemax="100">' +
          '<i style="width:' + pct + '%"></i></div></div>';
      }).join("");

  $("readingList").innerHTML = st.reading.length
    ? st.reading.map(function (r) {
        return "<li>" + r.item.id + " with " + esc(r.reader) + " (" + r.how +
          " delivery), returns in " + r.remaining + " ticks</li>";
      }).join("")
    : '<li class="empty">Reading room is empty.</li>';

  var rw = st.restorers[0];
  $("restorerBox").innerHTML = st.policy === "hot"
    ? '<p class="empty">No restoration queue in hot storage — condition only falls.</p>'
    : '<div class="worker"><span class="who">' + rw.name + "</span>: " +
      (rw.job ? "restoring " + rw.job.id + " — " + rw.remaining + " ticks left"
              : "idle") + "</div>";
  $("restoreList").innerHTML = st.restoreQueue.length
    ? st.restoreQueue.map(function (it) {
        return "<li>" + it.id + " queued for restoration at " +
          Math.round(it.condition * 100) + "% condition</li>";
      }).join("")
    : '<li class="empty">Restoration backlog: 0 waiting.</li>';

  $("provenanceList").innerHTML = st.provenance.length
    ? st.provenance.map(function (e) { return "<li>" + esc(e) + "</li>"; }).join("")
    : '<li class="empty">No handling events yet — provenance chains start empty.</li>';
}

function currentPolicy() {
  return document.querySelector('input[name="policy"]:checked').value;
}
function reset() {
  stop();
  var seed = parseInt($("seedInput").value, 10);
  if (!isFinite(seed) || seed < 1) seed = 42;
  state = freshState(currentPolicy(), $("scenarioSel").value, seed);
  render();
}
function stop() {
  if (timer) { clearInterval(timer); timer = null; }
  $("playBtn").textContent = "▶ Play";
  $("playBtn").setAttribute("aria-pressed", "false");
}
function play() {
  if (timer) { stop(); render(); return; }
  if (state.done) reset();
  $("playBtn").textContent = "⏸ Pause";
  $("playBtn").setAttribute("aria-pressed", "true");
  timer = setInterval(function () {
    step(state); render();
    if (state.done) stop();
  }, parseInt($("speedSel").value, 10));
}

document.addEventListener("DOMContentLoaded", function () {
  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  function applyMotion() {
    document.body.classList.toggle("reduced-motion", $("motionChk").checked || reduced.matches);
  }
  $("motionChk").checked = reduced.matches;
  applyMotion();
  if (reduced.addEventListener) reduced.addEventListener("change", applyMotion);
  $("motionChk").addEventListener("change", applyMotion);

  $("playBtn").addEventListener("click", play);
  $("stepBtn").addEventListener("click", function () { stop(); step(state); render(); });
  $("resetBtn").addEventListener("click", reset);
  $("speedSel").addEventListener("change", function () { if (timer) { stop(); play(); } });
  $("scenarioSel").addEventListener("change", reset);
  $("seedInput").addEventListener("change", reset);
  document.querySelectorAll('input[name="policy"]').forEach(function (r) {
    r.addEventListener("change", reset);
  });

  reset();
  requestAnimationFrame(function () { $("loading").classList.add("done"); });
});
