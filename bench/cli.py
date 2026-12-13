"""Command-line interface for Archive Protocol (Slice B).

``bin/archive demo|bench|sim``:

- ``demo``  prints a small real run (one scenario, one seed, table).
- ``bench`` runs the full benchmark and writes bench/results.json.
- ``sim``   runs one scenario and prints its metrics as JSON.

Exit codes: 0 success / 2 usage-or-missing-core / 1 failure.
When the simulation core (``archive/``, Slice A) is absent, every
subcommand refuses with exit 2 rather than fabricating output.
Python stdlib only.
"""

import json
import sys

from bench import bench as bench_mod

USAGE = """\
usage: archive <command> [options]

Reading-room storage simulation: request slips, archivist retrieval,
handling rules, restoration queue, digitisation on demand.

commands:
  demo [--scenario NAME] [--seed N]
      print a small real run as a table
      (default scenario: rare_access, default seed: 1)
  bench [--seeds 1,2,3] [--scenario NAME]... [--out PATH]
      run all scenarios across seeds, write bench/results.json
  sim [SCENARIO] [SEED] [--scenario NAME] [--seed N]
      run one scenario, print metrics as JSON
      (default scenario: rare_access, default seed: 1)

scenarios: rare_access, popular, bursty, fragile_heavy
exit codes: 0 success / 2 usage-or-missing-core / 1 failure
"""


class UsageError(Exception):
    """Bad command line (exit 2)."""


def _parse_scenario_seed(args, allow_positional):
    """Parse [--scenario NAME] [--seed N] plus optional positionals."""
    scenario = "rare_access"
    seed = 1
    positional = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--scenario":
            i += 1
            if i >= len(args):
                raise UsageError("--scenario needs a value")
            scenario = args[i]
        elif arg.startswith("--scenario="):
            scenario = arg.split("=", 1)[1]
        elif arg == "--seed":
            i += 1
            if i >= len(args):
                raise UsageError("--seed needs a value")
            seed = _parse_seed(args[i])
        elif arg.startswith("--seed="):
            seed = _parse_seed(arg.split("=", 1)[1])
        elif arg.startswith("-"):
            raise UsageError("unknown option: %s" % arg)
        else:
            positional.append(arg)
        i += 1
    if positional:
        if not allow_positional:
            raise UsageError("unexpected argument: %s" % positional[0])
        if len(positional) > 2:
            raise UsageError("too many arguments: %s" % " ".join(positional))
        scenario = positional[0]
        if len(positional) == 2:
            seed = _parse_seed(positional[1])
    if scenario not in bench_mod.SCENARIOS:
        raise UsageError(
            "unknown scenario %r (choose from: %s)"
            % (scenario, ", ".join(bench_mod.SCENARIOS))
        )
    return scenario, seed


def _parse_seed(text):
    try:
        return int(text)
    except ValueError:
        raise UsageError("seed must be an integer, got %r" % text)


def format_demo(result):
    """Table for one validated run_scenario result."""
    lines = [
        "Archive Protocol demo (simulation; latency in ticks, "
        "cost in cost units)",
        "scenario: %s   seed: %s"
        % (result.get("scenario", "?"), result.get("seed", "?")),
        "",
        "%-20s %8s %10s %10s %10s %10s %9s %9s"
        % ("policy", "served", "mean_lat", "p95_lat", "cost",
           "condition", "digitised", "backlog"),
    ]
    for policy in bench_mod.POLICIES:
        m = result["policies"][policy]
        lines.append(
            "%-20s %8s %10.2f %10.2f %10.2f %10.3f %9s %9s"
            % (
                policy,
                "%s/%s" % (m["fulfilled"], m["requests"]),
                m["mean_latency"],
                m["p95_latency"],
                m["total_cost"],
                m["mean_condition"],
                m["digitised"],
                m["restoration_backlog"],
            )
        )
    lines.append("")
    lines.append(
        "Digitisation is not preservation of the original; see SPEC.md."
    )
    return "\n".join(lines)


def _load_core(loader):
    """Return run_scenario, or raise MissingCoreError / propagate."""
    return (loader or bench_mod.load_run_scenario)()


def main(argv=None, run_scenario=None, loader=None):
    """CLI entry point. Returns an exit code (0/2/1).

    ``run_scenario`` / ``loader`` are injectable for tests.
    """
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(USAGE, file=sys.stderr)
        return 2
    command, rest = argv[0], argv[1:]
    if command in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    if command not in ("demo", "bench", "sim"):
        print("error: unknown command %r\n" % command, file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2
    if rest and rest[0] in ("-h", "--help"):
        print(USAGE)
        return 0

    if command == "bench":
        # bench has its own argument parsing and refusal handling.
        return bench_mod.main(rest, run_scenario=run_scenario, loader=loader)

    try:
        scenario, seed = _parse_scenario_seed(
            rest, allow_positional=(command == "sim")
        )
    except UsageError as exc:
        print("error: %s\n" % exc, file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2

    if run_scenario is None:
        try:
            run_scenario = _load_core(loader)
        except bench_mod.MissingCoreError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 2
        except Exception as exc:  # core present but broken
            print("error: failed to load simulation core: %s" % exc,
                  file=sys.stderr)
            return 1

    try:
        result = run_scenario(scenario, seed)
        bench_mod.validate_scenario_result(result, scenario, seed)
    except bench_mod.BenchError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    except Exception as exc:  # core raised mid-run
        print("error: simulation run failed: %s" % exc, file=sys.stderr)
        return 1

    if command == "demo":
        print(format_demo(result))
    else:  # sim
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
