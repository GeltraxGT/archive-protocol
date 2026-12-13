"""Seeded demand generators and named scenarios for Archive Protocol.

All generators are deterministic given their seed and never mutate their
inputs.  ``run_scenario`` runs all three policies over *identical* items
and requests inside a fixed observation window (last arrival plus a grace
period), so unfulfilled slips and the restoration backlog at the end of
the window are reported rather than simulated away.
"""

from __future__ import annotations

import bisect
import random

from .core import POLICIES, Item, Request, simulate

PATTERNS = ("rare", "popular", "bursty")
SCENARIOS = ("rare_access", "popular", "bursty", "fragile_heavy")

# Grace ticks after the last arrival before the window closes.
WINDOW_GRACE_TICKS = 100.0

# name -> (collection size, request count, fragile fraction, pattern)
_SCENARIO_SHAPES = {
    "rare_access": (400, 200, 0.2, "rare"),
    "popular": (120, 600, 0.2, "popular"),
    "bursty": (200, 500, 0.2, "bursty"),
    "fragile_heavy": (200, 500, 0.85, "popular"),
}


def generate_collection(n, seed, fragile_frac=0.2):
    """A seeded collection of ``n`` items.

    A ``fragile_frac`` share of items is fragile (fragility 0.7..1.0); the
    rest sit below the supervised-handling threshold.  Initial condition
    is 0.6..1.0 and stack depth 0..12, both uniform.  Every item starts
    with an accession event in its provenance chain.
    """
    if n < 0:
        raise ValueError("collection size must be >= 0")
    if not 0.0 <= fragile_frac <= 1.0:
        raise ValueError("fragile_frac must be in 0..1")
    rng = random.Random(seed)
    items = []
    for i in range(n):
        if rng.random() < fragile_frac:
            fragility = rng.uniform(0.7, 1.0)
        else:
            fragility = rng.uniform(0.0, 0.7)
        items.append(Item(
            id=f"item-{i + 1:04d}",
            fragility=round(fragility, 4),
            condition=round(rng.uniform(0.6, 1.0), 4),
            stack_depth=rng.randint(0, 12),
            digitised=False,
            provenance=[{"tick": 0.0, "event": "accessioned"}],
        ))
    return items


def _zipf_sampler(rng, shuffled_ids, exponent):
    """Return a picker drawing ids with Zipf-ish weights over the ranking."""
    cumulative = []
    total = 0.0
    for rank in range(len(shuffled_ids)):
        total += 1.0 / (rank + 1) ** exponent
        cumulative.append(total)

    def pick():
        index = bisect.bisect_left(cumulative, rng.random() * total)
        return shuffled_ids[min(index, len(shuffled_ids) - 1)]

    return pick


def generate_requests(items, n, seed, pattern="rare"):
    """Seeded request slips against ``items`` (not mutated).

    Patterns:
    - ``rare``: Zipf-ish (exponent 0.8) over the whole collection with
      widely spaced arrivals (mean 10 ticks apart) -- most items in a
      large collection are never touched.
    - ``popular``: demand concentrated on a few items (Zipf exponent 1.5),
      arrivals mean 2 ticks apart.
    - ``bursty``: moderately concentrated demand (Zipf exponent 1.0)
      arriving in bursts of ~40 slips, bursts starting every 200 ticks.
    """
    if pattern not in PATTERNS:
        raise ValueError(f"unknown pattern: {pattern!r} (expected {PATTERNS})")
    if n < 0:
        raise ValueError("request count must be >= 0")
    items = list(items)
    if n > 0 and not items:
        raise ValueError("cannot generate requests against an empty collection")
    rng = random.Random(seed)
    shuffled_ids = [item.id for item in items]
    rng.shuffle(shuffled_ids)

    if pattern == "rare":
        exponent, mean_gap = 0.8, 10.0
    elif pattern == "popular":
        exponent, mean_gap = 1.5, 2.0
    else:  # bursty
        exponent, mean_gap = 1.0, None

    pick_item = _zipf_sampler(rng, shuffled_ids, exponent)
    requests = []
    tick = 0.0
    burst_size = 40
    for i in range(n):
        if pattern == "bursty":
            burst_index, within = divmod(i, burst_size)
            if within == 0:
                tick = burst_index * 200.0
            else:
                tick += rng.expovariate(2.0)  # mean 0.5 ticks within a burst
            arrival = tick
        else:
            tick += rng.expovariate(1.0 / mean_gap)
            arrival = tick
        requests.append(Request(
            item_id=pick_item(),
            arrival=round(arrival, 3),
            reader=f"reader-{rng.randint(1, 50):02d}",
        ))
    requests.sort(key=lambda req: req.arrival)
    return requests


def run_scenario(name, seed):
    """Run one named scenario: all three policies, identical demand.

    Scenarios: ``rare_access`` (large collection, rare Zipf demand),
    ``popular`` (concentrated demand), ``bursty`` (clustered arrivals),
    ``fragile_heavy`` (mostly fragile items under popular demand).
    The observation window closes ``WINDOW_GRACE_TICKS`` after the last
    arrival; slips still queued then are unfulfilled and the restoration
    backlog is reported as it stands.
    """
    if name == "rare":  # friendly alias; canonical name is rare_access
        name = "rare_access"
    if name not in _SCENARIO_SHAPES:
        raise ValueError(f"unknown scenario: {name!r} (expected {SCENARIOS})")
    size, count, fragile_frac, pattern = _SCENARIO_SHAPES[name]
    items = generate_collection(size, seed, fragile_frac=fragile_frac)
    requests = generate_requests(items, count, seed, pattern=pattern)
    horizon = max(req.arrival for req in requests) + WINDOW_GRACE_TICKS
    policies = {
        policy: simulate(policy, items, requests, horizon=horizon)
        for policy in POLICIES
    }
    return {
        "scenario": name,
        "seed": seed,
        "collection_size": size,
        "request_count": count,
        "horizon": horizon,
        "policies": policies,
    }
