"""Slice B tests: SPEC, benchmark harness, CLI.

These tests must pass whether or not Slice A (the archive/ core) has
landed yet: core-dependent checks branch on core presence, and the
refusal paths are exercised with injected loaders/stubs. No test
asserts a benchmark outcome — stub numbers below are arithmetic
fixtures for aggregation/validation logic, never published results.
"""

import contextlib
import io
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bench import bench as bench_mod  # noqa: E402
from bench import cli  # noqa: E402


def stub_metrics(policy, base):
    return {
        "policy": policy,
        "requests": 10,
        "fulfilled": 9,
        "unfulfilled": 1,
        "mean_latency": float(base),
        "p95_latency": float(base * 2),
        "total_cost": float(base * 3),
        "mean_condition": 0.9,
        "min_condition": 0.5,
        "digitised": base,
        "restorations_completed": 1,
        "restoration_backlog": 0,
        "handling_events": 9,
    }


def stub_run_scenario(scenario, seed):
    # Deterministic fixture: values vary with seed so means are checkable.
    return {
        "scenario": scenario,
        "seed": seed,
        "policies": {
            policy: stub_metrics(policy, seed + index)
            for index, policy in enumerate(bench_mod.POLICIES)
        },
    }


def missing_loader():
    raise bench_mod.MissingCoreError(
        "core absent (test stub); refusing to fabricate results"
    )


def capture(func, *args, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = func(*args, **kwargs)
    return code, out.getvalue(), err.getvalue()


class SpecTest(unittest.TestCase):
    def test_spec_exists_and_disclaims_ietf(self):
        text = (ROOT / "SPEC.md").read_text(encoding="utf-8")
        self.assertIn("NOT an IETF standard", text)
        self.assertIn("Digitisation is not preservation", text)
        for topic in (
            "request slip",
            "archivist",
            "handling",
            "restoration queue",
            "provenance",
            "digitisation",
            "archive_no_digitise",
            "hot",
        ):
            self.assertIn(topic, text.lower())

    def test_spec_covers_abuse_and_limits(self):
        text = (ROOT / "SPEC.md").read_text(encoding="utf-8").lower()
        for topic in (
            "flooding",
            "provenance forgery",
            "digitisation gaming",
            "honest limits",
            "no fabricated numbers",
        ):
            self.assertIn(topic, text)


class AggregationTest(unittest.TestCase):
    def test_means_over_seeds(self):
        runs = [stub_run_scenario("rare_access", seed) for seed in (1, 2, 3)]
        means = bench_mod.aggregate(runs)
        # archive base = seed -> mean_latency mean of 1,2,3 == 2.0
        self.assertEqual(means["archive"]["mean_latency"], 2.0)
        self.assertEqual(means["archive"]["runs"], 3)
        # hot is index 2 -> base = seed+2 -> mean 4.0
        self.assertEqual(means["hot"]["mean_latency"], 4.0)
        self.assertNotIn("policy", means["archive"])

    def test_aggregate_rejects_zero_runs(self):
        with self.assertRaises(bench_mod.BenchError):
            bench_mod.aggregate([])

    def test_run_benchmark_document_shape(self):
        document = bench_mod.run_benchmark(
            stub_run_scenario, scenarios=("popular",), seeds=(1, 2)
        )
        self.assertTrue(document["simulation"])
        entry = document["scenarios"]["popular"]
        self.assertEqual(entry["seeds"], [1, 2])
        self.assertEqual(len(entry["raw"]), 2)
        self.assertEqual(
            set(entry["policies"]), set(bench_mod.POLICIES)
        )

    def test_raw_runs_strip_bulky_per_item_detail(self):
        def bulky(scenario, seed):
            result = stub_run_scenario(scenario, seed)
            for metrics in result["policies"].values():
                metrics["provenance"] = {"item-1": [{"event": "handled"}]}
                metrics["final_conditions"] = {"item-1": 0.9}
                metrics["fulfilled_latencies"] = [1.0, 2.0]
            return result

        document = bench_mod.run_benchmark(
            bulky, scenarios=("popular",), seeds=(1,)
        )
        raw = document["scenarios"]["popular"]["raw"][0]
        for metrics in raw["policies"].values():
            for key in bench_mod.BULKY_RAW_KEYS:
                self.assertNotIn(key, metrics)
            # Scalar metrics stay, so every mean remains auditable.
            self.assertIn("mean_latency", metrics)
            self.assertIn("total_cost", metrics)

    def test_parse_seeds(self):
        self.assertEqual(bench_mod.parse_seeds("1, 2,3"), (1, 2, 3))
        with self.assertRaises(ValueError):
            bench_mod.parse_seeds("1,nope")
        with self.assertRaises(ValueError):
            bench_mod.parse_seeds("")


class ValidationTest(unittest.TestCase):
    def test_valid_result_passes(self):
        result = stub_run_scenario("bursty", 1)
        self.assertIs(
            bench_mod.validate_scenario_result(result, "bursty", 1), result
        )

    def test_missing_policy_rejected(self):
        result = stub_run_scenario("bursty", 1)
        del result["policies"]["hot"]
        with self.assertRaises(bench_mod.BenchError):
            bench_mod.validate_scenario_result(result, "bursty", 1)

    def test_missing_metric_rejected(self):
        result = stub_run_scenario("bursty", 1)
        del result["policies"]["archive"]["p95_latency"]
        with self.assertRaises(bench_mod.BenchError):
            bench_mod.validate_scenario_result(result, "bursty", 1)

    def test_non_numeric_metric_rejected(self):
        result = stub_run_scenario("bursty", 1)
        result["policies"]["archive"]["total_cost"] = "lots"
        with self.assertRaises(bench_mod.BenchError):
            bench_mod.validate_scenario_result(result, "bursty", 1)

    def test_accounting_violation_rejected(self):
        result = stub_run_scenario("bursty", 1)
        result["policies"]["archive"]["unfulfilled"] = 5
        with self.assertRaises(bench_mod.BenchError):
            bench_mod.validate_scenario_result(result, "bursty", 1)

    def test_non_dict_rejected(self):
        with self.assertRaises(bench_mod.BenchError):
            bench_mod.validate_scenario_result([], "bursty", 1)


class BenchRefusalTest(unittest.TestCase):
    def test_missing_core_refuses_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "results.json"
            code, _stdout, stderr = capture(
                bench_mod.main, ["--out", str(out)], loader=missing_loader
            )
            self.assertEqual(code, 2)
            self.assertIn("refusing to fabricate", stderr)
            self.assertFalse(out.exists())

    def test_core_failure_is_exit_1_and_writes_nothing(self):
        def exploding(scenario, seed):
            raise RuntimeError("core blew up")

        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "results.json"
            code, _stdout, stderr = capture(
                bench_mod.main, ["--out", str(out)], run_scenario=exploding
            )
            self.assertEqual(code, 1)
            self.assertIn("core blew up", stderr)
            self.assertFalse(out.exists())

    def test_malformed_core_output_is_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "results.json"
            code, _stdout, _stderr = capture(
                bench_mod.main,
                ["--out", str(out)],
                run_scenario=lambda scenario, seed: {"policies": {}},
            )
            self.assertEqual(code, 1)
            self.assertFalse(out.exists())

    def test_bad_seeds_is_usage_exit_2(self):
        code, _stdout, _stderr = capture(
            bench_mod.main, ["--seeds", "a,b"], run_scenario=stub_run_scenario
        )
        self.assertEqual(code, 2)

    def test_success_writes_auditable_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "results.json"
            code, stdout, _stderr = capture(
                bench_mod.main,
                ["--out", str(out), "--seeds", "1,2",
                 "--scenario", "rare_access"],
                run_scenario=stub_run_scenario,
            )
            self.assertEqual(code, 0)
            document = json.loads(out.read_text(encoding="utf-8"))
            entry = document["scenarios"]["rare_access"]
            self.assertEqual(entry["seeds"], [1, 2])
            self.assertEqual(len(entry["raw"]), 2)
            self.assertEqual(
                entry["policies"]["archive"]["mean_latency"], 1.5
            )
            self.assertIn("rare_access", stdout)


class CliLogicTest(unittest.TestCase):
    def test_no_args_and_unknown_command_are_usage(self):
        self.assertEqual(capture(cli.main, [])[0], 2)
        self.assertEqual(capture(cli.main, ["frobnicate"])[0], 2)

    def test_help_is_success(self):
        code, stdout, _stderr = capture(cli.main, ["--help"])
        self.assertEqual(code, 0)
        self.assertIn("demo", stdout)

    def test_bad_scenario_and_seed_are_usage(self):
        self.assertEqual(
            capture(cli.main, ["sim", "nope"], run_scenario=stub_run_scenario)[0],
            2,
        )
        self.assertEqual(
            capture(
                cli.main, ["sim", "popular", "notanint"],
                run_scenario=stub_run_scenario,
            )[0],
            2,
        )
        self.assertEqual(
            capture(
                cli.main, ["demo", "--bogus"], run_scenario=stub_run_scenario
            )[0],
            2,
        )

    def test_missing_core_refuses_all_subcommands(self):
        for argv in (["demo"], ["sim"], ["bench"]):
            code, _stdout, stderr = capture(cli.main, argv, loader=missing_loader)
            self.assertEqual(code, 2, argv)
            self.assertIn("refusing to fabricate", stderr)

    def test_demo_with_stub_core(self):
        code, stdout, _stderr = capture(
            cli.main, ["demo"], run_scenario=stub_run_scenario
        )
        self.assertEqual(code, 0)
        for policy in bench_mod.POLICIES:
            self.assertIn(policy, stdout)
        self.assertIn("simulation", stdout)

    def test_sim_with_stub_core_prints_json(self):
        code, stdout, _stderr = capture(
            cli.main, ["sim", "popular", "7"], run_scenario=stub_run_scenario
        )
        self.assertEqual(code, 0)
        document = json.loads(stdout)
        self.assertEqual(document["scenario"], "popular")
        self.assertEqual(document["seed"], 7)
        self.assertEqual(set(document["policies"]), set(bench_mod.POLICIES))

    def test_sim_option_forms(self):
        code, stdout, _stderr = capture(
            cli.main,
            ["sim", "--scenario=fragile_heavy", "--seed", "3"],
            run_scenario=stub_run_scenario,
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["scenario"], "fragile_heavy")

    def test_core_failure_is_exit_1(self):
        def exploding(scenario, seed):
            raise RuntimeError("nope")

        code, _stdout, _stderr = capture(
            cli.main, ["demo"], run_scenario=exploding
        )
        self.assertEqual(code, 1)


class CliExecutableTest(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(ROOT / "bin" / "archive")] + list(args),
            capture_output=True,
            text=True,
            cwd=str(ROOT),
        )

    def test_executable_bit_set(self):
        mode = (ROOT / "bin" / "archive").stat().st_mode
        self.assertTrue(mode & stat.S_IXUSR, "bin/archive must be executable")
        self.assertTrue(os.access(ROOT / "bin" / "archive", os.X_OK))

    def test_usage_exit_codes(self):
        self.assertEqual(self.run_cli().returncode, 2)
        self.assertEqual(self.run_cli("--help").returncode, 0)
        self.assertEqual(self.run_cli("frobnicate").returncode, 2)
        self.assertEqual(self.run_cli("sim", "nope").returncode, 2)

    def test_behaviour_matches_core_presence(self):
        # Whichever slice landed first, behaviour must be honest:
        # core absent -> refusal (2); core present -> real run (0).
        demo = self.run_cli("demo")
        sim = self.run_cli("sim", "rare_access", "1")
        if bench_mod.core_present():
            self.assertEqual(demo.returncode, 0, demo.stderr)
            self.assertEqual(sim.returncode, 0, sim.stderr)
            document = json.loads(sim.stdout)
            self.assertEqual(
                set(document["policies"]), set(bench_mod.POLICIES)
            )
        else:
            self.assertEqual(demo.returncode, 2, demo.stdout)
            self.assertEqual(sim.returncode, 2, sim.stdout)
            self.assertIn("refusing to fabricate", demo.stderr)

    def test_bench_refusal_does_not_create_results(self):
        if bench_mod.core_present():
            self.skipTest("core present; refusal path covered by stub tests")
        results = ROOT / "bench" / "results.json"
        before = results.read_bytes() if results.exists() else None
        proc = self.run_cli("bench")
        self.assertEqual(proc.returncode, 2)
        after = results.read_bytes() if results.exists() else None
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
