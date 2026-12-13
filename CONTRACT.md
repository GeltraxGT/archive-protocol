# Archive Protocol — binding contract

Reading-room storage: request slips, archivist retrieval, a restoration
queue, handling rules, provenance chains, and digitisation on demand.
Python stdlib only. Simulation, labelled as such everywhere. No fabricated
numbers: every published figure comes from a real run of the code in this repo.

## Model (shared vocabulary)
- An **item** has an id, fragility 0..1, condition 0..1, stack depth
  (how deep in the stacks it lives), a digitised flag, and a provenance
  chain (ordered list of custody/handling events, append-only).
- A **request slip** names an item, an arrival tick, and a reader.
- **Handling rules**: fragile items (fragility >= 0.7) need supervised
  handling — slower retrieval, less wear; unsupervised handling is faster
  and wears condition. Every physical handling appends to provenance.
- **Restoration queue**: items whose condition falls below 0.45 enter the
  queue; restorers work it at limited rate, restoring condition, at cost.
  Backlog is reported, never hidden.
- **Digitisation on demand**: first physical retrieval of an item may
  digitise it (extra latency + cost that once); later requests are served
  digitally — near-instant, zero wear. Digitisation is not preservation of
  the original and the SPEC must say so.

## Slice A — core (`archive/` package, `tests/test_core.py`)
- `archive/core.py`: `Item`, `Request` dataclasses and
  `simulate(policy, items, requests, archivists=2, restorers=1, horizon=None)`
  returning a JSON-serialisable dict with at least: `policy`, `requests`,
  `fulfilled`, `unfulfilled`, `mean_latency`, `p95_latency`, `total_cost`,
  `mean_condition`, `min_condition`, `digitised`,
  `restorations_completed`, `restoration_backlog`, `handling_events`.
  Policies: `"archive"` (slips + archivists + handling rules + restoration
  + digitise-on-demand), `"archive_no_digitise"` (ablation), `"hot"`
  (everything in hot storage: near-instant, high standing cost, handling
  wear on every access, no archivist bottleneck, no restoration queue —
  or state explicitly if hot gets restoration too, and be consistent).
  Inputs must not be mutated. Deterministic. Conservation/accounting:
  fulfilled + unfulfilled == requests; condition stays in 0..1.
- `archive/sim.py`: seeded generators `generate_collection(n, seed,
  fragile_frac=...)` and `generate_requests(items, n, seed, pattern=...)`
  with patterns at least `"rare"` (Zipf-ish over a large collection, most
  items untouched), `"popular"` (concentrated on few items), `"bursty"`
  (arrivals clustered in bursts), and
  `run_scenario(name, seed)` for scenarios `rare_access`, `popular`,
  `bursty`, `fragile_heavy`, returning
  `{"scenario": name, "seed": seed, "policies": {policy: metrics}}`
  with all three policies on identical items/requests.
- Tests: determinism, no input mutation, accounting, digitised items serve
  faster with no wear, fragile supervised handling wears less, restoration
  queue drains/backlogs honestly, hot is faster but costlier on rare access
  (only assert what the model actually does — tune constants so the model
  is defensible, never assert a rigged outcome).

## Slice B — SPEC + bench + CLI (`SPEC.md`, `bench/`, `bin/archive`, `tests/test_bench_cli.py`)
- RFC-style SPEC (explicitly not an IETF standard): request-slip protocol,
  archivist retrieval, handling rules, restoration queue, provenance chain
  format, digitisation-on-demand semantics, cost/latency/preservation
  accounting, abuse (slip flooding, digitisation gaming, provenance
  forgery, fragile-item denial of service), measurement rules, honest limits.
- `bench/bench.py`: runs the four scenarios across several seeds via
  `archive.sim.run_scenario`, aggregates means, writes `bench/results.json`.
  If the core is absent it must refuse (exit 2) — never fabricate results.
  Do NOT commit a results.json with invented numbers; integration generates
  the real one (a placeholder is acceptable only if clearly marked absent —
  prefer committing none).
- CLI `bin/archive demo|bench|sim`: demo prints a small real run, bench
  runs the benchmark, sim runs one scenario (args optional). Exit codes
  0 success / 2 usage-or-missing-core / 1 failure. Executable bit set.
- Tests must pass whether or not Slice A has landed yet (skip core-dependent
  checks cleanly when `archive/` is absent), and must not assert benchmark
  outcomes.

## Slice C — demo (`web/`, `index.html`, `tests/test_demo.py`)
- Self-contained reading-room demo: archive stacks, request slips arriving,
  archivists fetching, items digitising, restoration queue, policy toggle
  (archive vs hot) on the same seeded demand, counters in words (latency,
  cost, condition, digitised count), labelled in-browser simulation,
  loading state, keyboard operable, prefers-reduced-motion respected,
  zero external resources. `index.html` at repo root loads the demo.
- Tests: files exist, no external URLs, simulation label present.

## Integration
Real benchmark numbers in README with honest losses (archive will lose
latency badly somewhere — publish it), screenshots/GIF from the real demo,
fresh-clone verification, CI green on Python 3.10 + 3.12, Pages 200,
exec-bit fix if the API push drops it.
