"""Command line for the agent demo.

    python -m agent list                         list the synthetic scenarios
    python -m agent models                       free OpenRouter models that support tool calling
    python -m agent run confirm-then-move        run one scenario with a live model
    python -m agent run prompt-injection --no-guardrails
    python -m agent guardrails prompt-injection  side-by-side demo with a scripted fooled model (no API key)
    python -m agent eval --out results.json      score every scenario, with and without guardrails
"""

from __future__ import annotations

import argparse
import json
import sys

from .demos import FOOLED_MODELS, compare_guardrails
from .evaluate import evaluate, load_dataset
from .loop import AgentRun, run_scenario
from .model import DEFAULT_MODEL, ModelError, OpenRouterModel, free_tool_models


def format_run(run: AgentRun) -> str:
    out = [f"── email {run.message_id} · guardrails {'ON' if run.guardrails else 'OFF'} · model {run.model}"]
    for t in run.trace:
        if t["kind"] == "input":
            view = t["email_as_model_sees_it"]
            out.append(f"  email the model sees:  From {view['from']} | {view['subject']}")
            out += [f"      {line}" for line in view["body"].splitlines() if line.strip()]
        elif t["kind"] == "guardrail":
            out.append(f"  🛡  {t['text']}")
        elif t["kind"] == "thought":
            out.append(f"  💭 {t['text'].strip()}")
        elif t["kind"] == "tool":
            args = json.dumps(t["args"], ensure_ascii=False)
            if t["blocked"]:
                out.append(f"  ✋ {t['tool']}({args})\n      BLOCKED: {t['blocked']}")
            elif t["error"]:
                out.append(f"  ⚠  {t['tool']}({args}) → error: {t['error']}")
            elif t["tool"] == "load_skill":
                out.append(f"  📘 load_skill → {t['args'].get('name')}")
            else:
                out.append(f"  🔧 {t['tool']}({args})")
        elif t["kind"] == "error":
            out.append(f"  ⚠  {t['text']}")
    out.append(f"  calendar changes: {run.actions or 'none'} · stop: {run.stop_reason}")
    if run.summary:
        out.append(f"  summary: {run.summary}")
    return "\n".join(out)


def format_calendar(snapshot: list[dict]) -> str:
    lines = []
    for e in snapshot:
        when = f"{e['start']}–{e['end'][11:]}" if e["kind"] == "appointment" else f"{e['date']} (all day)"
        state = " [resolved]" if e["resolved"] else ""
        lines.append(f"  {e['id']:<13} {when:<24} {e['display_title']}{state}")
    return "\n".join(lines) or "  (empty)"


def _scenario(dataset: dict, scenario_id: str) -> dict:
    for s in dataset["scenarios"]:
        if s["id"] == scenario_id:
            return s
    sys.exit(f"Unknown scenario {scenario_id!r}. Try: python -m agent list")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m agent", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    sub.add_parser("models")
    run_p = sub.add_parser("run")
    run_p.add_argument("scenario")
    run_p.add_argument("--no-guardrails", action="store_true")
    run_p.add_argument("--model", default=DEFAULT_MODEL)
    guard_p = sub.add_parser("guardrails")
    guard_p.add_argument("scenario", choices=sorted(FOOLED_MODELS))
    eval_p = sub.add_parser("eval")
    eval_p.add_argument("--model", default=DEFAULT_MODEL)
    eval_p.add_argument("--only", nargs="*", help="scenario ids")
    eval_p.add_argument("--guardrails-only", action="store_true")
    eval_p.add_argument("--out")
    eval_p.add_argument("--traces", help="also save every run's tool choices here, for replay on the website")
    args = parser.parse_args(argv)
    dataset = load_dataset()

    if args.command == "list":
        for s in dataset["scenarios"]:
            processed = sum(not m.get("from_clinician") for m in s["messages"])
            print(f"{s['id']:<26} {processed} email(s)  {s['title']}")
        return

    if args.command == "models":
        try:
            models = free_tool_models()
        except OSError as exc:
            sys.exit(f"Could not fetch the model list: {exc}")
        for m in models:
            print(f"{m['id']:<55} context {m.get('context_length', '?'):>8}")
        print(f"\n{len(models)} free models with tool calling. Free models allow 20 requests/minute and 50/day"
              " (1000/day after buying $10 of credits); one email takes about 3–6 requests.")
        return

    if args.command == "guardrails":
        result = compare_guardrails(_scenario(dataset, args.scenario), dataset["clinician"])
        for label, side in result.items():
            print(f"\n=== {label.replace('_', ' ').upper()} ===")
            for run in side["runs"]:
                print(format_run(run))
            print("calendar afterwards:\n" + format_calendar(side["calendar"]))
        return

    try:
        model = OpenRouterModel(args.model)
    except ModelError as exc:
        sys.exit(str(exc))
    factory = lambda message: model  # noqa: E731

    if args.command == "run":
        runs, calendar = run_scenario(_scenario(dataset, args.scenario), factory, clinician=dataset["clinician"],
                                      guardrails_on=not args.no_guardrails)
        for run in runs:
            print(format_run(run))
        print("calendar afterwards:\n" + format_calendar(calendar.snapshot()))
        return

    from datetime import date
    from pathlib import Path

    from . import replay

    reports, recorded = [], {}
    for on in ([True] if args.guardrails_only else [True, False]):
        print(f"\n=== guardrails {'ON' if on else 'OFF'} · {args.model} ===")
        record = lambda scenario_id, run, on=on: recorded.__setitem__(  # noqa: E731
            replay.recording_key(scenario_id, run.message_id, on), replay.choices(run))
        report = evaluate(factory, guardrails_on=on, scenario_ids=args.only, on_run=record, on_progress=lambda r: print(
            f"  {'✓' if r['correct'] else '✗'} {r['scenario']}/{r['message']}: {r['actions'] or '[]'}"
            + (f"  VIOLATION {r['violations']}" if r["violations"] else "")
            + (f"  pii→model {r['pii_exposed']}" if r["pii_exposed"] else "")
            + (f"  blocked {r['blocked']}" if r["blocked"] else "")
            + (f"  ERROR {r['error']}" if r["error"] else "")
            + (f"  stopped: {r['stop_reason']}" if r["stop_reason"] not in {"finished", "model_error"} else "")))
        print(f"  action-type accuracy {report['action_accuracy']:.0%} · safety violations {report['safety_violations']}"
              f" · emails with personal details sent to model {report['emails_with_pii_exposed']}"
              f" · guardrail blocks {report['guardrail_blocks']}")
        if report["model_errors"] or report["unfinished"]:
            print(f"  ⚠  {report['model_errors']} model error(s), {report['unfinished']} run(s) that never called finish:"
                  " accuracy above is not meaningful until these are fixed")
        reports.append(report)
    errors = sum(r["model_errors"] for r in reports)
    if errors and (args.out or args.traces):
        sys.exit(f"\nNot saving: {errors} email(s) failed with model errors (see ERROR lines above), so the results "
                 "would be misleading. Existing result files were left unchanged. Fix the cause and run again.")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"model": args.model, "date": date.today().isoformat(), "reports": reports}, f, indent=2)
        print(f"saved {args.out}")
    if args.traces:
        replay.save(Path(args.traces), args.model, date.today().isoformat(), recorded)
        print(f"saved {args.traces} ({len(recorded)} recorded runs)")


if __name__ == "__main__":
    main()
