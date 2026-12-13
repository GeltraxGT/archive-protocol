# Archive Protocol — Specification

```
Title:        Archive Protocol (reading-room storage)
Status:       Experimental simulation specification
Version:      1
This document is NOT an IETF standard. It is not an RFC, was not
reviewed by the IETF, and has no IANA registry. The RFC-like layout
and the MUST / SHOULD / MAY keywords are borrowed for readability
only, in the spirit of RFC 2119; they impose obligations on
implementations of this simulation, not on anyone else.
```

## Abstract

Archive Protocol models storage as a physical reading room rather than
as an always-hot cache. Items live deep in stacks. A reader submits a
request slip; a small pool of archivists retrieves the item; handling
rules protect fragile items at the cost of speed; every physical
handling is recorded in an append-only provenance chain and wears the
item's condition; worn items enter a restoration queue worked at a
limited rate; and the first physical retrieval of an item may digitise
it, after which later requests are served digitally with near-instant
latency and zero wear.

The protocol is benchmarked against two alternatives on identical
demand: the same archive without digitisation (an ablation), and hot
storage, where everything is kept immediately to hand at a high
standing cost. This is a simulation. Every number published by this
project comes from a real run of the code in this repository; no
figure in this document is a measurement of any real archive.

## 1. Terminology

- **Item** — a stored object. Attributes: `id`, `fragility` (0..1),
  `condition` (0..1, 1 is pristine), `stack_depth` (how deep in the
  stacks it lives; deeper means slower retrieval), `digitised`
  (boolean), and `provenance` (see §7).
- **Reader** — the requester named on a slip. Reader identity is a
  label in the simulation; it carries no authentication semantics
  (see §11).
- **Request slip** — a request for one item, naming the item, an
  arrival tick, and a reader.
- **Archivist** — a retrieval worker. Archivists are the scarce
  resource: a fixed pool (default 2) serves slips one at a time.
- **Restorer** — a worker who repairs items from the restoration
  queue at a limited rate (default 1).
- **Tick** — the unit of simulated time. Latencies are reported in
  ticks, never in seconds; converting ticks to wall-clock time for
  any real collection is out of scope.
- **Cost unit** — an abstract accounting unit (staff time, handling,
  storage, digitisation, restoration). Costs are comparable between
  policies inside one run and meaningless outside it.
- **Policy** — a storage strategy: `archive`,
  `archive_no_digitise`, or `hot` (§9).

## 2. Model overview

Time advances in ticks. Slips arrive at their arrival ticks and wait
for a free archivist. Retrieval takes time proportional to stack
depth and to the handling regime the item's fragility requires (§5).
Each physical handling appends a provenance event (§7) and reduces
condition by a wear amount. If condition falls below the restoration
threshold, the item joins the restoration queue (§6). Under the
`archive` policy, the first physical retrieval of an item may also
digitise it (§8); subsequent slips for that item bypass the stacks
entirely.

A run ends at a horizon. Slips not fulfilled by the horizon are
counted as unfulfilled — they are reported, never silently dropped
(§10).

## 3. Request-slip protocol

A slip MUST name exactly one item, an arrival tick, and a reader.
Slips are served in arrival order (first come, first served) unless a
policy explicitly states otherwise; no policy in this version
reorders the queue, so a burst of slips delays every slip behind it.
That head-of-line effect is part of what the benchmark measures, not
a bug to be hidden.

Slip lifecycle:

```
submitted -> queued -> retrieving -> fulfilled
                  \-> (horizon reached) -> unfulfilled
```

- A slip for a digitised item under a digitising policy transitions
  `submitted -> fulfilled` with near-instant latency and no physical
  handling event.
- A slip MUST be counted exactly once: fulfilled + unfulfilled ==
  requests, always (§10).
- Latency is measured from arrival tick to fulfilment tick,
  including queue wait. Reporting retrieval time alone, excluding
  queueing, is prohibited by the measurement rules (§10) because the
  archivist bottleneck is the phenomenon under study.

## 4. Archivist retrieval

Archivists are a bounded pool. An archivist handling a slip is busy
for the whole retrieval: travelling to the stack depth, applying the
handling regime, and (where applicable) digitising. While all
archivists are busy, slips queue. Retrieval latency therefore has
two components — queue wait and service time — and both count.

Implementations MUST NOT add archivists mid-run to relieve a backlog
unless the run is explicitly labelled as doing so; the pool size is a
parameter of the experiment, reported with the results.

## 5. Handling rules

- An item with `fragility >= 0.7` is **fragile** and MUST receive
  supervised handling: slower retrieval, less condition wear per
  handling.
- Non-fragile items receive unsupervised handling: faster, more wear.
- Every physical handling — supervised or not, including the handling
  that digitises an item — appends a provenance event and applies
  wear. There is no free physical access.
- Digital service of a digitised item is not a physical handling: it
  appends no handling event and causes no wear. (It MAY be logged as
  a digital-access event, but such events MUST be distinguishable
  from physical handling in the chain.)
- Condition MUST remain within 0..1 at all times; wear that would
  take it below 0 clamps at 0 and the item is, by then, deep in the
  restoration queue.

The trade-off is deliberate: supervision buys preservation with
latency. A policy that made fragile handling both faster and gentler
would be rigging the experiment.

## 6. Restoration queue

- When an item's condition falls below **0.45**, it enters the
  restoration queue.
- Restorers work the queue at a limited rate; each completed
  restoration raises the item's condition and incurs cost.
- The queue is a real backlog, not an accounting fiction: if items
  wear faster than restorers repair them, the backlog grows and MUST
  be reported as `restoration_backlog` at the horizon, alongside
  `restorations_completed`. Hiding the backlog by assuming unlimited
  restoration capacity is prohibited.
- Whether an item in the restoration queue can still be retrieved is
  an implementation choice that MUST be stated by the implementation
  and applied consistently across policies that have a queue.

## 7. Provenance chains

Each item carries an append-only, ordered list of custody/handling
events. An event SHOULD record at least:

```
seq              position in the chain (0-based, gapless)
tick             when the event occurred
actor            archivist / restorer / reader label, as applicable
action           e.g. retrieve, supervised_handle, digitise,
                 restore, digital_access
item_id          the item the event concerns
condition_before condition before the event (physical events)
condition_after  condition after the event (physical events)
```

Rules:

- Events are append-only. Rewriting, reordering, or deleting history
  is a protocol violation, not an optimisation.
- Every physical handling MUST appear in the chain; a handling with
  no event is indistinguishable from theft or loss in audit terms.
- The chain in this simulation is a plain ordered list. A deployment
  that needed tamper-evidence SHOULD hash-chain events (each event
  committing to the hash of its predecessor) and sign custody
  transfers; the simulation does not claim to provide that guarantee
  (see §11 on forgery).

## 8. Digitisation on demand

- Under the `archive` policy, the first physical retrieval of an item
  MAY digitise it: extra latency and extra cost, paid once.
- After digitisation, later slips for that item are served digitally:
  near-instant latency, zero wear, no archivist bottleneck.
- Digitisation is paid for by whoever asked first; later readers
  free-ride. That asymmetry is intentional and visible in the
  latency distribution (a slow first access, fast repeats), which is
  why p95 latency is reported alongside the mean.
- **Digitisation is not preservation of the original.** A digital
  surrogate does not repair condition, does not stop decay of the
  physical item, and is not a substitute for restoration. The
  original still wears when handled, still enters the restoration
  queue when its condition falls, and can still be lost. Any claim
  that digitising a collection "saves" it goes beyond this protocol.
- `archive_no_digitise` is the ablation that isolates the effect:
  identical archive, no digitisation, every access physical.

## 9. Policies

| Policy | Retrieval | Standing cost | Wear | Restoration | Digitisation |
|---|---|---|---|---|---|
| `archive` | slips + archivist pool, handling rules | low | per physical handling | yes, queued | on first retrieval |
| `archive_no_digitise` | as `archive` | low | per physical handling | yes, queued | never |
| `hot` | near-instant, no archivist bottleneck | high (everything kept to hand) | on every access | none | n/a (already hot) |

`hot` models keeping the entire collection in immediate-access
storage: it wins latency by construction and pays for it in standing
cost proportional to collection size, whether or not items are ever
requested. It has no restoration queue, so wear under `hot` is
unrepaired within a run; implementations MUST state this rather
than quietly giving `hot` free repairs, and MUST apply the choice
consistently in code, tests, and published numbers.

Expected shape of results (a hypothesis the benchmark tests, not a
conclusion): on rare-access demand over a large collection, `archive`
should be far cheaper than `hot` and far slower; on popular demand
concentrated on few items, digitisation should close much of the
latency gap after first accesses; under bursty arrivals the archivist
queue should dominate latency. Where the archive loses, the loss is
published (§10).

## 10. Accounting and measurement rules

Each run reports, per policy, at least:

```
policy, requests, fulfilled, unfulfilled,
mean_latency, p95_latency, total_cost,
mean_condition, min_condition, digitised,
restorations_completed, restoration_backlog, handling_events
```

Measurement rules — these bind anyone publishing numbers from this
repo:

1. **Identical demand.** All policies in a scenario run on identical
   items and identical slips (same seed). Comparing policies on
   different demand is invalid.
2. **No fabricated numbers.** Every published figure comes from a
   real run of the code in this repository. The benchmark harness
   MUST refuse to run (exit 2) when the simulation core is absent,
   rather than emitting placeholder or invented results.
3. **Accounting identities.** fulfilled + unfulfilled == requests;
   condition stays in 0..1; inputs to a run are not mutated, so the
   same demand can be replayed under another policy.
4. **Determinism.** A run is fully determined by its scenario and
   seed. Re-running MUST reproduce the same metrics.
5. **Latency includes queueing** (§3), and both mean and p95 are
   reported, because first-access digitisation and queue bursts live
   in the tail.
6. **Backlogs are reported, never hidden** — unfulfilled slips and
   the restoration backlog appear in every results table.
7. **Publish the losses.** If `archive` loses on latency (it will,
   somewhere), that number appears next to the wins. Cherry-picking
   scenarios or seeds after seeing results invalidates the run;
   scenario and seed sets are fixed in the harness before running.
8. **Units are labelled.** Ticks and cost units are simulation units
   (§1), and every table or chart MUST say so or be labelled as a
   simulation.

Scenarios: `rare_access` (Zipf-ish demand over a large collection,
most items untouched), `popular` (demand concentrated on few items),
`bursty` (arrivals clustered in bursts), `fragile_heavy` (a
collection where supervised handling dominates). The benchmark runs
all four across several seeds and aggregates means; per-seed raw
results are retained in `bench/results.json` so any mean can be
audited.

## 11. Abuse and gaming

The simulation has no adversary, but the protocol it models would.
Known abuse modes, and what a real deployment would need:

- **Slip flooding.** A reader submitting slips at high rate fills the
  archivist queue and delays everyone (a denial of service against a
  bounded pool). Mitigations a deployment SHOULD consider: per-reader
  rate limits or quotas, slip expiry, and fair queueing instead of
  strict FIFO. The simulation's `bursty` scenario shows the queueing
  cost of arrival clustering even without malice.
- **Fragile-item denial of service.** Repeatedly requesting fragile
  items forces slow supervised handling, tying up archivists far
  longer per slip. Rate limits SHOULD weight slips by expected
  service time, not merely count them.
- **Digitisation gaming.** Because the first requester pays the
  digitisation cost and everyone after free-rides, a reader can
  either (a) wait for others to digitise items they want, or
  (b) deliberately trigger digitisation of items they have no
  legitimate need for, spending the archive's budget and creating
  digital surrogates that may themselves be sensitive. Deployments
  SHOULD budget digitisation, require a stated need, and treat the
  decision to digitise as a curatorial one, not purely demand-driven.
- **Provenance forgery.** An append-only list is only as trustworthy
  as whoever can append. Without hash-chaining and signed custody
  events (§7), a handler can insert, omit, or rewrite events to hide
  damage or theft. The simulation provides no tamper-evidence and
  MUST NOT be cited as providing provenance security.
- **Condition gaming.** If restoration priority followed reported
  condition, handlers could under-report wear to jump the queue (or
  over-report to obtain restoration for favoured items). Condition
  assessment SHOULD be independent of the handler who caused the
  wear.
- **Reader privacy.** Slips name readers and items; a slip log is a
  reading-history log. Deployments SHOULD minimise retention and
  access to slip records. The simulation's reader labels are
  synthetic.

## 12. Honest limits

- This is a stylised simulation with hand-chosen constants (wear
  rates, retrieval speeds, costs, thresholds 0.7 and 0.45). The
  constants are defensible modelling choices, not measurements; no
  real archive was timed, and results MUST NOT be quoted as evidence
  about real reading rooms, real digitisation programmes, or real
  storage systems without that caveat attached.
- `hot` is a caricature of hot storage (uniform standing cost,
  near-instant access, wear on every access, no repair). Real hot
  tiers have their own failure, replication, and integrity costs that
  this model omits — in both directions.
- Demand patterns (rare / popular / bursty) are synthetic generators,
  not traces. Real demand has seasonality, correlated requests
  (a class set text), and readers who give up when queues are long;
  none of that is modelled. Unfulfilled slips here mean "not served
  by the horizon", not "reader abandoned".
- The model has no geography (one reading room), no item loss or
  theft, no decay of untouched items over time, no digitisation
  quality or format-obsolescence cost, and no staff absence. Each
  omission favours whichever policy it favours; readers should not
  assume the omissions cancel out.
- Digitisation in the model is perfect and permanent. Real
  surrogates need storage, integrity checking, and migration, and
  (per §8) do not preserve the original.
- Conclusions are therefore comparative and qualitative — which
  policy wins where, and by roughly how the trade-off moves with
  demand shape — not absolute predictions.

## 13. IANA considerations

None. This document is not an IETF standard and requests no registry
action.

## 14. References

- `CONTRACT.md` in this repository — the binding build contract:
  layout, core API, policies, scenarios, metric keys, CLI shape.
- `archive/core.py`, `archive/sim.py` — the simulation core (Slice A).
- `bench/bench.py` — benchmark harness; refuses to run without the
  core rather than fabricating results.
- `bin/archive` — command-line interface: `demo`, `bench`, `sim`.
