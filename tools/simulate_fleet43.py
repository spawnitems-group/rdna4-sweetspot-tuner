"""Offline paired search / Offline-Vergleich der Suchversionen 4.2 und 4.3."""
import argparse
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from multiprocessing import get_context
from pathlib import Path
from statistics import median
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backends.sim_fleet import Case, POPULATIONS, plan
from tools.fleet_baseline import baseline, current, SHA256_42
from tools.fleet_pair import paired


ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("capabilities/__init__.py", "engine/search.py", "engine/options.py", "engine/evidence.py",
           "engine/candidates.py", "engine/probe.py", "backends/scenarios.py", "backends/sim_fleet.py",
           "backends/sim_expert.py", "backends/sim_loads.py", "backends/sim_measurement.py",
           "tools/fleet_baseline.py", "tools/fleet_oracle.py", "tools/fleet_pair.py", "tools/simulate_fleet43.py")
COSTS = ("seconds", "writes", "probes", "errors", "retries", "outliers")
VERSIONS = ("old", "new")


def fingerprint():
    digest = hashlib.sha256()
    for path in SOURCES:
        digest.update((path + "\n").encode())
        digest.update((ROOT / path).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def validate_plan():
    # Prove disjoint identifier intervals algebraically, without constructing
    # a single reserved card. Each stream has 32 index bits and 8 lane bits.
    prefixes, seeds = set(), set()
    for population in POPULATIONS:
        if population.key in prefixes or not 0 < population.split < population.count < 2**32:
            raise ValueError("Invalid population or overlapping case ID range")
        prefixes.add(population.key)
        for seed in (population.development_seed, population.holdout_seed):
            if seed in seeds or not 0 <= seed < 2**32:
                raise ValueError("Overlapping random streams")
            seeds.add(seed)


def _worker():
    baseline()
    current()


def _case(population, index, split):
    if split == "development":
        return population.development(index)
    if split == "holdout" and population.split <= index < population.count:
        return Case(population.key, index, population.holdout_seed)
    raise ValueError("Invalid case partition")


def _block(task):
    population, start, stop, split = task
    return [paired(_case(population, index, split)) for index in range(start, stop)]


def rows(population, start, count, jobs=1, batch=64, *, split="development"):
    low, high = (0, population.split) if split == "development" else (population.split, population.count)
    if (split not in ("development", "holdout") or start < low or count <= 0 or start + count > high
            or not 1 <= jobs <= 16 or not 1 <= batch <= 512):
        raise ValueError("Ungültige Gruppe oder Parallelität. / Invalid range or worker count.")
    tasks = ((population, i, min(start + count, i + batch), split) for i in range(start, start + count, batch))
    if jobs == 1:
        for task in tasks:
            yield from _block(task)
        return
    workers = min(jobs, (count + batch - 1) // batch)
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn"), initializer=_worker) as pool:
        # Keep bounded memory even on Python releases with eager Executor.map.
        pending = deque()
        for task in tasks:
            pending.append(pool.submit(_block, task))
            if len(pending) >= workers * 3:
                yield from pending.popleft().result()
        while pending:
            yield from pending.popleft().result()


def _stats(values):
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return dict(n=len(values), mean=round(sum(values) / len(values), 6), median=round(median(ordered), 6),
                p95=ordered[(95 * len(values) - 1) // 100], minimum=ordered[0], maximum=ordered[-1])


def _quality(result):
    return result["verdict"] == "improve" and not result["false_positive"] and not result["issues"]


def _metrics(result):
    data = {"count": 1, result["verdict"]: 1, "false_positive": int(result["false_positive"]),
            "missed": int(result["missed"]), "protocol_issues": int(bool(result["issues"])),
            "supported_success": int(_quality(result)), "restricted_features": int(bool(result["unsupported"]))}
    for key in COSTS:
        data[key] = result[key]
    if "retest" in result:
        data["retest_available"] = int(result["retest"]["status"] == "available")
        data["retest_seconds"] = result["retest"]["seconds"]
    if "unbiased" in result:
        control = result["unbiased"]
        data.update(control_count=1, control_changed_verdict=int(control["verdict"] != result["verdict"]),
                    control_false_positive=int(bool(control["constraints"])), control_seconds=control["seconds"],
                    control_protocol_issues=int(bool(control["issues"])))
    return data


def run(population, start, count, jobs, *, split="development", progress=False):
    validate_plan()
    began = time.perf_counter()
    totals = {v: Counter() for v in VERSIONS}
    findings = {v: Counter() for v in VERSIONS}
    fields = ("tag", "model", "generation", "goal", "safety")
    breakdown = {field: {v: defaultdict(Counter) for v in VERSIONS} for field in fields}
    seconds, gains = ({v: [] for v in VERSIONS} for _ in range(2))
    by_goal = {v: defaultdict(list) for v in VERSIONS}
    decisions, retests = Counter(), Counter()
    best, examples, repeats = [], defaultdict(list), []
    digest = hashlib.sha256()
    observed = 0
    alternatives = Counter()
    for row in rows(population, start, count, jobs, split=split):
        expected = _case(population, start + observed, split)
        if ((row["uid"], row["seed"], row["generation"], row["model"], row["goal"], row["safety"])
                != (expected.uid, expected.seed, expected.generation, expected.model, expected.goal, expected.safety)):
            raise RuntimeError("Unexpected case identity or order")
        if observed in (0, count // 2, count - 1):
            # Independent worker/parent replay. These are never counted as new cases.
            if row != paired(expected):
                raise RuntimeError("Non-reproducible simulation " + expected.uid)
            repeats.append(expected.uid)
        observed += 1
        digest.update((json.dumps(row, sort_keys=True, allow_nan=False) + "\n").encode())
        for field in ("sampled", "improvements", "material"):
            alternatives[field] += row["alternatives"][field]
        if row["alternatives"]["material"]:
            best.append(row["alternatives"]["best_gain_pct"])
        old, new = row["old"], row["new"]
        if progress and (new["issues"] or new["constraints"]):
            print(row["uid"], new["issues"], new["constraints"], new["values"], file=sys.stderr, flush=True)
        if progress and observed % 15000 == 0:
            print(population.key, observed, "/", count, file=sys.stderr, flush=True)
        decisions[("both" if _quality(old) else "new_only") if _quality(new) else
                  ("old_only" if _quality(old) else "neither")] += 1
        if new.get("retest"):
            status = new["retest"]["status"]
            retests[status] += 1
            if status == "available" and len(examples["retest_available"]) < 5:
                examples["retest_available"].append(row["uid"])
        for version in VERSIONS:
            result = row[version]
            metrics = _metrics(result)
            totals[version].update(metrics)
            seconds[version].append(result["seconds"])
            for field in fields:
                breakdown[field][version][str(row[field])].update(metrics)
            if _quality(result):
                gains[version].append(result["true_gain_pct"])
                by_goal[version][row["goal"]].append(result["true_gain_pct"])
            for issue in (*result["issues"], *result["constraints"]):
                findings[version][issue] += 1
                ids = examples[version + "_" + issue]
                if len(ids) < (64 if version == "new" else 4):
                    ids.append(row["uid"])
    if observed != count or sum(retests.values()) != totals["new"]["missed"]:
        raise RuntimeError("Incomplete paired campaign")
    outcomes = breakdown.pop("tag")
    report = dict(population=population.key, seed=expected.seed, split=split, start=start, count=observed,
                  alternatives=alternatives, best_material_gain_pct=_stats(best),
                  digest=digest.hexdigest(), baseline_sha256=SHA256_42, totals=totals, findings=findings,
                  by_scenario=outcomes, paired_supported_success=decisions, retest=retests,
                  simulated_seconds={v: _stats(seconds[v]) for v in VERSIONS},
                  supported_gain_pct={v: _stats(gains[v]) for v in VERSIONS},
                  gain_by_goal_pct={v: {k: _stats(xs) for k, xs in by_goal[v].items()} for v in VERSIONS},
                  examples=dict(examples), repeated_ids=repeats, wall_seconds=round(time.perf_counter() - began, 3))
    for field in fields[1:]:
        report["by_" + field] = breakdown[field]
    if count == 1:
        report["case"] = row
    return report


def series(split, jobs):
    stamp = fingerprint()
    reports = []
    for group in POPULATIONS:
        start, stop = (0, group.split) if split == "development" else (group.split, group.count)
        report = run(group, start, stop - start, jobs, split=split, progress=True)
        if stamp != fingerprint():
            raise RuntimeError("Search or model changed during comparison")
        reports.append(report)
        print(group.key, report["count"], "pairs", report["wall_seconds"], "s", file=sys.stderr, flush=True)
    return dict(schema="sweetspot/paired-search/1", mode="offline", split=split, plan=plan(),
                count=sum(r["count"] for r in reports), results=reports, source_digest=stamp,
                jobs=jobs, python=sys.version.split()[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    groups = {p.key: p for p in POPULATIONS}
    parser.add_argument("--group", choices=tuple(groups), default="cards", help="Fallgruppe / population")
    parser.add_argument("--split", choices=("development", "holdout"), default="development",
                        help="Entwicklung oder Schlussprüfung / development or holdout")
    parser.add_argument("--all", action="store_true", help="Alle drei vollständigen Gruppen / all three full groups")
    parser.add_argument("--count", type=int, default=128, help="Paare / pairs")
    parser.add_argument("--start", type=int, help="Startindex / first index")
    parser.add_argument("--jobs", type=int, default=1, help="Parallelprozesse / workers (1–16)")
    args = parser.parse_args()
    group = groups[args.group]
    try:
        if args.all:
            report = series(args.split, args.jobs)
            results = report["results"]
        else:
            start = args.start if args.start is not None else (0 if args.split == "development" else group.split)
            report = run(group, start, args.count, args.jobs, split=args.split)
            results = [report]
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return int(any(r["findings"]["new"] or r["retest"].get("protocol_failure") for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
