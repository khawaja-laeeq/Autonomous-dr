"""Static vs rolling retraining, side by side -- `docs/notes/rolling-retrain-design.md`.

Runs every detector twice on the same dataset and split (fit-once, then
`--retrain rolling`), writes one markdown table plus the raw `EvalResult`s as
JSON, and applies the design note's pre-registered success rule mechanically,
so the verdict is not a judgement call made after seeing the numbers.

    python -m ml.harness.compare_retrain --dataset-version nab-aws --split-mode nab
    python -m ml.harness.compare_retrain --dataset-version v6
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ml.harness.evaluate import DEFAULT_DATASET_ROOT, EvalResult, evaluate, load_manifest

DEFAULT_DETECTORS = ("threshold", "iforest", "lstm", "lstm_v2", "pyod_ecod")
#: Result rows that can satisfy the rolling-retraining success rule
#: (`docs/notes/rolling-retrain-design.md`). Other notes name their own rows
#: via `--candidates` (e.g. `ensemble+rolling`, `docs/notes/ensemble-design.md`).
SUCCESS_CANDIDATES = ("iforest+rolling", "lstm_v2+rolling", "pyod_ecod+rolling")
#: Baseline the success rule compares against: static threshold.
BASELINE = "threshold"


def step_seconds(manifest: dict[str, Any]) -> int:
    """Spacing between consecutive windows of one resource."""
    if "step_seconds" in manifest:
        return int(manifest["step_seconds"])
    if "virtual_clock" in manifest:
        return int(manifest["virtual_clock"]["step_seconds"])
    steps = {int(f["step_seconds"]) for f in manifest["files_included"].values()}
    if len(steps) != 1:
        raise ValueError(f"mixed window steps {sorted(steps)}; false alarms/day is ambiguous")
    return steps.pop()


def false_alarms_per_day(result: EvalResult, step_s: int) -> float:
    days = result.extra["test_windows"] * step_s / 86_400
    return result.extra["false_positives"] / days if days else float("nan")


def false_alarm_events_per_day(result: EvalResult, step_s: int) -> float:
    """Separate false alarms (runs of consecutive false-positive windows) per
    resource-day -- what an operator actually experiences. `nan` for results
    produced before the harness counted events."""
    events = result.extra.get("false_alarm_events")
    days = result.extra["test_windows"] * step_s / 86_400
    return events / days if events is not None and days else float("nan")


def verdict(
    results: list[EvalResult], step_s: int, candidates: tuple[str, ...] = SUCCESS_CANDIDATES
) -> tuple[bool, list[str]]:
    """Some candidate row beats static `threshold` on both F1 and false alarms
    per day -- the rule every design note here pre-registers."""
    by_name = {r.detector: r for r in results}
    if BASELINE not in by_name:
        return False, [f"- static `{BASELINE}` was not part of this run; no verdict"]
    base = by_name[BASELINE]
    base_fa = false_alarms_per_day(base, step_s)
    passed = False
    lines = []
    for name in candidates:
        row = by_name.get(name)
        if row is None:
            lines.append(f"- `{name}`: not run")
            continue
        fa = false_alarms_per_day(row, step_s)
        f1_ok, fa_ok = row.f1 > base.f1, fa < base_fa
        passed |= f1_ok and fa_ok
        lines.append(
            f"- `{name}`: F1 {row.f1:.3f} vs {base.f1:.3f} "
            f"({'better' if f1_ok else 'not better'}), false alarms/day {fa:.1f} vs "
            f"{base_fa:.1f} ({'better' if fa_ok else 'not better'})"
        )
    return passed, lines


def _f(value: float, digits: int = 3) -> str:
    return "n/a" if math.isnan(value) else f"{value:.{digits}f}"


def render(
    results: list[EvalResult],
    manifest: dict[str, Any],
    primary: bool,
    candidates: tuple[str, ...] = SUCCESS_CANDIDATES,
) -> str:
    step_s = step_seconds(manifest)
    version = manifest["version"]
    lines = [
        f"# Rolling retraining vs fit-once -- `{version}`",
        "",
        "> Design and success rule pre-registered in "
        "`docs/notes/rolling-retrain-design.md` before this ran.",
        "",
        "| Detector | Caught / total | False alarms / day | Separate false alarms "
        "/ resource-day | Precision | Recall | F1 | Delay p50 "
        "| Refits (nightly / new level / deferred [/ escalated]) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        refits = (
            f"{int(r.extra['refits_nightly'])} / {int(r.extra['refits_new_level'])} / "
            f"{int(r.extra['refits_deferred'])}"
            + (f" / {int(r.extra['escalations'])}" if "escalations" in r.extra else "")
            if "refits_nightly" in r.extra
            else "-"
        )
        lines.append(
            f"| `{r.detector}` | {int(r.extra['episodes_detected'])} / {r.n_episodes} "
            f"| {_f(false_alarms_per_day(r, step_s), 1)} "
            f"| {_f(false_alarm_events_per_day(r, step_s), 2)} | {_f(r.precision)} "
            f"| {_f(r.recall)} | {_f(r.f1)} | {_f(r.detection_delay_p50_s, 0)}s | {refits} |"
        )
    passed, checks = verdict(results, step_s, candidates)
    lines += ["", "## Pre-registered success rule", "", *checks, ""]
    if primary:
        lines.append(
            f"**Result: {'PASS' if passed else 'FAIL'}.** At least one of the rows "
            "above had to beat static `threshold` on both F1 and false alarms per day."
        )
    else:
        lines.append(
            "**Not decisive on this dataset.** The design note stated an expected "
            "null here in advance; only `nab-aws` decides the rule."
        )
    lines += [
        "",
        "## Notes",
        "",
        f"- False alarms per day = false-positive windows / (test windows x {step_s}s), "
        "pooled: one alarm lasting an hour counts once per window in it.",
        "- Separate false alarms / resource-day = runs of consecutive false-positive "
        "windows over the same pooled time: one stuck alarm counts once.",
        "- Refit data never reads labels. The one label touchpoint is the harness's "
        "existing per-episode hysteresis `reset()`, inherited unchanged from the "
        "fit-once path so both rows stay comparable.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dataset-version", required=True)
    parser.add_argument("--dataset-root", type=Path, default=DEFAULT_DATASET_ROOT)
    parser.add_argument("--split-mode", choices=("time_based", "nab", "smd"), default="time_based")
    parser.add_argument("--detectors", nargs="+", default=list(DEFAULT_DETECTORS))
    parser.add_argument(
        "--static-only",
        nargs="*",
        default=[],
        help="detectors run fit-once only, no +rolling row (a compute-budget "
        "exclusion that must be pre-registered in the dataset's design note)",
    )
    parser.add_argument(
        "--candidates",
        nargs="+",
        default=list(SUCCESS_CANDIDATES),
        help="result rows the success rule checks, as named in the design note "
        "being tested (default: the rolling-retraining note's rows)",
    )
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--render-from", type=Path, default=None)
    parser.add_argument(
        "--detector-kwargs",
        type=json.loads,
        default={},
        help='JSON settings passed to every detector, e.g. {"consecutive_breaches_required": 5}',
    )
    parser.add_argument(
        "--label-suffix",
        default="",
        help="appended to each row's detector name (e.g. @c5), so variants stay apart",
    )
    parser.add_argument(
        "--modes",
        nargs="+",
        default=["none", "rolling"],
        help="retrain policies to run per detector (keys of RETRAIN_POLICIES)",
    )
    parser.add_argument(
        "--save-predictions",
        action="store_true",
        help="also write predictions-<row>.jsonl per result row (diagnosis only)",
    )
    args = parser.parse_args(argv)
    stem = f"docs/results/results-{args.dataset_version}-rolling"
    out = args.out or Path(f"{stem}.md")
    json_out = args.json_out or Path(f"{stem}.json")

    manifest = load_manifest(args.dataset_version, args.dataset_root)
    if args.render_from:
        results = [EvalResult(**row) for row in json.loads(args.render_from.read_text())]
    else:
        # Each finished row is checkpointed to `<json-out>.partial.jsonl` at
        # once, and a rerun with the same arguments skips rows already there,
        # so an interrupted multi-hour run loses only the row in progress.
        partial = json_out.with_name(json_out.name + ".partial.jsonl")
        done: dict[str, EvalResult] = {}
        if partial.exists():
            for line in partial.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = EvalResult(**json.loads(line))
                    done[row.detector] = row
            print(f"resuming: {len(done)} row(s) already in {partial}", flush=True)
        json_out.parent.mkdir(parents=True, exist_ok=True)
        results = []
        for name in args.detectors:
            modes = ("none",) if name in args.static_only else tuple(args.modes)
            for mode in modes:
                base = f"{name}{args.label_suffix}"
                row_name = base if mode == "none" else f"{base}+{mode}"
                if row_name in done:
                    print(f"skipping {row_name} (already scored)", flush=True)
                    results.append(done[row_name])
                    continue
                print(f"scoring {name} ({mode}) on {args.dataset_version} ...", flush=True)
                result = evaluate(
                    name,
                    args.dataset_version,
                    args.dataset_root,
                    split_mode=args.split_mode,
                    retrain=mode,
                    save_predictions=args.save_predictions,
                    label=f"{name}{args.label_suffix}" if args.label_suffix else None,
                    **args.detector_kwargs,
                )
                results.append(result)
                with partial.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(json.dumps(asdict(result)) + "\n")
                print(f"  f1={result.f1:.3f} fp={int(result.extra['false_positives'])}", flush=True)
        json_out.write_text(
            json.dumps([asdict(r) for r in results], indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        partial.unlink(missing_ok=True)
        print(f"wrote {json_out}")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        # Real, independently labelled datasets decide the rule; the simulator
        # (time_based, v6) was pre-registered as an expected null.
        render(
            results,
            manifest,
            primary=args.split_mode in ("nab", "smd"),
            candidates=tuple(args.candidates),
        ),
        encoding="utf-8",
        newline="\n",
    )
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
