#!/usr/bin/env python3
"""Keep the revision log of one review round: for each finding, the owner's decision, the proposed
before/after text and the draft reply, then render a before/after revision plan and a point-by-point
response letter.

The manuscript is never edited here. A proposed change is accepted only when its "before" text appears
verbatim in the cited paragraphs, and placeholders for results that still have to be produced are written
as [[待补：...]] so they cannot be mistaken for real numbers.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "panel-review" / "scripts"))
from panel import MIN_QUOTE, Review, ReviewError, load_json, normalize, now, write_json  # noqa: E402

DECISIONS = {"revise", "partial", "decline"}
ENTRY_KEYS = {"finding", "decision", "reason", "changes", "analysis_needed", "response"}
PLACEHOLDER = re.compile(r"\[\[待补[:：][^\]]+\]\]")
DECISION_LABEL = {"revise": "修改", "partial": "部分修改", "decline": "不修改"}


def log_path(review: Review) -> Path:
    return review.folder / "revision" / "revision-log.json"


def load_log(review: Review) -> dict:
    path = log_path(review)
    return load_json(path) if path.exists() else {"entries": {}}


def finding_index(review: Review) -> dict[str, tuple[str, dict]]:
    return {f["id"]: (seat, f) for seat, f in review.findings()}


def change_errors(review: Review, where: str, change) -> list[str]:
    if not isinstance(change, dict) or set(change) - {"location", "before", "after"}:
        return [f"{where}: needs exactly location, before and after"]
    location, before, after = change.get("location"), change.get("before"), change.get("after")
    if not isinstance(location, list) or not location or any(p not in review.paragraphs for p in location):
        return [f"{where}: location must list existing paragraph ids such as ['P0031']"]
    if not isinstance(before, str) or len(normalize(before)) < MIN_QUOTE:
        return [f"{where}: before must copy at least {MIN_QUOTE} characters of the cited paragraphs verbatim"]
    if normalize(before) not in normalize(" ".join(review.paragraphs[p] for p in location)):
        return [f"{where}: before is not found verbatim in {', '.join(location)}: {before[:80]!r}"]
    if not isinstance(after, str) or not after.strip() or normalize(after) == normalize(before):
        return [f"{where}: after must be the proposed new text and differ from before"]
    return []


def record(review: Review, entry_file: Path) -> dict:
    entry = load_json(entry_file)
    if not isinstance(entry, dict):
        raise ReviewError(f"{entry_file} must hold a JSON object")
    index = finding_index(review)
    errors = [f"unknown field {k!r}" for k in sorted(set(entry) - ENTRY_KEYS)]
    if entry.get("finding") not in index:
        errors.append(f"finding {entry.get('finding')!r} is not registered in this round")
    decision = entry.get("decision")
    if decision not in DECISIONS:
        errors.append(f"decision must be one of {', '.join(sorted(DECISIONS))}")
    if decision in {"partial", "decline"} and not str(entry.get("reason") or "").strip():
        errors.append("reason is required when the decision is partial or decline")
    if not str(entry.get("response") or "").strip():
        errors.append("response (the draft reply to this comment) is required")
    changes = entry.get("changes") or []
    if not isinstance(changes, list):
        errors.append("changes must be a list")
        changes = []
    if decision in {"revise", "partial"} and not changes and not str(entry.get("analysis_needed") or "").strip():
        errors.append("a revise or partial decision needs at least one change, or analysis_needed")
    for i, change in enumerate(changes, start=1):
        errors += change_errors(review, f"change {i}", change)
    if errors:
        raise ReviewError(f"{entry_file} was not recorded:\n- " + "\n- ".join(errors))

    log = load_log(review)
    log["entries"][entry["finding"]] = {**entry, "changes": changes, "recorded_at": now()}
    log_path(review).parent.mkdir(exist_ok=True)
    write_json(log_path(review), log)
    return log["entries"][entry["finding"]]


def placeholders(entry: dict) -> list[str]:
    texts = [entry.get("response") or ""] + [c["after"] for c in entry.get("changes", [])]
    return [m for t in texts for m in PLACEHOLDER.findall(t)]


def check(review: Review) -> tuple[list[str], list[str]]:
    log, index = load_log(review), finding_index(review)
    errors, notes = [], []
    undecided_major = [fid for fid, (_, f) in index.items() if f["severity"] == "major" and fid not in log["entries"]]
    if undecided_major:
        errors.append(f"major findings without a decision: {', '.join(undecided_major)}")
    stale = sorted(set(log["entries"]) - set(index))
    if stale:
        errors.append(f"log entries for findings no longer registered: {', '.join(stale)}")
    undecided = [fid for fid, (_, f) in index.items() if f["severity"] != "major" and fid not in log["entries"]]
    if undecided:
        notes.append(f"minor/query findings without a decision: {', '.join(undecided)}")
    pending = {fid: placeholders(e) for fid, e in log["entries"].items() if placeholders(e)}
    for fid, marks in pending.items():
        notes.append(f"{fid} still has placeholders: {'; '.join(marks)}")
    analyses = [fid for fid, e in log["entries"].items() if str(e.get("analysis_needed") or "").strip()]
    if analyses:
        notes.append(f"analyses to run in the owner's project before the reply is final: {', '.join(analyses)}")
    return errors, notes


def render(review: Review) -> tuple[str, str]:
    log, index = load_log(review), finding_index(review)
    names = {s["id"]: s["name"] for s in review.panel["seats"]}
    title = f"第 {review.round} 轮返修" if review.origin == "journal" else f"第 {review.round} 轮预审"
    plan = [f"# {title}修改方案（修改前后对照）", "",
            "本文件只提出修改建议；稿件由负责人自行修改。[[待补：…]] 处需在项目中实际运行分析后填入。", ""]
    letter = ["# Response to reviewers (draft)", ""]
    for seat_id in review.seat_ids():
        ids = [fid for fid, (sid, _) in index.items() if sid == seat_id]
        if not ids:
            continue
        plan += [f"## {names[seat_id]}（{seat_id}）", ""]
        letter += [f"## {names[seat_id]}", ""]
        for fid in ids:
            finding, entry = index[fid][1], log["entries"].get(fid)
            plan += [f"### {fid}（{finding['severity']}）", "", f"- 意见要求：{finding['request']}"]
            original = finding.get("comment") or f"{finding['observation']} {finding['request']}"
            letter += [f"**Comment {fid}.** {original}", ""]
            if entry is None:
                plan += ["- 处理决定：尚未决定", ""]
                letter += ["**Response.** [[待补：尚未决定]]", ""]
                continue
            plan.append(f"- 处理决定：{DECISION_LABEL[entry['decision']]}" + (f"；理由：{entry['reason']}" if entry.get("reason") else ""))
            if entry.get("analysis_needed"):
                plan.append(f"- 需在项目中运行的分析：{entry['analysis_needed']}")
            plan.append("")
            for i, change in enumerate(entry["changes"], start=1):
                plan += [f"修改 {i}（{', '.join(change['location'])}）", "", f"> 修改前：{change['before']}", ">",
                         f"> 修改后：{change['after']}", ""]
            where = ", ".join(p for c in entry["changes"] for p in c["location"])
            letter += [f"**Response.** {entry['response']}" + (f" (Revised text: {where}.)" if where else ""), ""]
    return "\n".join(plan), "\n".join(letter)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("record", help="validate one decision/change JSON and store it in the revision log")
    p.add_argument("folder", type=Path)
    p.add_argument("entry_file", type=Path)
    for name, text in (("check", "list undecided findings, placeholders and pending analyses"),
                       ("render", "write revision/revision-plan.md and revision/response-letter.md")):
        p = sub.add_parser(name, help=text)
        p.add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    try:
        review = Review(args.folder)
        if args.command == "record":
            entry = record(review, args.entry_file)
            print(f"Recorded {entry['finding']}: {entry['decision']}, {len(entry['changes'])} change(s)")
        elif args.command == "render":
            plan, letter = render(review)
            folder = args.folder / "revision"
            folder.mkdir(exist_ok=True)
            (folder / "revision-plan.md").write_text(plan, encoding="utf-8")
            (folder / "response-letter.md").write_text(letter, encoding="utf-8")
            print(f"Wrote {folder / 'revision-plan.md'} and {folder / 'response-letter.md'}")
        else:
            errors, notes = check(review)
            for line in errors:
                print(f"ERROR {line}")
            for line in notes:
                print(f"INFO {line}")
            if errors:
                return 1
            print("Revision log check passed.")
    except ReviewError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
