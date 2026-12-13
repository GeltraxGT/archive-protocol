# Archive Protocol

Reading-room storage as a protocol: request slips queue for a small pool
of archivists, fragile items get supervised handling, every physical
handling wears the item and appends to its provenance chain, worn items
enter a restoration queue worked at a limited rate, and the first
physical retrieval of an item digitises it so later requests are served
digitally. Benchmarked, on identical seeded demand, against the same
archive without digitisation (an ablation) and against hot storage,
where everything is kept immediately to hand.

**This is a simulation, labelled as such everywhere.** Latencies are in
simulation ticks, costs in abstract cost units. Every number below comes
from a real run of the code in this repository
([`bench/results.json`](bench/results.json)); no figure is a measurement
of any real archive. Digitisation is not preservation of the original —
the physical item keeps wearing whenever it is handled, and a digital
surrogate does nothing for its condition.

- **Live demo:** https://geltraxgt.github.io/archive-protocol/
  (in-browser simulation; the Python benchmark is authoritative)
- **Repository:** https://github.com/GeltraxGT/archive-protocol
- **Specification:** [`SPEC.md`](SPEC.md) — RFC-style, explicitly not an
  IETF standard
- **Contract:** [`CONTRACT.md`](CONTRACT.md) — the binding build contract

![Reading-room demo mid-run: bursty demand, slips waiting, archivists fetching and digitising](docs/screenshots/demo.png)

![Demo animation: archive policy under bursty demand, then the same seeded demand replayed under hot storage, then back to archive](docs/screenshots/demo.gif)

The demo replays exactly the same seeded collection and request slips
under each policy (archive / archive without digitisation / hot), with
counters in words: latency, cost, condition, digitised count, restoration
backlog.

## Design summary

- **Items** have fragility (0..1), condition (0..1), stack depth, a
  digitised flag, and an append-only provenance chain of custody/handling
  events.
- **Request slips** name an item, an arrival tick, and a reader. Slips
  wait for a free archivist (default pool of 2); latency is measured from
  arrival to fulfilment, queue wait included — the archivist bottleneck
  is the phenomenon under study.
- **Handling rules:** fragile items (fragility ≥ 0.7) need supervised
  handling — 1.6× slower retrieval, far less wear. Unsupervised handling
  is faster and wears condition more. Every physical handling appends to
  provenance.
- **Restoration queue:** items whose condition falls below 0.45 enter the
  queue; one restorer works it at a limited rate (25 ticks, +0.5
  condition capped at 0.98, cost 20). The backlog at the end of the
  observation window is reported, never hidden.
- **Digitisation on demand:** under the `archive` policy the first
  physical retrieval of an item also digitises it (+5 ticks, +6 cost,
  once); later slips are served digitally (0.25-tick latency, zero wear).
- **Policies:** `archive` (all of the above), `archive_no_digitise`
  (ablation: every request is a physical retrieval), and `hot`
  (0.2-tick access, no archivist bottleneck, unsupervised wear on every
  access, **no restoration queue**, and a standing cost per item per tick
  20× the archive's cold-stack rate).

## Benchmark

`./bin/archive bench` runs four scenarios × seeds 1–5, all three
policies on identical items and requests per seed, and writes
[`bench/results.json`](bench/results.json) (per-seed raw results retained
so every mean can be audited). Scenario shapes: `rare_access` = 400
items, 200 slips, Zipf-ish rare demand; `popular` = 120 items, 600 slips
concentrated on a few items; `bursty` = 200 items, 500 slips arriving in
clusters; `fragile_heavy` = 200 items (85% fragile), 500 slips,
popular-pattern demand. The window closes 100 ticks after the last
arrival; slips still queued then are unfulfilled.

Means across seeds 1–5 (latency in ticks, cost in cost units):

| Scenario | Policy | Fulfilled | Mean lat. | p95 lat. | Cost | Mean cond. | Min cond. | Digitised | Restorations | Backlog |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| rare_access (200 slips) | archive | 200.0 | 6.30 | 14.74 | 1701.25 | 0.799 | 0.592 | 118.2 | 0.0 | 0.00 |
| rare_access | archive_no_digitise | 200.0 | 5.22 | 9.63 | 1401.05 | 0.797 | 0.559 | 0.0 | 0.0 | 0.00 |
| rare_access | hot | 200.0 | 0.20 | 0.20 | 8224.66 | 0.789 | 0.423 | 0.0 | 0.0 | 0.00 |
| popular (600 slips) | archive | 600.0 | 1.58 | 10.87 | 794.22 | 0.797 | 0.598 | 63.8 | 0.0 | 0.00 |
| popular | archive_no_digitise | 577.2 | 61.48 | 118.31 | 2535.52 | 0.785 | 0.498 | 0.0 | 4.8 | 0.00 |
| popular | hot | 600.0 | 0.20 | 0.20 | 1844.39 | 0.742 | 0.000 | 0.0 | 0.0 | 0.00 |
| bursty (500 slips) | archive | 500.0 | 9.86 | 55.90 | 1662.80 | 0.795 | 0.595 | 128.6 | 0.0 | 0.00 |
| bursty | archive_no_digitise | 500.0 | 40.32 | 77.74 | 2704.43 | 0.784 | 0.486 | 0.0 | 2.0 | 0.00 |
| bursty | hot | 500.0 | 0.20 | 0.20 | 5267.66 | 0.748 | 0.000 | 0.0 | 0.0 | 0.00 |
| fragile_heavy (500 slips) | archive | 500.0 | 2.64 | 17.96 | 965.47 | 0.799 | 0.598 | 66.4 | 0.0 | 0.00 |
| fragile_heavy | archive_no_digitise | 365.2 | 197.35 | 365.15 | 2319.14 | 0.795 | 0.538 | 0.0 | 2.4 | 0.00 |
| fragile_heavy | hot | 500.0 | 0.20 | 0.20 | 2421.52 | 0.758 | 0.000 | 0.0 | 0.0 | 0.00 |

### Honest reading, including the losses

- **The archive loses latency everywhere, badly.** Hot storage answers in
  0.20 ticks in every scenario; the archive's mean latency is 6.30 ticks
  on rare access, 9.86 under bursty demand (p95 55.90 — bursts queue
  behind two archivists), and even its best case, popular demand at 1.58
  ticks, is roughly 8× slower than hot. If latency is what you want,
  this protocol is not for you.
- **Digitisation loses on rare access.** When demand is spread thin over
  a large collection, most digitised items are never asked for again, so
  the digitising retrieval is pure overhead: archive costs 1701.25 vs the
  ablation's 1401.05 (+21%), with worse mean latency (6.30 vs 5.22) and
  worse p95 (14.74 vs 9.63). Digitise-on-demand only pays when items are
  re-requested.
- **Where demand repeats, digitisation is the whole game.** On popular
  demand it cuts mean latency from 61.48 to 1.58 ticks and cost from
  2535.52 to 794.22, and serves all 600 slips (the ablation leaves a
  mean of 22.8 unfulfilled — driven by one seed with 114 unfulfilled).
  On fragile-heavy demand the ablation collapses: mean latency 197.35
  ticks and only 365.2 of 500 slips fulfilled inside the window, because
  supervised handling of the same fragile items serialises behind two
  archivists; digitising each item once removes that queue almost
  entirely (2.64 ticks, 500/500).
- **Hot storage buys its speed with standing cost and destroyed
  originals.** On rare access hot costs 8224.66 — about 4.8× the archive
  — mostly paying to keep 400 items hot for 200 slips. And with wear on
  every access and no restoration queue, the most-requested item's
  condition hits 0.000 in the popular, bursty, and fragile-heavy
  scenarios (0.423 even on rare access, below the 0.45 restoration
  threshold the archive would act on). Mean condition hides this: it
  averages over untouched items, so min condition is the number to read.
  The archive's min condition stays at 0.59–0.60 in every scenario,
  because an item is physically handled once, digitised, and then left
  alone.
- **Restoration backlog caveat:** the backlog is 0.00 in all 60
  scenario×seed×policy runs, and the archive policy completes zero
  restorations — digitisation after the first handling means condition
  never falls below 0.45, so the restoration queue is barely exercised
  by the benchmark at all. Only the no-digitise ablation restores
  anything (means of 4.8, 2.0, and 2.4 restorations in popular, bursty,
  and fragile-heavy), and its queue still drains inside the window. The
  queue's behaviour under sustained overload is covered by unit tests,
  not by these scenarios; a scenario that actually backlogs restoration
  is future work, and the zero backlog should not be read as proof the
  queue is well-sized.

## How to run

Python 3.10+ standard library only; nothing to install.

```bash
git clone https://github.com/GeltraxGT/archive-protocol.git
cd archive-protocol

./bin/archive demo                 # one small real run as a table
./bin/archive demo --scenario bursty --seed 42
./bin/archive sim popular 42       # one scenario, metrics as JSON
./bin/archive bench                # all scenarios × seeds 1-5 → bench/results.json
python3 -m unittest discover -s tests -v
```

Exit codes: 0 success, 2 usage error or missing simulation core (the
harness refuses rather than fabricating results), 1 failure.

The demo is static: open `web/index.html`, or serve the repo root
(`python3 -m http.server`) and visit `/web/`. Zero external resources.

## Tests

67 tests (1 skipped: the missing-core refusal path, covered by stub
tests when the core is present), run in CI on Python 3.10 and 3.12.
They cover determinism, no input mutation, fulfilled + unfulfilled
accounting, digitised items serving faster with no wear, supervised
handling wearing less, restoration queue drain/backlog honesty, the
bench/CLI refusal and exit-code contract, and the demo's
no-external-resources and simulation-labelling requirements. Tests do
not assert benchmark outcomes.

## Honest limits

- Hand-chosen constants (wear rates, retrieval speeds, costs, the 0.7
  fragility and 0.45 condition thresholds) are defensible modelling
  choices, not measurements. Conclusions are comparative and qualitative
  — which policy wins where, and how the trade-off moves with demand
  shape — not absolute predictions about real archives or storage tiers.
- `hot` is a caricature: uniform standing cost, near-instant access,
  wear on every access, no repair, and none of a real hot tier's
  replication or integrity costs, in either direction.
- Demand is synthetic (Zipf-ish generators), not traces: no seasonality,
  no correlated class-set-text demand, no readers giving up. "Unfulfilled"
  means not served by the horizon, not abandoned.
- No geography, item loss or theft, decay of untouched items, staff
  absence, digitisation quality, or format-obsolescence cost.
  Digitisation in the model is perfect and permanent; real surrogates
  need storage, integrity checking, and migration.
- Provenance is an append-only list with no hash-chaining or signatures;
  it provides no tamper-evidence and must not be cited as provenance
  security. See SPEC.md §11–§12 for abuse cases and the full limits list.

## Future work

- A scenario that actually backlogs the restoration queue (sustained
  physical demand without digitisation, or a digitisation budget that
  runs out), so restorer sizing is measured rather than assumed.
- Selective digitisation: digitise only after the second request, or
  under a budget, to fix the rare-access loss.
- More archivists / priority slips for fragile items, and fair queueing
  instead of arrival order, to see how much of the bursty p95 is policy
  rather than physics.
- Hash-chained, signed provenance events.
- Decay of untouched items over time, so "leave it in the stacks" is not
  free preservation either.

MIT licensed. Crazy Concepts, slate 8.
