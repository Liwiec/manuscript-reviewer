#!/usr/bin/env python3
"""Keep the record of one pre-submission review round: numbered manuscript text, the reviewer panel,
every reviewer's findings, and the checks that tie the editor's report back to those findings.

A finding is accepted only when its quote appears verbatim in the manuscript paragraphs it cites, so a
reviewer cannot attribute to the manuscript something it does not say.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SEATS = [
    ("fit", "期刊匹配与贡献", "claude"),
    ("methods", "方法学与统计", "codex"),
    ("domain", "领域与文献", "claude"),
    ("reporting", "报告规范与可重复性", "claude"),
    ("devil", "魔鬼代言人", "claude"),
]
ENGINES = {"claude", "codex"}
SEVERITIES = ("major", "minor", "query")
TYPES = {
    "reporting gap",
    "inconsistency",
    "method/statistics",
    "interpretation",
    "language/presentation",
    "ethics/editor-only",
}
NECESSITY = {"essential", "optional"}
RESOLUTIONS = {"resolved", "partially resolved", "unresolved"}
FINDING_TEXT = ("observation", "basis", "impact", "request")
FINDING_KEYS = {"severity", "type", "location", "quote", *FINDING_TEXT, "necessity", "follows_up", "resolution"}
MIN_QUOTE = 8
PARAGRAPH_ID = re.compile(r"^P\d{4,}$")

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
QUOTE_MAP = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})


class ReviewError(RuntimeError):
    """The review folder or an input file cannot be used as given."""


# ---------- manuscript text ----------


def read_paragraphs(path: Path) -> list[str]:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        paragraphs = docx_paragraphs(path)
    elif suffix in {".md", ".txt"}:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ReviewError(f"{path} is not UTF-8 text; convert it to UTF-8 first") from exc
        paragraphs = [block.strip() for block in re.split(r"\n\s*\n", text)]
    elif suffix == ".pdf":
        raise ReviewError("PDF is not read directly: extract the text to a UTF-8 .txt file with the pdf skill first")
    else:
        raise ReviewError(f"unsupported manuscript type {suffix!r}; use .docx, .md, .txt (or a .txt extracted from PDF)")
    paragraphs = [p for p in paragraphs if p.strip()]
    if not paragraphs:
        raise ReviewError(f"no text found in {path}")
    return paragraphs


def docx_paragraphs(path: Path) -> list[str]:
    try:
        with zipfile.ZipFile(path) as archive:
            root = ET.fromstring(archive.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ReviewError(f"{path} is not a readable .docx file") from exc
    body = root.find(f"{W}body")
    return list(block_texts(body)) if body is not None else []


def block_texts(container: ET.Element):
    """Body paragraphs in order; each table row becomes one paragraph with cells separated by ' | '."""
    for child in container:
        if child.tag == f"{W}p":
            yield run_text(child)
        elif child.tag == f"{W}tbl":
            for row in child.iter(f"{W}tr"):
                cells = [" ".join(t for t in block_texts(cell) if t.strip()) for cell in row.findall(f"{W}tc")]
                yield " | ".join(cells)
        elif child.tag == f"{W}sdt":
            content = child.find(f"{W}sdtContent")
            if content is not None:
                yield from block_texts(content)


def run_text(paragraph: ET.Element) -> str:
    parts = []
    for node in paragraph.iter():
        if node.tag == f"{W}t" and node.text:
            parts.append(node.text)
        elif node.tag in {f"{W}tab", f"{W}br", f"{W}cr"}:
            parts.append(" ")
    return "".join(parts).strip()


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).translate(QUOTE_MAP).split())


# ---------- review folder ----------


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ReviewError(f"{path} not found") from exc
    except json.JSONDecodeError as exc:
        raise ReviewError(f"{path} is not valid JSON: {exc}") from exc


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Review:
    def __init__(self, folder: Path):
        self.folder = folder
        self.panel = load_json(folder / "panel.json")
        self.paragraphs: dict[str, str] = load_json(folder / "manuscript.json")["paragraphs"]
        registry_path = folder / "findings.json"
        self.registry = load_json(registry_path) if registry_path.exists() else {"seats": {}}

    @property
    def round(self) -> int:
        return self.panel["round"]

    def seat(self, seat_id: str) -> dict:
        for seat in self.panel["seats"]:
            if seat["id"] == seat_id:
                return seat
        raise ReviewError(f"seat {seat_id!r} is not on this panel ({', '.join(self.seat_ids())})")

    def seat_ids(self) -> list[str]:
        return [seat["id"] for seat in self.panel["seats"]]

    def previous(self) -> Review | None:
        return Review(Path(self.panel["previous"])) if self.panel.get("previous") else None

    def findings(self):
        for seat_id in self.seat_ids():
            for finding in self.registry["seats"].get(seat_id, {}).get("findings", []):
                yield seat_id, finding


def prepare(manuscript: Path, out: Path, previous: Path | None) -> Review:
    if (out / "panel.json").exists():
        raise ReviewError(f"{out} already holds a review round; use a new folder for a new round")
    round_no = 1
    if previous is not None:
        prior = Review(previous.resolve())
        if not prior.registry["seats"]:
            raise ReviewError(f"{previous} has no registered findings to follow up")
        round_no = prior.round + 1
    paragraphs = read_paragraphs(manuscript)
    numbered = {f"P{i:04d}": text for i, text in enumerate(paragraphs, start=1)}

    (out / "seats").mkdir(parents=True, exist_ok=True)
    write_json(out / "manuscript.json", {"paragraphs": numbered})
    (out / "manuscript.txt").write_text(
        "\n\n".join(f"[{pid}] {text}" for pid, text in numbered.items()) + "\n", encoding="utf-8"
    )
    write_json(
        out / "panel.json",
        {
            "round": round_no,
            "previous": str(previous.resolve()) if previous else None,
            "manuscript": {
                "source": str(manuscript.resolve()),
                "sha256": hashlib.sha256(manuscript.read_bytes()).hexdigest(),
                "paragraphs": len(numbered),
                "prepared_at": now(),
            },
            "seats": [
                {"id": sid, "name": name, "engine": engine, "dispatch": None, "fallback": None}
                for sid, name, engine in SEATS
            ],
        },
    )
    return Review(out)


# ---------- registering findings ----------


def quote_errors(review: Review, where: str, item: dict) -> list[str]:
    location, quote = item.get("location"), item.get("quote")
    if not isinstance(location, list) or not location or not all(isinstance(p, str) for p in location):
        return [f"{where}: location must be a non-empty list of paragraph ids such as ['P0012']"]
    unknown = [p for p in location if p not in review.paragraphs]
    if unknown:
        return [f"{where}: paragraph(s) {', '.join(unknown)} do not exist (manuscript has P0001-P{len(review.paragraphs):04d})"]
    if not isinstance(quote, str) or len(normalize(quote)) < MIN_QUOTE:
        return [f"{where}: quote must copy at least {MIN_QUOTE} characters of the cited paragraphs verbatim"]
    cited = normalize(" ".join(review.paragraphs[p] for p in location))
    if normalize(quote) not in cited:
        return [f"{where}: quote is not found verbatim in {', '.join(location)}: {quote[:80]!r}"]
    return []


def finding_errors(review: Review, where: str, finding: Any, prior_ids: set[str]) -> list[str]:
    if not isinstance(finding, dict):
        return [f"{where}: must be an object"]
    errors = [f"{where}: unknown field {key!r}" for key in sorted(set(finding) - FINDING_KEYS)]
    if finding.get("severity") not in SEVERITIES:
        errors.append(f"{where}: severity must be one of {', '.join(SEVERITIES)}")
    if finding.get("type") not in TYPES:
        errors.append(f"{where}: type must be one of {', '.join(sorted(TYPES))}")
    for key in FINDING_TEXT:
        if not isinstance(finding.get(key), str) or not finding[key].strip():
            errors.append(f"{where}: {key} is required")
    if "necessity" in finding and finding["necessity"] not in NECESSITY:
        errors.append(f"{where}: necessity must be essential or optional")
    errors += quote_errors(review, where, finding)

    follows, resolution = finding.get("follows_up"), finding.get("resolution")
    if follows is not None:
        if not prior_ids:
            errors.append(f"{where}: follows_up is only allowed in a re-review round")
        elif follows not in prior_ids:
            errors.append(f"{where}: follows_up {follows!r} is not a finding of the previous round")
        if resolution not in RESOLUTIONS:
            errors.append(f"{where}: resolution must be one of {', '.join(sorted(RESOLUTIONS))} when follows_up is set")
    elif resolution is not None:
        errors.append(f"{where}: resolution needs follows_up")
    return errors


def add(review: Review, seat_file: Path) -> list[dict]:
    data = load_json(seat_file)
    if not isinstance(data, dict):
        raise ReviewError(f"{seat_file} must hold a JSON object")
    seat = review.seat(data.get("seat", ""))
    errors = []
    if data.get("engine") != seat["engine"]:
        errors.append(f"engine {data.get('engine')!r} does not match panel.json ({seat['engine']!r}) for seat {seat['id']}")
    if not isinstance(data.get("summary"), str) or not data["summary"].strip():
        errors.append("summary is required")
    strengths, findings = data.get("strengths", []), data.get("findings")
    if not isinstance(strengths, list):
        errors.append("strengths must be a list")
        strengths = []
    if not isinstance(findings, list):
        errors.append("findings must be a list")
        findings = []
    for i, strength in enumerate(strengths, start=1):
        if not isinstance(strength, dict) or not str(strength.get("note", "")).strip():
            errors.append(f"strength {i}: needs location, quote and note")
            continue
        errors += quote_errors(review, f"strength {i}", strength)

    prior = review.previous()
    prior_ids = {f["id"] for _, f in prior.findings()} if prior else set()
    for i, finding in enumerate(findings, start=1):
        errors += finding_errors(review, f"finding {i}", finding, prior_ids)
    if errors:
        raise ReviewError(f"{seat_file} was not registered:\n- " + "\n- ".join(errors))

    numbered = [{"id": f"R{review.round}-{seat['id']}-{i}", **f} for i, f in enumerate(findings, start=1)]
    review.registry["seats"][seat["id"]] = {
        "engine": data["engine"],
        "summary": data["summary"],
        "strengths": strengths,
        "findings": numbered,
        "source": str(seat_file.resolve()),
        "source_sha256": hashlib.sha256(seat_file.read_bytes()).hexdigest(),
        "registered_at": now(),
    }
    write_json(review.folder / "findings.json", review.registry)
    return numbered


# ---------- status, rendering and report checks ----------


def status_lines(review: Review) -> list[str]:
    lines = [f"Round {review.round}: {review.panel['manuscript']['source']}"]
    for seat in review.panel["seats"]:
        entry = review.registry["seats"].get(seat["id"])
        state = "not registered"
        if entry:
            counts = {s: sum(f["severity"] == s for f in entry["findings"]) for s in SEVERITIES}
            state = "registered: " + ", ".join(f"{n} {s}" for s, n in counts.items())
        extra = "".join(
            f"; {key} {seat[key]}" for key in ("dispatch", "fallback") if seat.get(key)
        )
        lines.append(f"- {seat['id']} ({seat['name']}, {seat['engine']}{extra}): {state}")
    missing = [sid for sid in review.seat_ids() if sid not in review.registry["seats"]]
    lines.append("All seats registered." if not missing else f"Missing: {', '.join(missing)}")
    return lines


def render(review: Review) -> str:
    out = [f"# 第 {review.round} 轮审稿意见汇总", ""]
    for seat in review.panel["seats"]:
        entry = review.registry["seats"].get(seat["id"])
        out.append(f"## {seat['name']}（{seat['id']}，{seat['engine']}）")
        out.append("")
        if not entry:
            out += ["尚未登记。", ""]
            continue
        out += [f"总体评价：{entry['summary']}", ""]
        for strength in entry["strengths"]:
            out.append(f"- 优点（{', '.join(strength['location'])}）：{strength['note']}")
        if entry["strengths"]:
            out.append("")
        for f in entry["findings"]:
            tags = [f["severity"], f["type"], *([f["necessity"]] if f.get("necessity") else [])]
            if f.get("follows_up"):
                tags.append(f"回应 {f['follows_up']}：{f['resolution']}")
            out += [
                f"### {f['id']}（{'；'.join(tags)}）",
                "",
                f"- 位置：{', '.join(f['location'])}",
                f"- 原文：“{f['quote']}”",
                f"- 观察：{f['observation']}",
                f"- 依据：{f['basis']}",
                f"- 影响：{f['impact']}",
                f"- 要求：{f['request']}",
                "",
            ]
    return "\n".join(out)


def check_report(review: Review, report: Path) -> tuple[list[str], list[str]]:
    text = report.read_text(encoding="utf-8")
    seats = "|".join(re.escape(s) for s in review.seat_ids())
    cited = set(re.findall(rf"\bR\d+-(?:{seats})-\d+\b", text))
    errors, notes = [], []

    missing = [sid for sid in review.seat_ids() if sid not in review.registry["seats"]]
    if missing:
        errors.append(f"seats without registered findings: {', '.join(missing)}")

    current = {f["id"]: f for _, f in review.findings()}
    prior = review.previous()
    prior_findings = {f["id"]: f for _, f in prior.findings()} if prior else {}
    unknown = sorted(cited - set(current) - set(prior_findings))
    if unknown:
        errors.append(f"report cites findings that were never registered: {', '.join(unknown)}")

    for fid, f in current.items():
        if f["severity"] == "major" and fid not in cited:
            errors.append(f"major finding {fid} is not addressed in the report")
    for fid, f in prior_findings.items():
        if f["severity"] == "major" and fid not in cited:
            errors.append(f"previous-round major finding {fid} has no conclusion in this re-review")

    uncited = sorted(fid for fid, f in current.items() if f["severity"] != "major" and fid not in cited)
    if uncited:
        notes.append(f"minor/query findings not cited (fine if merged or dropped on purpose): {', '.join(uncited)}")
    return errors, notes


# ---------- command line ----------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("prepare", help="number the manuscript paragraphs and create a review round folder")
    p.add_argument("manuscript", type=Path, help=".docx, .md or .txt (extract PDFs to .txt first)")
    p.add_argument("--out", type=Path, required=True, help="new round folder, e.g. reports/<ms>/<date>-r1")
    p.add_argument("--previous", type=Path, help="previous round folder, for a re-review")

    p = sub.add_parser("add", help="validate one reviewer's JSON and register its findings")
    p.add_argument("folder", type=Path)
    p.add_argument("seat_file", type=Path)

    p = sub.add_parser("status", help="show which reviewers have registered findings")
    p.add_argument("folder", type=Path)

    p = sub.add_parser("render", help="write findings.md, all registered findings grouped by reviewer")
    p.add_argument("folder", type=Path)

    p = sub.add_parser("check-report", help="check that the editor's report cites registered findings only and handles every major one")
    p.add_argument("folder", type=Path)
    p.add_argument("report", type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            review = prepare(args.manuscript, args.out, args.previous)
            print(f"Round {review.round}: {len(review.paragraphs)} paragraphs written to {args.out / 'manuscript.txt'}")
            return 0
        review = Review(args.folder)
        if args.command == "add":
            numbered = add(review, args.seat_file)
            print(f"Registered {len(numbered)} finding(s): {', '.join(f['id'] for f in numbered) or 'none'}")
        elif args.command == "status":
            print("\n".join(status_lines(review)))
        elif args.command == "render":
            target = args.folder / "findings.md"
            target.write_text(render(review), encoding="utf-8")
            print(f"Wrote {target}")
        else:
            errors, notes = check_report(review, args.report)
            for line in errors:
                print(f"ERROR {line}")
            for line in notes:
                print(f"INFO {line}")
            if errors:
                return 1
            print("Report check passed.")
    except ReviewError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
