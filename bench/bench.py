#!/usr/bin/env python3
"""Benchmark harness for Archive Protocol.

Runs the four scenarios from CONTRACT.md across several seeds via
``archive.sim.run_scenario``, aggregates per-policy means, and writes
``bench/results.json`` (per-seed raw results retained so every mean
can be audited).

If the simulation core (Slice A, the ``archive/`` package) is absent
or incomplete, this harness REFUSES: it prints a clear error and
exits 2 without writing any results file. It never fabricates
numbers. Malformed results from a present core are a failure
(exit 1), also without writing a results file.

Exit codes: 0 success / 2 usage-or-missing-core / 1 failure.
Python stdlib only.
"""

import argparse
import importlib
import importlib.util
import json
import pathlib
import sys

SCENARIOS = ("rare_access", "popular", "bursty", "fragile_heavy")
POLICIES = ("archive", "archive_no_digitise", "hot")
DEFAULT_SEEDS = (1, 2, 3, 4, 5)

# Metric keys the core must report per policy (CONTRACT.md, Slice A).
REQUIRED_METRICS = (
    "policy",
    "requests",
    "fulfilled",
    "unfulfilled",
    "mean_latency",
    "p95_latency",
    "total_cost",
    "mean_condition",
    "min_condition",
    "digitised",
    "restorations_completed",
    "restoration_backlog",
    "handling_events",
)

# Per-item/per-slip detail the core returns for inspection. Retained in
# ``sim`` output, but stripped from the benchmark's raw runs: with four
# scenarios x five seeds x three policies it bloated results.json to
# several MB of provenance chains, while every aggregated mean stays
# auditable from the scalar metrics that remain.
BULKY_RAW_KEYS = ("provenance", "final_conditions", "fulfilled_latencies")

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_OUT = REPO_ROOT / "bench" / "results.json"


class MissingCoreError(Exception):
    """The archive/ simulation core is absent or incomplete (exit 2)."""


class BenchError(Exception):
    """The core ran but produced unusable results (exit 1)."""


def load_run_scenario():
    """Return ``archive.sim.run_scenario`` or raise MissingCoreError.

    A core that exists but fails to import for its own reasons is a
    failure, not "missing": that exception propagates to the caller.
    """
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    try:
        spec = importlib.util.find_spec("archive.sim")
    except (ImportError, ValueError):
        spec = None
    if spec is None:
        raise MissingCoreError(
            "simulation core not found: archive/sim.py (Slice A) has not "
            "landed yet; refusing to fabricate benchmark results"
        )
    module = importlib.import_module("archive.sim")
    run_scenario = getattr(module, "run_scenario", None)
    if not callable(run_scenario):
        raise MissingCoreError(
            "simulation core incomplete: archive.sim.run_scenario is "
            "missing; refusing to fabricate benchmark results"
        )
    return run_scenario


def core_present():
    """True if a usable archive.sim.run_scenario can be loaded."""
    try:
        load_run_scenario()
    except MissingCoreError:
        return False
    return True


def validate_scenario_result(result, scenario, seed):
    """Check one run_scenario return value against the contract.

    Raises BenchError on any shape/accounting violation. Returns the
    result unchanged on success.
    """
    if not isinstance(result, dict):
        raise BenchError(
            "run_scenario(%r, %r) returned %s, expected dict"
            % (scenario, seed, type(result).__name__)
        )
    policies = result.get("policies")
    if not isinstance(policies, dict):
        raise BenchError(
            "run_scenario(%r, %r) has no 'policies' dict" % (scenario, seed)
        )
    for policy in POLICIES:
        metrics = policies.get(policy)
        if not isinstance(metrics, dict):
            raise BenchError(
                "run_scenario(%r, %r) missing metrics for policy %r"
                % (scenario, seed, policy)
            )
        for key in REQUIRED_METRICS:
            if key not in metrics:
                raise BenchError(
                    "policy %r in scenario %r seed %r missing metric %r"
                    % (policy, scenario, seed, key)
                )
            if key != "policy" and not _is_number(metrics[key]):
                raise BenchError(
                    "metric %r for policy %r in scenario %r seed %r is "
                    "not numeric: %r" % (key, policy, scenario, seed, metrics[key])
                )
        if metrics["fulfilled"] + metrics["unfulfilled"] != metrics["requests"]:
            raise BenchError(
                "accounting violated for policy %r in scenario %r seed %r: "
                "fulfilled + unfulfilled != requests" % (policy, scenario, seed)
            )
    return result


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def aggregate(runs):
    """Mean of every numeric metric across runs, per policy.

    ``runs`` is a list of validated run_scenario results for one
    scenario. Returns ``{policy: {metric: mean, ..., "runs": n}}``.
    Non-numeric metrics (e.g. the policy name) are not averaged.
    """
    if not runs:
        raise BenchError("cannot aggregate zero runs")
    out = {}
    for policy in POLICIES:
        keys = []
        for run in runs:
            for key, value in run["policies"][policy].items():
                if _is_number(value) and key not in keys:
                    keys.append(key)
        means = {}
        for key in keys:
            values = [run["policies"][policy][key] for run in runs
                      if _is_number(run["policies"][policy].get(key))]
            means[key] = round(sum(values) / len(values), 6)
        means["runs"] = len(runs)
        out[policy] = means
    return out


def run_benchmark(run_scenario, scenarios=SCENARIOS, seeds=DEFAULT_SEEDS):
    """Run all scenarios x seeds and build the results document.

    Pure with respect to the filesystem: writes nothing. Raises
    BenchError on malformed core output; exceptions raised by the
    core itself propagate.
    """
    scenarios = tuple(scenarios)
    seeds = tuple(seeds)
    if not scenarios:
        raise BenchError("no scenarios to run")
    if not seeds:
        raise BenchError("no seeds to run")
    document = {
        "generated_by": "bench/bench.py",
        "simulation": True,
        "note": (
            "Simulation results from archive.sim.run_scenario on the "
            "seeds listed; latencies in ticks, costs in abstract cost "
            "units. Per-seed raw results retained under 'raw' so every "
            "mean can be audited."
        ),
        "scenarios": {},
    }
    for scenario in scenarios:
        runs = []
        for seed in seeds:
            result = run_scenario(scenario, seed)
            runs.append(validate_scenario_result(result, scenario, seed))
        document["scenarios"][scenario] = {
            "seeds": list(seeds),
            "policies": aggregate(runs),
            "raw": [_strip_bulky(run) for run in runs],
        }
    return document


def _strip_bulky(result):
    """Copy of a run_scenario result without BULKY_RAW_KEYS per policy."""
    stripped = dict(result)
    stripped["policies"] = {
        policy: {k: v for k, v in metrics.items()
                 if k not in BULKY_RAW_KEYS}
        for policy, metrics in result["policies"].items()
    }
    return stripped


def format_summary(document):
    """Human-readable table of aggregated means (words + numbers)."""
    lines = [
        "Archive Protocol benchmark (simulation; latency in ticks, "
        "cost in cost units)",
    ]
    header = "%-16s %-20s %10s %10s %10s %10s %10s" % (
        "scenario", "policy", "mean_lat", "p95_lat", "cost",
        "condition", "backlog",
    )
    for scenario, data in document["scenarios"].items():
        lines.append("")
        lines.append(
            "%s (seeds %s, means over %d runs)"
            % (scenario, data["seeds"], len(data["raw"]))
        )
        lines.append(header)
        for policy in POLICIES:
            m = data["policies"][policy]
            lines.append(
                "%-16s %-20s %10.2f %10.2f %10.2f %10.3f %10.2f"
                % (
                    scenario,
                    policy,
                    m.get("mean_latency", float("nan")),
                    m.get("p95_latency", float("nan")),
                    m.get("total_cost", float("nan")),
                    m.get("mean_condition", float("nan")),
                    m.get("restoration_backlog", float("nan")),
                )
            )
    return "\n".join(lines)


def parse_seeds(text):
    """Parse '1,2,3' into a tuple of ints; ValueError on bad input."""
    seeds = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise ValueError("empty seed in %r" % text)
        seeds.append(int(part))  # int() raises ValueError itself
    if not seeds:
        raise ValueError("no seeds given")
    return tuple(seeds)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="bench",
        description="Run the Archive Protocol benchmark (simulation). "
        "Refuses (exit 2) if the archive/ core is absent.",
    )
    parser.add_argument(
        "--seeds",
        default=",".join(str(s) for s in DEFAULT_SEEDS),
        help="comma-separated seeds (default: %(default)s)",
    )
    parser.add_argument(
        "--scenario",
        action="append",
        choices=list(SCENARIOS),
        dest="scenarios",
        help="scenario to run; repeatable (default: all four)",
    )
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="results file to write (default: bench/results.json)",
    )
    return parser


def main(argv=None, run_scenario=None, loader=None):
    """Benchmark entry point. Returns an exit code (0/2/1).

    ``run_scenario`` / ``loader`` are injectable for tests; by default
    the real core is loaded and its absence is a refusal (exit 2).
    """
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse usage error / --help
        return 0 if exc.code == 0 else 2
    try:
        seeds = parse_seeds(args.seeds)
    except ValueError as exc:
        print("error: bad --seeds: %s" % exc, file=sys.stderr)
        return 2
    scenarios = tuple(args.scenarios) if args.scenarios else SCENARIOS

    if run_scenario is None:
        try:
            run_scenario = (loader or load_run_scenario)()
        except MissingCoreError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 2
        except Exception as exc:  # core present but broken
            print("error: failed to load simulation core: %s" % exc,
                  file=sys.stderr)
            return 1

    try:
        document = run_benchmark(run_scenario, scenarios, seeds)
    except BenchError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    except Exception as exc:  # core raised mid-run
        print("error: benchmark run failed: %s" % exc, file=sys.stderr)
        return 1

    out_path = pathlib.Path(args.out)
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(document, indent=2) + "\n",
                            encoding="utf-8")
    except OSError as exc:
        print("error: cannot write %s: %s" % (out_path, exc), file=sys.stderr)
        return 1
    print(format_summary(document))
    print("\nwrote %s" % out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
