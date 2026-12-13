import copy
import json
import unittest
from collections import Counter

from archive.core import (
    Item,
    Request,
    handling_wear,
    hot_wear,
    retrieval_ticks,
    simulate,
)
from archive.sim import generate_collection, generate_requests, run_scenario

REQUIRED_KEYS = {
    "policy", "requests", "fulfilled", "unfulfilled", "mean_latency",
    "p95_latency", "total_cost", "mean_condition", "min_condition",
    "digitised", "restorations_completed", "restoration_backlog",
    "handling_events",
}


def spaced(item_id, count, gap=50.0, start=0.0):
    return [Request(item_id, start + i * gap, f"reader-{i}")
            for i in range(count)]


class SimulateBasicsTest(unittest.TestCase):
    def test_required_keys_and_json_serialisable(self):
        items = generate_collection(20, seed=1)
        requests = generate_requests(items, 30, seed=1, pattern="popular")
        for policy in ("archive", "archive_no_digitise", "hot"):
            result = simulate(policy, items, requests)
            self.assertTrue(REQUIRED_KEYS <= set(result), policy)
            self.assertEqual(result["policy"], policy)
            json.dumps(result)  # must not raise

    def test_determinism(self):
        items = generate_collection(50, seed=7)
        requests = generate_requests(items, 80, seed=7, pattern="bursty")
        for policy in ("archive", "archive_no_digitise", "hot"):
            self.assertEqual(simulate(policy, items, requests),
                             simulate(policy, items, requests))

    def test_inputs_not_mutated(self):
        items = generate_collection(30, seed=3)
        requests = generate_requests(items, 60, seed=3, pattern="popular")
        items_before = copy.deepcopy(items)
        requests_before = copy.deepcopy(requests)
        for policy in ("archive", "archive_no_digitise", "hot"):
            simulate(policy, items, requests)
        self.assertEqual(items, items_before)
        self.assertEqual(requests, requests_before)

    def test_accounting_and_condition_bounds_all_scenarios(self):
        for name in ("rare_access", "popular", "bursty", "fragile_heavy"):
            result = run_scenario(name, seed=11)
            self.assertEqual(result["scenario"], name)
            self.assertEqual(result["seed"], 11)
            self.assertEqual(set(result["policies"]),
                             {"archive", "archive_no_digitise", "hot"})
            for policy, metrics in result["policies"].items():
                self.assertEqual(
                    metrics["fulfilled"] + metrics["unfulfilled"],
                    metrics["requests"], (name, policy))
                self.assertEqual(metrics["requests"],
                                 result["request_count"])
                self.assertGreaterEqual(metrics["min_condition"], 0.0)
                self.assertLessEqual(metrics["mean_condition"], 1.0)
                for condition in metrics["final_conditions"].values():
                    self.assertTrue(0.0 <= condition <= 1.0)
                self.assertAlmostEqual(
                    metrics["total_cost"],
                    sum(metrics["cost_breakdown"].values()))
                json.dumps(metrics)

    def test_empty_inputs(self):
        for policy in ("archive", "archive_no_digitise", "hot"):
            result = simulate(policy, [], [])
            self.assertEqual(result["requests"], 0)
            self.assertEqual(result["fulfilled"], 0)
            self.assertEqual(result["unfulfilled"], 0)
            self.assertEqual(result["mean_latency"], 0.0)
            self.assertEqual(result["total_cost"], 0.0)

    def test_unknown_item_is_unfulfilled_not_an_error(self):
        items = [Item("a", fragility=0.1, condition=0.9)]
        requests = [Request("a", 0.0), Request("missing", 1.0)]
        for policy in ("archive", "archive_no_digitise", "hot"):
            result = simulate(policy, items, requests)
            self.assertEqual(result["fulfilled"], 1, policy)
            self.assertEqual(result["unfulfilled"], 1, policy)

    def test_invalid_inputs_raise(self):
        items = [Item("a")]
        with self.assertRaises(ValueError):
            simulate("warm", items, [])
        with self.assertRaises(ValueError):
            simulate("archive", [Item("a"), Item("a")], [])
        with self.assertRaises(ValueError):
            simulate("archive", [Item("a", fragility=1.5)], [])
        with self.assertRaises(ValueError):
            simulate("archive", [Item("a", condition=-0.1)], [])
        with self.assertRaises(ValueError):
            simulate("archive", items, [Request("a", -1.0)])
        with self.assertRaises(ValueError):
            simulate("archive", items, [], archivists=-1)

    def test_horizon_leaves_late_slips_unfulfilled(self):
        items = [Item("a", fragility=0.1, condition=0.9, stack_depth=0)]
        requests = [Request("a", 0.0), Request("a", 1000.0)]
        result = simulate("archive_no_digitise", items, requests, horizon=50.0)
        self.assertEqual(result["fulfilled"], 1)
        self.assertEqual(result["unfulfilled"], 1)
        self.assertEqual(result["end_time"], 50.0)


class DigitisationTest(unittest.TestCase):
    def test_digitised_items_serve_faster_with_no_wear(self):
        items = [Item("a", fragility=0.2, condition=0.9, stack_depth=4)]
        one = simulate("archive", items, spaced("a", 1))
        three = simulate("archive", items, spaced("a", 3))
        self.assertEqual(three["digitised"], 1)
        self.assertEqual(three["handling_events"], 1)
        self.assertEqual(three["physical_fulfilled"], 1)
        self.assertEqual(three["digital_fulfilled"], 2)
        # Later (digital) requests are far faster than the first retrieval.
        first, later = three["fulfilled_latencies"][0], \
            three["fulfilled_latencies"][1:]
        self.assertTrue(all(latency < first for latency in later))
        # Digital service causes no wear: condition identical after 1 vs 3.
        self.assertEqual(one["final_conditions"]["a"],
                         three["final_conditions"]["a"])
        events = [e["event"] for e in three["provenance"]["a"]]
        self.assertEqual(events.count("digitisation"), 1)
        self.assertEqual(events.count("digital_access"), 2)

    def test_no_digitise_ablation_handles_every_time(self):
        items = [Item("a", fragility=0.2, condition=0.9, stack_depth=4)]
        result = simulate("archive_no_digitise", items, spaced("a", 3))
        self.assertEqual(result["digitised"], 0)
        self.assertEqual(result["handling_events"], 3)
        self.assertEqual(result["digital_fulfilled"], 0)
        digitising = simulate("archive", items, spaced("a", 3))
        self.assertGreater(digitising["final_conditions"]["a"],
                           result["final_conditions"]["a"])

    def test_initially_digitised_item_never_handled(self):
        items = [Item("a", fragility=0.9, condition=0.8, digitised=True)]
        result = simulate("archive", items, spaced("a", 2))
        self.assertEqual(result["handling_events"], 0)
        self.assertEqual(result["digital_fulfilled"], 2)
        self.assertEqual(result["final_conditions"]["a"], 0.8)


class HandlingRulesTest(unittest.TestCase):
    def test_supervised_handling_wears_less_and_is_slower(self):
        for fragility in (0.7, 0.85, 1.0):
            self.assertLess(handling_wear(fragility, supervised=True),
                            handling_wear(fragility, supervised=False))
            self.assertLess(handling_wear(fragility, supervised=True),
                            hot_wear(fragility))
        fragile = Item("f", fragility=0.9, stack_depth=4)
        sturdy = Item("s", fragility=0.1, stack_depth=4)
        self.assertGreater(retrieval_ticks(fragile),
                           retrieval_ticks(sturdy))
        deeper = Item("d", fragility=0.1, stack_depth=10)
        self.assertGreater(retrieval_ticks(deeper),
                           retrieval_ticks(sturdy))

    def test_fragile_item_preserved_better_in_archive_than_hot(self):
        items = [Item("a", fragility=0.95, condition=0.95, stack_depth=2)]
        requests = spaced("a", 10)
        archive = simulate("archive_no_digitise", items, requests)
        hot = simulate("hot", items, requests)
        self.assertGreater(archive["final_conditions"]["a"],
                           hot["final_conditions"]["a"])
        events = [e["event"] for e in archive["provenance"]["a"]]
        self.assertEqual(events, ["supervised_retrieval"] * 10)

    def test_archivist_bottleneck(self):
        items = [Item(f"item-{i}", fragility=0.1, condition=0.9,
                      stack_depth=6) for i in range(20)]
        requests = [Request(item.id, 0.0) for item in items]
        one = simulate("archive_no_digitise", items, requests, archivists=1)
        many = simulate("archive_no_digitise", items, requests, archivists=10)
        self.assertEqual(one["fulfilled"], 20)
        self.assertGreater(one["mean_latency"], many["mean_latency"])
        self.assertGreater(one["p95_latency"], many["p95_latency"])

    def test_provenance_is_append_only(self):
        initial = [{"tick": 0.0, "event": "accessioned"}]
        items = [Item("a", fragility=0.1, condition=0.9,
                      provenance=copy.deepcopy(initial))]
        result = simulate("archive", items, spaced("a", 2))
        chain = result["provenance"]["a"]
        self.assertEqual(chain[:1], initial)
        self.assertEqual([e["event"] for e in chain],
                         ["accessioned", "retrieval", "digitisation",
                          "digital_access"])
        ticks = [e["tick"] for e in chain]
        self.assertEqual(ticks, sorted(ticks))
        # The input item's chain is untouched.
        self.assertEqual(items[0].provenance, initial)


class RestorationTest(unittest.TestCase):
    def worn_item(self):
        # Condition just above the 0.45 threshold; a few unsupervised
        # handlings push it below.
        return [Item("a", fragility=0.0, condition=0.46, stack_depth=0)]

    def test_restoration_queue_drains(self):
        result = simulate("archive_no_digitise", self.worn_item(),
                          spaced("a", 6), restorers=1)
        self.assertGreaterEqual(result["restorations_completed"], 1)
        self.assertEqual(result["restoration_backlog"], 0)
        events = [e["event"] for e in result["provenance"]["a"]]
        self.assertIn("restoration_queued", events)
        self.assertIn("restoration_completed", events)
        self.assertGreater(result["final_conditions"]["a"], 0.45)
        self.assertGreater(result["cost_breakdown"]["restoration"], 0.0)

    def test_backlog_reported_when_no_restorers(self):
        result = simulate("archive_no_digitise", self.worn_item(),
                          spaced("a", 6), restorers=0)
        self.assertEqual(result["restorations_completed"], 0)
        self.assertGreaterEqual(result["restoration_backlog"], 1)
        self.assertLess(result["final_conditions"]["a"], 0.45)

    def test_backlog_reported_at_horizon(self):
        # Window closes while restoration is still in progress.
        result = simulate("archive_no_digitise", self.worn_item(),
                          spaced("a", 3, gap=10.0), restorers=1, horizon=30.0)
        self.assertEqual(result["restorations_completed"], 0)
        self.assertGreaterEqual(result["restoration_backlog"], 1)

    def test_initially_worn_item_enters_queue(self):
        items = [Item("a", fragility=0.1, condition=0.3)]
        result = simulate("archive", items, [], restorers=1)
        self.assertEqual(result["restorations_completed"], 1)
        self.assertEqual(result["restoration_backlog"], 0)
        self.assertGreater(result["final_conditions"]["a"], 0.3)

    def test_hot_has_no_restoration_queue(self):
        items = [Item("a", fragility=0.9, condition=0.5)]
        result = simulate("hot", items, spaced("a", 20))
        self.assertEqual(result["restorations_completed"], 0)
        self.assertEqual(result["restoration_backlog"], 0)
        self.assertEqual(result["final_conditions"]["a"], 0.0)  # clamped


class PolicyComparisonTest(unittest.TestCase):
    def test_hot_faster_but_costlier_on_rare_access(self):
        result = run_scenario("rare_access", seed=42)
        archive = result["policies"]["archive"]
        hot = result["policies"]["hot"]
        self.assertLess(hot["mean_latency"], archive["mean_latency"])
        self.assertLess(hot["p95_latency"], archive["p95_latency"])
        self.assertGreater(hot["total_cost"], archive["total_cost"])
        # Standing cost is where hot pays.
        self.assertGreater(hot["cost_breakdown"]["standing"],
                           archive["cost_breakdown"]["standing"])

    def test_digitisation_pays_off_under_popular_demand(self):
        result = run_scenario("popular", seed=42)
        archive = result["policies"]["archive"]
        ablation = result["policies"]["archive_no_digitise"]
        self.assertGreater(archive["digitised"], 0)
        self.assertLess(archive["mean_latency"], ablation["mean_latency"])
        self.assertGreaterEqual(archive["fulfilled"],
                                ablation["fulfilled"])


class GeneratorTest(unittest.TestCase):
    def test_collection_deterministic_and_fragile_frac(self):
        self.assertEqual(generate_collection(50, seed=5),
                         generate_collection(50, seed=5))
        all_fragile = generate_collection(50, seed=5, fragile_frac=1.0)
        self.assertTrue(all(i.fragility >= 0.7 for i in all_fragile))
        none_fragile = generate_collection(50, seed=5, fragile_frac=0.0)
        self.assertTrue(all(i.fragility < 0.7 for i in none_fragile))
        for item in generate_collection(50, seed=5):
            self.assertTrue(0.0 <= item.condition <= 1.0)
            self.assertFalse(item.digitised)
        with self.assertRaises(ValueError):
            generate_collection(10, seed=5, fragile_frac=1.5)

    def test_requests_deterministic_and_sorted(self):
        items = generate_collection(100, seed=9)
        for pattern in ("rare", "popular", "bursty"):
            first = generate_requests(items, 100, seed=9, pattern=pattern)
            second = generate_requests(items, 100, seed=9, pattern=pattern)
            self.assertEqual(first, second)
            arrivals = [r.arrival for r in first]
            self.assertEqual(arrivals, sorted(arrivals))
            self.assertTrue(all(r.item_id in {i.id for i in items}
                                for r in first))
        with self.assertRaises(ValueError):
            generate_requests(items, 10, seed=9, pattern="weekly")
        with self.assertRaises(ValueError):
            generate_requests([], 10, seed=9)
        self.assertEqual(generate_requests([], 0, seed=9), [])

    def test_rare_pattern_leaves_most_items_untouched(self):
        items = generate_collection(400, seed=42)
        requests = generate_requests(items, 200, seed=42, pattern="rare")
        distinct = len({r.item_id for r in requests})
        self.assertLess(distinct, len(items) // 2)

    def test_popular_pattern_concentrates(self):
        items = generate_collection(120, seed=42)
        requests = generate_requests(items, 600, seed=42, pattern="popular")
        counts = Counter(r.item_id for r in requests)
        top_share = counts.most_common(1)[0][1] / len(requests)
        self.assertGreater(top_share, 0.05)  # far above uniform 1/120
        self.assertLess(len(counts), len(items))

    def test_bursty_pattern_clusters_arrivals(self):
        items = generate_collection(200, seed=42)
        bursty = generate_requests(items, 500, seed=42, pattern="bursty")
        rare = generate_requests(items, 500, seed=42, pattern="rare")

        def max_in_window(requests, width=10.0):
            arrivals = [r.arrival for r in requests]
            return max(sum(1 for a in arrivals if start <= a < start + width)
                       for start in arrivals)

        self.assertGreater(max_in_window(bursty), max_in_window(rare))

    def test_scenario_unknown_raises_and_alias(self):
        with self.assertRaises(ValueError):
            run_scenario("weekly", seed=1)
        self.assertEqual(run_scenario("rare", seed=1)["scenario"],
                         "rare_access")


if __name__ == "__main__":
    unittest.main()
