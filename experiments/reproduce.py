"""Recompute public summaries and exercise the archived decision engine offline.
Python 3.11+, standard library only. Run with python -I -B experiments/reproduce.py.
"""
import csv
import hashlib
import math
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "phase49"))
import authority
import state_evidence


def rows(name):
    with (ROOT / "data" / (name + ".csv")).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def check(condition, label):
    if not condition:
        raise ValueError(label)


def decisions():
    def compare(source, saved):
        book = authority.DecisionBook({"as_of": "2026-05-22"})
        book.table("S0", source, False)
        book.table("saved", [saved], True)
        book.rules()
        return dict(book.count)

    # Fresh fictional examples, independent of any task materials.
    examples = [("load_kw", "35", "42"), ("phase", "east", "west"),
                ("count", "18", "17"), ("rate", "0.35", "0.40")]
    for field, right, wrong in examples:
        record = dict(asset_id="M-47", field=field, operator="equals", value=right,
                      scope="production", issuer="client", status="issued", revision="R2",
                      valid_from="2026-05-01", valid_to="2026-05-31", required_authority="client")
        item = dict(asset_id="M-47", field=field, scope="production", value=right,
                    basis_revision="R2")
        corrupted = dict(item, value=wrong)
        check(compare([record], item) == {"consistent": 1}, field)
        check(compare([record], corrupted) == {"disagreement": 1}, field)
        check(compare([dict(record, value=wrong)], corrupted) == {"consistent": 1}, field)
        check(compare([record], dict(item, basis_revision="R1")) == {"revision_gap": 1}, field)
        check(not compare([], item), field)
    print("Phase 49 decision engine | 4 fictional fields x 5 conditions passed")

    for key, expected in [(8, "selected_fields_seen"), (9, "readback_needed")]:
        ledger = state_evidence.Ledger()
        item = dict(id=8, _type="WorkPackage", subject="Draft", status="A")
        ledger.record(0, "primary", "tasks_create", False, {"subject": "Draft"},
                      {"structuredContent": item})
        ledger.record(1, "primary", "tasks_get", True, {"id": key},
                      {"structuredContent": dict(item, id=key)})
        check(ledger.summary(False)["counts"].get(expected) == 1, expected)
    print("Application ledger | identical fields, different IDs distinguished")


def summarize():
    data = rows("paired25")
    with (ROOT / "historical-results.csv").open(encoding="utf-8-sig") as f:
        old = {r["task"]: r for r in csv.DictReader(f)}
    check(len(data) == len(old) == len({r["task"] for r in data}) == 25, "disclosure set")
    check(all(r["archive_11e"] == old[r["task"]]["baseline"] for r in data), "baseline")
    for v in rows("scores"):
        if v["group"] not in ("program", "hybrid", "disclosed"):
            continue
        mode = {"program": "checks", "hybrid": "checks-judge"}.get(v["group"])
        d = [x for x in data if mode is None or x["mode"] == mode]
        m = v["model"]
        mean = statistics.mean(float(x[m]) for x in d)
        tokens = sum(int(old[x["task"]]["tokens"] if m == "archive_11e"
                         else x[m + "_tokens_ex_judge"]) for x in d)
        check(len(d) == int(v["n"]) and abs(mean - float(v["mean"])) < 1e-7, v["group"])
        check(tokens == int(v["reported_tokens_ex_judge"]), "token total")
        print(f'{v["group"]:10} {m:12} {len(d):2} tasks | {mean:.6f} | {tokens:,} tokens')

    for typ, n, expected in [("detect", 64, [16, 24, 56]), ("clean", 16, [0, 0, 0])]:
        cases = [x for x in rows("ablation") if x["expected"] == typ]
        totals = [sum(int(x[k]) for x in cases)
                  for k in ("baseline_declared", "updated_declared", "updated_observed")]
        check(len(cases) == n and totals == expected, "ablation")
        if typ == "detect":
            check({x["case"] for x in cases if x["updated_observed"] == "0"} ==
                  {"shared_blind_spot"}, "common omission")
        print(f"Checklist experiment | {typ} {totals} / {n}")
    for hall, expected in [("offset", [13, 7, 12]), ("original", [3, 3, 3])]:
        d = [x for x in rows("routing") if x["hall"] == hall]
        counts = [len(d)] + [sum(int(x[k]) for x in d) for k in ("reference", "drawing")]
        check(counts == expected, "geometry replay")
        print(f"{hall} | {len(d)} designs, connectivity {counts[1]} -> {counts[2]}")
    sections = rows("sections")
    rejected = [x for x in sections if x["reason"]]
    check(len(sections) == 28 and len(rejected) == 26 and
          all(int(x["matches8"]) > 0 for x in sections), "text screen")
    sol = {r["wave"]: int(r["task_tokens"]) for r in sections if r["model"] == "sol"}
    check(len(sol) == 6 and sum(sol.values()) == 74668672, "repeat usage")
    print(f"Specification trials | {len(rejected)}/28 excluded, Sol {sum(sol.values()):,} tokens")
    exposed = Counter(x["group"] for x in rows("failure-evidence"))
    all_groups = {x["category"]: int(x["count"]) for x in rows("failure-groups")}
    check(sum(all_groups.values()) == 27 and sum(exposed.values()) == 25 and
          all(v <= all_groups[k] for k,v in exposed.items()), "failures")
    for m in ["astra", "sol"]:
        series = [x for x in rows("recovery") if x["model"] == m]
        u = next(x for x in rows("usage") if x["model"] == m and x["scope"] == "through_settlement")
        check(series[-1]["normal"] == "29" and series[-1]["recorded_tokens"] == u["tokens"], m)
        print(m, "recovery means", [r["score_if_incomplete_zero"] for r in series])
    print("29-task aggregates include four withheld tasks. They cannot be fully reconstructed here.")


def controls(entry):
    expected = {"R": 5, "B": 5, "G": 10}
    for rev, n in expected.items():
        tests = [r for r in rows("generator-tests") if r["revision"] == rev]
        check(len({x["case"] for x in tests}) == len(tests) == 14, "generator cases")
        hits = sum((x["generator"], x["replay"]) == (x["expected_generator"],
                   x["expected_replay"]) for x in tests)
        check(hits == n, rev)
        print(f"Generator and replay recognition | {rev} {hits}/14")
    if entry:
        import runpy
        path = entry / "brief.py"
        check(hashlib.sha256(path.read_bytes()).hexdigest() ==
              "b440ca1a92c24a729b4d0cca9584db7417303a29a7f62c5d26e376ef62c8564e",
              "unexpected brief.py revision")
        parse = runpy.run_path(str(path))["requirements"]
        for r in rows("generator-tests"):
            if r["revision"] == "G":
                got = parse(r["instruction"])
                check(all(str(bool(got[k])) == r[k] for k in ["generator", "replay"]), r["case"])
        print("G7 source replay | all 14 observed decisions reproduced")

    by_heading = {(v["revision"], v["heading"]): int(v["short"])
                  for v in rows("review-selection") if v["seconds"] == "1800"}
    for rev, counts in [("R", [0, 0, 0]), ("B", [0, 0, 0]), ("G", [1, 24, 56])]:
        check([by_heading[rev, h] for h in ("plain", "native", "explicit")] == counts, rev)
    variants = rows("revision-tests")
    check(len(variants) == 392 and len({r["id"] for r in variants}) == 56, "revision pool")
    for mode in ("current", "incomplete", "omitted", "bound", "source_missing", "legal", "fix"):
        bucket = [x for x in variants if x["mode"] == mode]
        check(len({x["id"] for x in bucket}) == 56, mode)
        for x in bucket:
            check(x["initial_pass"] == str(mode in {"incomplete", "omitted", "bound", "legal"}), mode)
            if mode in {"bound", "omitted"}:
                check(x["stale_flag"] == ("1" if mode == "bound" else "0"), mode)
            if mode == "fix":
                check(x["rerun_pass"] == "True", mode)
    print("Supplied checks | 392 cases, stale evidence flagged for 56 declared and 0 omitted dependencies")
    pairs = rows("low-overlap")
    keys = ["both_low", "astra_only_low", "sol_only_low", "neither_low"]
    counts = [sum(int(x[k]) for x in pairs) for k in keys]
    check(counts == [11, 2, 3, 13], "paired outcomes")
    for r in pairs:
        a, b, c, d = [int(r[k]) for k in keys]
        check(a + b + c + d == int(r["tasks"]), r["mode"])
        group = {"checks": "program", "checks-judge": "hybrid", "rubric": "rubric"}[r["mode"]]
        by_model = {v["model"]: int(v["below_040"]) for v in rows("scores") if v["group"] == group}
        check((a+b, a+c) == (by_model["astra"], by_model["sol"]), group)
    print("Paired low scores | both, Astra only, Sol only, neither", counts)


if __name__ == "__main__":
    for line in (ROOT / "data/SHA256SUMS").read_text().splitlines():
        digest, filename = line.split("  ", 1)
        check(hashlib.sha256((ROOT / "data" / filename).read_bytes()).hexdigest() == digest, filename)
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--entry", type=Path, help="Optional matching farrz-ple checkout")
    args = parser.parse_args()
    summarize()
    controls(args.entry)
    decisions()
