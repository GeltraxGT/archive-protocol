"""Archive Protocol core simulation.

A discrete-event simulation (labelled as such) of reading-room storage:
request slips queue for a limited pool of archivists, fragile items get
supervised handling, worn items enter a restoration queue worked by a
limited pool of restorers, every physical handling appends to the item's
provenance chain, and -- under the ``archive`` policy -- the first physical
retrieval of an item digitises it so later requests are served digitally.

Policies
--------
``archive``
    Slips + archivists + handling rules + restoration queue +
    digitise-on-demand (first physical retrieval always digitises).
``archive_no_digitise``
    Ablation: identical, but nothing is ever digitised.
``hot``
    Everything in hot storage: near-instant access, no archivist
    bottleneck, no restoration queue (explicitly: hot gets *no*
    restoration), unsupervised handling wear on every access, and a high
    standing cost per item per tick.  Digitisation does not apply.

Model choices (the contract leaves these open; simplest consistent reading)
----------------------------------------------------------------------------
- Time is in ticks (floats).  Latency is completion tick minus arrival tick.
- A physical item is a single copy: it cannot be retrieved twice at once,
  nor retrieved while actively under restoration.  An item merely *queued*
  for restoration remains retrievable until a restorer starts on it.
- Slips are dispatched in arrival order, skipping slips whose item is
  currently out or under restoration (no head-of-line blocking).
- Wear is applied when a handling completes; costs are charged when work
  starts.  Provenance records completed custody/handling events.
- ``horizon`` is the end of the observation window: work completing after
  it does not count as fulfilled, and the restoration backlog is reported
  as it stands at the horizon.  With ``horizon=None`` the simulation runs
  until all demand and the restoration queue have drained (or no progress
  is possible, e.g. zero restorers), so the backlog is then whatever could
  not be worked off.
- Standing cost accrues per item per tick over the whole window
  (``horizon`` if given, else until the last simulated event).
- A slip naming an unknown item is unfulfilled, never an exception.
- Digitisation is not preservation of the original: the physical item
  keeps wearing whenever it is physically handled, and a digitised copy
  does nothing for its condition.

Inputs are never mutated; the simulation works on internal copies.
Everything is deterministic: identical inputs give identical outputs.
"""

from __future__ import annotations

import copy
import heapq
import math
from collections import deque
from dataclasses import dataclass, field

# --- Model constants (ticks / abstract cost units) -------------------------
FRAGILE_THRESHOLD = 0.7        # fragility >= this needs supervised handling
RESTORATION_THRESHOLD = 0.45   # condition below this enters the queue
BASE_RETRIEVAL_TICKS = 2.0
STACK_DEPTH_TICKS = 0.4        # extra retrieval ticks per unit of depth
SUPERVISED_TIME_FACTOR = 1.6   # supervised handling is slower
DIGITISE_TICKS = 5.0           # extra latency on the digitising retrieval
DIGITISE_COST = 6.0
DIGITAL_LATENCY = 0.25         # near-instant, still slower than hot
DIGITAL_COST = 0.05
HOT_LATENCY = 0.2
HOT_ACCESS_COST = 0.5
ARCHIVE_STANDING_COST = 0.0005  # per item per tick, cold stacks
HOT_STANDING_COST = 0.01        # per item per tick, hot storage (20x)
ARCHIVIST_COST_PER_TICK = 1.0
RESTORATION_TICKS = 25.0
RESTORATION_COST = 20.0
RESTORATION_GAIN = 0.5         # condition restored, capped at 0.98
RESTORATION_CAP = 0.98

POLICIES = ("archive", "archive_no_digitise", "hot")


@dataclass
class Item:
    """A stored item.  ``provenance`` is an append-only list of events."""

    id: str
    fragility: float = 0.0
    condition: float = 1.0
    stack_depth: float = 0.0
    digitised: bool = False
    provenance: list = field(default_factory=list)


@dataclass
class Request:
    """A request slip: an item, an arrival tick, and a reader."""

    item_id: str
    arrival: float = 0.0
    reader: str = "reader"

    @property
    def arrival_tick(self) -> float:
        return self.arrival


def handling_wear(fragility: float, supervised: bool) -> float:
    """Condition lost in one physical handling.

    Supervised handling wears an item far less than unsupervised handling
    at the same fragility; wear grows with fragility either way.
    """
    if supervised:
        return 0.001 + 0.003 * fragility
    return 0.004 + 0.015 * fragility


def hot_wear(fragility: float) -> float:
    """Condition lost in one hot-storage access (always unsupervised)."""
    return 0.01 + 0.03 * fragility


def retrieval_ticks(item: Item) -> float:
    """Archivist time for one physical retrieval, before digitisation."""
    ticks = BASE_RETRIEVAL_TICKS + STACK_DEPTH_TICKS * item.stack_depth
    if item.fragility >= FRAGILE_THRESHOLD:
        ticks *= SUPERVISED_TIME_FACTOR
    return ticks


class _State:
    """Mutable internal copy of an Item; inputs are never touched."""

    __slots__ = ("id", "fragility", "condition", "stack_depth", "digitised",
                 "provenance", "queued_for_restoration", "under_restoration",
                 "out")

    def __init__(self, item: Item):
        self.id = item.id
        self.fragility = item.fragility
        self.condition = item.condition
        self.stack_depth = item.stack_depth
        self.digitised = bool(item.digitised)
        self.provenance = copy.deepcopy(list(item.provenance))
        self.queued_for_restoration = False
        self.under_restoration = False
        self.out = False  # currently being physically retrieved


def _validate(items, requests, archivists, restorers, horizon):
    seen = set()
    for item in items:
        if item.id in seen:
            raise ValueError(f"duplicate item id: {item.id!r}")
        seen.add(item.id)
        if not 0.0 <= item.fragility <= 1.0:
            raise ValueError(f"fragility out of 0..1 for {item.id!r}")
        if not 0.0 <= item.condition <= 1.0:
            raise ValueError(f"condition out of 0..1 for {item.id!r}")
        if item.stack_depth < 0:
            raise ValueError(f"negative stack_depth for {item.id!r}")
    for req in requests:
        if req.arrival < 0:
            raise ValueError("request arrival tick must be >= 0")
    if archivists < 0 or restorers < 0:
        raise ValueError("archivists/restorers must be >= 0")
    if horizon is not None and horizon < 0:
        raise ValueError("horizon must be >= 0")


def _metrics(policy, total_requests, latencies, costs, states, digitised,
             restorations_completed, backlog, handling_events,
             physical_fulfilled, digital_fulfilled, end_time):
    fulfilled = len(latencies)
    if latencies:
        ordered = sorted(latencies)
        mean_latency = sum(ordered) / len(ordered)
        p95 = ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]
    else:
        mean_latency = 0.0
        p95 = 0.0
    conditions = [s.condition for s in states.values()]
    return {
        "policy": policy,
        "requests": total_requests,
        "fulfilled": fulfilled,
        "unfulfilled": total_requests - fulfilled,
        "mean_latency": mean_latency,
        "p95_latency": p95,
        "total_cost": sum(costs.values()),
        "cost_breakdown": dict(costs),
        "mean_condition": (sum(conditions) / len(conditions)
                           if conditions else 0.0),
        "min_condition": min(conditions) if conditions else 0.0,
        "digitised": digitised,
        "restorations_completed": restorations_completed,
        "restoration_backlog": backlog,
        "handling_events": handling_events,
        "physical_fulfilled": physical_fulfilled,
        "digital_fulfilled": digital_fulfilled,
        "fulfilled_latencies": list(latencies),
        "end_time": end_time,
        "final_conditions": {s.id: s.condition for s in states.values()},
        "provenance": {s.id: s.provenance for s in states.values()},
    }


def _simulate_hot(items, requests, horizon):
    states = {item.id: _State(item) for item in items}
    costs = {"standing": 0.0, "handling": 0.0, "digitisation": 0.0,
             "digital_access": 0.0, "restoration": 0.0}
    latencies = []
    handling_events = 0
    end_time = 0.0
    # Deterministic order: arrival, then input order.
    ordered = sorted(enumerate(requests),
                       key=lambda pair: (pair[1].arrival, pair[0]))
    for _, req in ordered:
        state = states.get(req.item_id)
        completion = req.arrival + HOT_LATENCY
        if state is None:
            continue  # unknown item: unfulfilled
        if horizon is not None and completion > horizon:
            continue  # completes after the window: unfulfilled
        state.condition = max(0.0, state.condition - hot_wear(state.fragility))
        state.provenance.append({
            "tick": completion, "event": "hot_access", "reader": req.reader,
        })
        costs["handling"] += HOT_ACCESS_COST
        handling_events += 1
        latencies.append(HOT_LATENCY)
        end_time = max(end_time, completion)
    if horizon is not None:
        end_time = float(horizon)
    costs["standing"] = HOT_STANDING_COST * len(states) * end_time
    return _metrics(
        "hot", len(requests), latencies, costs, states,
        digitised=sum(1 for s in states.values() if s.digitised),
        restorations_completed=0, backlog=0,
        handling_events=handling_events,
        physical_fulfilled=len(latencies), digital_fulfilled=0,
        end_time=end_time)


def _simulate_archive(policy, items, requests, archivists, restorers, horizon):
    digitise = policy == "archive"
    states = {item.id: _State(item) for item in items}
    costs = {"standing": 0.0, "handling": 0.0, "digitisation": 0.0,
             "digital_access": 0.0, "restoration": 0.0}
    latencies = []
    handling_events = 0
    physical_fulfilled = 0
    digital_fulfilled = 0
    restorations_completed = 0

    slips = deque()          # (input_index, Request) waiting for an archivist
    restoration_queue = deque()  # item ids, FIFO
    free_archivists = archivists
    free_restorers = restorers
    events = []              # heap of (tick, seq, kind, payload)
    seq = 0
    end_time = 0.0

    def push(tick, kind, payload):
        nonlocal seq
        heapq.heappush(events, (tick, seq, kind, payload))
        seq += 1

    def maybe_queue_restoration(state, tick):
        if (state.condition < RESTORATION_THRESHOLD
                and not state.queued_for_restoration
                and not state.under_restoration):
            state.queued_for_restoration = True
            restoration_queue.append(state.id)
            state.provenance.append(
                {"tick": tick, "event": "restoration_queued"})

    def dispatch(now):
        """Start whatever work can start at ``now``.

        Restorations are dispatched before slips, so an item that has just
        fallen below the condition threshold is withdrawn for restoration
        ahead of a waiting slip for the same item (when a restorer is free).
        """
        nonlocal free_archivists, free_restorers, handling_events
        nonlocal digital_fulfilled
        # Restoration queue.
        if free_restorers > 0:
            still_queued = deque()
            for item_id in restoration_queue:
                state = states[item_id]
                if free_restorers > 0 and not state.out \
                        and not state.under_restoration:
                    state.queued_for_restoration = False
                    state.under_restoration = True
                    free_restorers -= 1
                    costs["restoration"] += RESTORATION_COST
                    push(now + RESTORATION_TICKS, "restoration_done", item_id)
                else:
                    still_queued.append(item_id)
            restoration_queue.clear()
            restoration_queue.extend(still_queued)
        # Request slips, in arrival order, skipping blocked slips.
        if slips:
            still_waiting = deque()
            for index, req in slips:
                state = states.get(req.item_id)
                if state is None:
                    continue  # unknown item: unfulfilled, slip discarded
                if state.digitised:
                    completion = now + DIGITAL_LATENCY
                    if horizon is not None and completion > horizon:
                        still_waiting.append((index, req))
                        continue
                    state.provenance.append({
                        "tick": completion, "event": "digital_access",
                        "reader": req.reader})
                    costs["digital_access"] += DIGITAL_COST
                    digital_fulfilled += 1
                    latencies.append(completion - req.arrival)
                    digital_end[0] = max(digital_end[0], completion)
                    continue
                if free_archivists > 0 and not state.out \
                        and not state.under_restoration:
                    supervised = state.fragility >= FRAGILE_THRESHOLD
                    base = retrieval_ticks(state)
                    will_digitise = digitise and not state.digitised
                    service = base + (DIGITISE_TICKS if will_digitise else 0.0)
                    state.out = True
                    free_archivists -= 1
                    costs["handling"] += base * ARCHIVIST_COST_PER_TICK
                    if will_digitise:
                        costs["digitisation"] += DIGITISE_COST
                    push(now + service, "retrieval_done",
                         (req, supervised, will_digitise))
                    continue
                still_waiting.append((index, req))
            slips.clear()
            slips.extend(still_waiting)

    # Digital fulfilments can land after the last queued event; track the
    # furthest completion tick through this one-cell box.
    digital_end = [0.0]

    # Items already below the threshold start in the restoration queue.
    for state in states.values():
        maybe_queue_restoration(state, 0.0)
    ordered = sorted(enumerate(requests),
                       key=lambda pair: (pair[1].arrival, pair[0]))
    for index, req in ordered:
        push(req.arrival, "arrival", (index, req))
    dispatch(0.0)

    while events:
        tick, _, kind, payload = heapq.heappop(events)
        if horizon is not None and tick > horizon:
            break
        end_time = max(end_time, tick)
        if kind == "arrival":
            slips.append(payload)
        elif kind == "retrieval_done":
            req, supervised, will_digitise = payload
            state = states[req.item_id]
            state.out = False
            free_archivists += 1
            state.condition = max(
                0.0, state.condition
                - handling_wear(state.fragility, supervised))
            state.provenance.append({
                "tick": tick,
                "event": ("supervised_retrieval" if supervised
                          else "retrieval"),
                "reader": req.reader})
            handling_events += 1
            physical_fulfilled += 1
            latencies.append(tick - req.arrival)
            if will_digitise and not state.digitised:
                state.digitised = True
                state.provenance.append(
                    {"tick": tick, "event": "digitisation"})
            maybe_queue_restoration(state, tick)
        elif kind == "restoration_done":
            state = states[payload]
            state.under_restoration = False
            free_restorers += 1
            state.condition = min(RESTORATION_CAP,
                                  state.condition + RESTORATION_GAIN)
            state.provenance.append(
                {"tick": tick, "event": "restoration_completed"})
            restorations_completed += 1
        dispatch(tick)

    end_time = max(end_time, digital_end[0])
    if horizon is not None:
        end_time = float(horizon)
    costs["standing"] = ARCHIVE_STANDING_COST * len(states) * end_time
    backlog = len(restoration_queue) + sum(
        1 for s in states.values() if s.under_restoration)
    return _metrics(
        policy, len(requests), latencies, costs, states,
        digitised=sum(1 for s in states.values() if s.digitised),
        restorations_completed=restorations_completed, backlog=backlog,
        handling_events=handling_events,
        physical_fulfilled=physical_fulfilled,
        digital_fulfilled=digital_fulfilled, end_time=end_time)


def simulate(policy, items, requests, archivists=2, restorers=1, horizon=None):
    """Run one policy over identical demand; return JSON-serialisable metrics.

    ``items``/``requests`` are sequences of :class:`Item`/:class:`Request`
    and are not mutated.  See the module docstring for policy semantics.
    """
    if policy not in POLICIES:
        raise ValueError(f"unknown policy: {policy!r} (expected {POLICIES})")
    items = list(items)
    requests = list(requests)
    _validate(items, requests, archivists, restorers, horizon)
    if policy == "hot":
        return _simulate_hot(items, requests, horizon)
    return _simulate_archive(policy, items, requests, archivists, restorers,
                             horizon)
