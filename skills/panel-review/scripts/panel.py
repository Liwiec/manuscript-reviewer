#!/usr/bin/env python3
"""Keep the record of one pre-submission review round: numbered manuscript text, the submission package,
saved journal requirement texts, the three screening stages (technical check, assistant editor, desk editor),
the reviewer panel, every finding, and the checks that tie the editor's report back to those findings.

A finding is accepted only when its quote appears verbatim in the manuscript paragraphs it cites, and a
journal-policy finding only when its clause also appears verbatim in a saved journal text, so nothing can be
attributed to the manuscript or the journal that they do not say.

A round can also hold a real journal decision letter (prepare --origin journal, then add-comments): each
editor's or reviewer's comment is registered only when it appears verbatim in the saved letter, so the
revision assistant works from what the journal actually wrote.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

SCREENING = [
    ("tech", "技术审查", "claude"),
    ("ae", "助理编辑审核", "claude"),
    ("desk", "编辑初审", "claude"),
]
REVIEWERS = [
    ("fit", "贡献与创新性", "claude"),
    ("methods", "方法学与统计", "codex"),
    ("domain", "领域与文献", "claude"),
    ("reporting", "报告规范与可重复性", "claude"),
    ("devil", "魔鬼代言人", "claude"),
]
OUTCOMES = {"tech": {"pass", "return"}, "ae": {"pass", "flag", "return"}, "desk": {"send", "reject"}}
BLOCKING = {"return", "reject"}
ENGINES = {"claude", "codex"}
SCOPES = {"full", "screening"}
ORIGINS = {"panel", "journal"}
SEAT_ID = re.compile(r"^[a-z][a-z0-9]{0,23}$")
SEVERITIES = ("major", "minor", "query")
TYPES = {
    "reporting gap",
    "inconsistency",
    "method/statistics",
    "interpretation",
    "language/presentation",
    "ethics/editor-only",
    "technical",
    "policy",
    "scope",
}
NECESSITY = {"essential", "optional"}
RESOLUTIONS = {"resolved", "partially resolved", "unresolved"}
FILE_ROLES = {"manuscript", "title-page", "cover-letter", "figure", "table", "supplement", "checklist", "other"}
FINDING_TEXT = ("observation", "basis", "impact", "request")
FINDING_KEYS = {
    "severity", "type", "location", "quote", *FINDING_TEXT,
    "necessity", "follows_up", "resolution", "source", "source_quote",
}
COMMENT_KEYS = {"severity", "type", "comment", "request", "location", "quote"}
MIN_QUOTE = 8
SOURCE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
USER_AGENT = "orca-manuscript-reviewer/1.1"

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
QUOTE_MAP = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})

Fetch = Callable[[str], tuple[bytes, str]]


class ReviewError(RuntimeError):
    """The review folder or an input file cannot be used as given."""


# ---------- text extraction ----------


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
        raise ReviewError(f"unsupported file type {suffix!r}; use .docx, .md, .txt (or a .txt extracted from PDF)")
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


class _TextOfHtml(HTMLParser):
    BLOCKS = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "br", "dt", "dd", "table"}
    SKIP = {"script", "style", "noscript", "svg", "head"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skipping += 1
        elif tag in self.BLOCKS:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skipping:
            self.skipping -= 1
        elif tag in self.BLOCKS:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self.skipping:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextOfHtml()
    parser.feed(html)
    blocks = (" ".join(block.split()) for block in re.split(r"\n\s*\n", "".join(parser.parts)))
    return "\n\n".join(b for b in blocks if b)


def http_fetch(url: str) -> tuple[bytes, str]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read(), response.headers.get_content_charset() or "utf-8"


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


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def seat_entry(sid: str, name: str, engine: str, kind: str) -> dict:
    return {"id": sid, "name": name, "kind": kind, "engine": engine, "dispatch": None, "fallback": None}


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

    @property
    def scope(self) -> str:
        return self.panel.get("scope", "full")

    @property
    def origin(self) -> str:
        """"panel" for a pre-submission review, "journal" for a real decision letter imported for revision."""
        return self.panel.get("origin", "panel")

    @property
    def id_prefix(self) -> str:
        return "J" if self.origin == "journal" else "R"

    def save_panel(self) -> None:
        write_json(self.folder / "panel.json", self.panel)

    def seat(self, seat_id: str) -> dict:
        for seat in self.panel["seats"]:
            if seat["id"] == seat_id:
                return seat
        raise ReviewError(f"{seat_id!r} is not a stage or reviewer of this round ({', '.join(self.seat_ids())})")

    def seat_ids(self, kind: str | None = None) -> list[str]:
        return [s["id"] for s in self.panel["seats"] if kind is None or s.get("kind", "reviewer") == kind]

    def required_ids(self) -> list[str]:
        if self.origin == "journal":
            return self.seat_ids("journal")
        screening = self.seat_ids("screening")
        return screening if self.scope == "screening" else screening + self.seat_ids("reviewer")

    def previous(self) -> Review | None:
        return Review(Path(self.panel["previous"])) if self.panel.get("previous") else None

    def findings(self):
        for seat_id in self.seat_ids():
            for finding in self.registry["seats"].get(seat_id, {}).get("findings", []):
                yield seat_id, finding

    def blocking_stages(self) -> list[tuple[str, str]]:
        return [
            (sid, entry["outcome"])
            for sid in self.seat_ids("screening")
            if (entry := self.registry["seats"].get(sid)) and entry.get("outcome") in BLOCKING
        ]

    def source_text(self, name: str) -> str:
        if name not in self.panel.get("sources", {}):
            raise ReviewError(f"journal source {name!r} has not been saved with add-source")
        return (self.folder / "journal" / f"{name}.txt").read_text(encoding="utf-8")


def prepare(
    manuscript: Path,
    out: Path,
    previous: Path | None,
    journal: str | None = None,
    scope: str = "full",
    origin: str = "panel",
    round_no: int | None = None,
) -> Review:
    if (out / "panel.json").exists():
        raise ReviewError(f"{out} already holds a review round; use a new folder for a new round")
    if scope not in SCOPES:
        raise ReviewError(f"scope must be one of {', '.join(sorted(SCOPES))}")
    if origin not in ORIGINS:
        raise ReviewError(f"origin must be one of {', '.join(sorted(ORIGINS))}")
    seats = None
    if origin == "journal":
        # Seats of a decision letter (editor, reviewer 1, ...) are added one by one with add-comments.
        if previous is not None:
            raise ReviewError("a journal round starts from the submitted manuscript; do not pass --previous")
        round_no, seats = round_no or 1, []
    elif round_no is not None:
        raise ReviewError("--round is only set for journal rounds; panel rounds are numbered from --previous")
    else:
        round_no = 1
    if previous is not None:
        prior = Review(previous.resolve())
        if not prior.registry["seats"]:
            raise ReviewError(f"{previous} has no registered findings to follow up")
        round_no = prior.round + 1
        journal = journal or prior.panel.get("journal")
        # Re-reviews keep the earlier reviewers (yardstick continuity); rounds made before the screening stages get
        # them added. After a real decision letter the panel's own seats judge whether the journal comments were met.
        if prior.origin == "journal":
            kept = [seat_entry(sid, name, eng, "reviewer") for sid, name, eng in REVIEWERS]
        else:
            kept = [
                seat_entry(s["id"], s["name"], s["engine"], s.get("kind", "reviewer"))
                for s in prior.panel["seats"]
            ]
        known = {s["id"] for s in kept}
        seats = [seat_entry(sid, name, eng, "screening") for sid, name, eng in SCREENING if sid not in known] + kept
    if seats is None:
        seats = [seat_entry(sid, name, eng, "screening") for sid, name, eng in SCREENING]
        seats += [seat_entry(sid, name, eng, "reviewer") for sid, name, eng in REVIEWERS]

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
            "origin": origin,
            "previous": str(previous.resolve()) if previous else None,
            "journal": journal,
            "scope": scope,
            "gate_override": None,
            "manuscript": {
                "source": str(manuscript.resolve()),
                "sha256": sha256(manuscript.read_bytes()),
                "paragraphs": len(numbered),
                "prepared_at": now(),
            },
            "package": [],
            "sources": {},
            "seats": seats,
        },
    )
    return Review(out)


# ---------- submission package and journal sources ----------


def add_file(review: Review, path: Path, role: str) -> dict:
    if role not in FILE_ROLES:
        raise ReviewError(f"role must be one of {', '.join(sorted(FILE_ROLES))}")
    if not path.is_file():
        raise ReviewError(f"{path} not found")
    data = path.read_bytes()
    entry = {"path": str(path.resolve()), "role": role, "bytes": len(data), "sha256": sha256(data), "text": None}
    if path.suffix.lower() in {".docx", ".md", ".txt"}:
        target = review.folder / "package" / f"{len(review.panel['package']) + 1:02d}-{path.stem}.txt"
        target.parent.mkdir(exist_ok=True)
        target.write_text("\n\n".join(read_paragraphs(path)) + "\n", encoding="utf-8")
        entry["text"] = str(target.relative_to(review.folder))
    review.panel["package"] = [e for e in review.panel["package"] if e["path"] != entry["path"]] + [entry]
    review.save_panel()
    return entry


def add_source(review: Review, name: str, url: str | None = None, file: Path | None = None, fetch: Fetch = http_fetch) -> Path:
    if not SOURCE_NAME.match(name):
        raise ReviewError("source name must be lower-case letters, digits and hyphens, e.g. bmc-endo-guidelines")
    if (url is None) == (file is None):
        raise ReviewError("give exactly one of --url or --file")
    if url is not None:
        try:
            body, charset = fetch(url)
        except OSError as exc:
            raise ReviewError(f"could not fetch {url}: {exc}; save the page text and use --file instead") from exc
        text, origin = html_to_text(body.decode(charset, errors="replace")), url
    else:
        if file.suffix.lower() in {".html", ".htm"}:
            text = html_to_text(file.read_text(encoding="utf-8-sig", errors="replace"))
        else:
            text = "\n\n".join(read_paragraphs(file))
        origin = str(file.resolve())
    if not text.strip():
        raise ReviewError(f"no text extracted from {url or file}")
    target = review.folder / "journal" / f"{name}.txt"
    target.parent.mkdir(exist_ok=True)
    target.write_text(text + "\n", encoding="utf-8")
    review.panel.setdefault("sources", {})[name] = {
        "origin": origin,
        "retrieved_at": now(),
        "sha256": sha256(text.encode("utf-8")),
    }
    review.save_panel()
    return target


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


def source_errors(review: Review, where: str, finding: dict) -> list[str]:
    source, clause = finding.get("source"), finding.get("source_quote")
    if source is None and clause is None:
        return [f"{where}: a policy finding must cite the journal text (source and source_quote)"] if finding.get("type") == "policy" else []
    if not isinstance(source, str) or not isinstance(clause, str) or len(normalize(clause)) < MIN_QUOTE:
        return [f"{where}: source and source_quote (at least {MIN_QUOTE} characters) go together"]
    try:
        text = review.source_text(source)
    except ReviewError as exc:
        return [f"{where}: {exc}"]
    if normalize(clause) not in normalize(text):
        return [f"{where}: source_quote is not found verbatim in journal source {source!r}: {clause[:80]!r}"]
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
    errors += source_errors(review, where, finding)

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
    if review.origin == "journal":
        raise ReviewError("this round holds a journal decision letter; register its comments with add-comments")
    seat = review.seat(data.get("seat", ""))
    kind = seat.get("kind", "reviewer")
    blocked = review.blocking_stages()
    if kind == "reviewer" and blocked and not review.panel.get("gate_override"):
        stages = ", ".join(f"{sid} {outcome}" for sid, outcome in blocked)
        raise ReviewError(
            f"screening stopped the manuscript ({stages}); ask the owner, then record their decision with "
            "`panel.py proceed` before registering reviewers, or `panel.py scope <folder> screening` to stop here"
        )
    errors = []
    if data.get("engine") != seat["engine"]:
        errors.append(f"engine {data.get('engine')!r} does not match panel.json ({seat['engine']!r}) for {seat['id']}")
    if not isinstance(data.get("summary"), str) or not data["summary"].strip():
        errors.append("summary is required")
    outcome = data.get("outcome")
    if kind == "screening" and outcome not in OUTCOMES[seat["id"]]:
        errors.append(f"outcome for {seat['id']} must be one of {', '.join(sorted(OUTCOMES[seat['id']]))}")
    if kind == "reviewer" and outcome is not None:
        errors.append("reviewers do not give an outcome; only the screening stages do")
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

    numbered = [{"id": f"{review.id_prefix}{review.round}-{seat['id']}-{i}", **f} for i, f in enumerate(findings, start=1)]
    review.registry["seats"][seat["id"]] = {
        "engine": data["engine"],
        "outcome": outcome,
        "summary": data["summary"],
        "strengths": strengths,
        "findings": numbered,
        "source": str(seat_file.resolve()),
        "source_sha256": sha256(seat_file.read_bytes()),
        "registered_at": now(),
    }
    write_json(review.folder / "findings.json", review.registry)
    return numbered


def comment_errors(review: Review, where: str, comment: Any, source: str) -> list[str]:
    if not isinstance(comment, dict):
        return [f"{where}: must be an object"]
    errors = [f"{where}: unknown field {key!r}" for key in sorted(set(comment) - COMMENT_KEYS)]
    if comment.get("severity") not in SEVERITIES:
        errors.append(f"{where}: severity must be one of {', '.join(SEVERITIES)}")
    if comment.get("type") not in TYPES:
        errors.append(f"{where}: type must be one of {', '.join(sorted(TYPES))}")
    for key in ("comment", "request"):
        if not isinstance(comment.get(key), str) or not comment[key].strip():
            errors.append(f"{where}: {key} is required")
    if isinstance(comment.get("comment"), str):
        errors += source_errors(review, where, {"source": source, "source_quote": comment["comment"]})
    if "location" in comment or "quote" in comment:
        errors += quote_errors(review, where, comment)
    return errors


def add_comments(review: Review, letter_file: Path) -> list[dict]:
    """Register one editor's or reviewer's comments from a real decision letter, each copied verbatim."""
    if review.origin != "journal":
        raise ReviewError("add-comments is for journal rounds; prepare one with --origin journal")
    data = load_json(letter_file)
    if not isinstance(data, dict):
        raise ReviewError(f"{letter_file} must hold a JSON object")
    errors = [f"unknown field {k!r}" for k in sorted(set(data) - {"seat", "name", "source", "comments"})]
    sid, name, source, comments = data.get("seat"), data.get("name"), data.get("source"), data.get("comments")
    if not isinstance(sid, str) or not SEAT_ID.match(sid):
        errors.append("seat must be a short lower-case id such as editor, reviewer1 or reviewer2")
    elif any(s["id"] == sid for s in review.panel["seats"]):
        errors.append(f"seat {sid!r} is already registered in this round")
    if not isinstance(name, str) or not name.strip():
        errors.append("name is required, as written in the letter (e.g. 'Reviewer #1')")
    if not isinstance(source, str):
        errors.append("source must name the decision letter saved with add-source")
        source = ""
    if not isinstance(comments, list) or not comments:
        errors.append("comments must be a non-empty list")
        comments = []
    for i, comment in enumerate(comments, start=1):
        errors += comment_errors(review, f"comment {i}", comment, source)
    if errors:
        raise ReviewError(f"{letter_file} was not registered:\n- " + "\n- ".join(errors))

    numbered = [
        {"id": f"{review.id_prefix}{review.round}-{sid}-{i}", **c, "source": source}
        for i, c in enumerate(comments, start=1)
    ]
    review.panel["seats"].append(seat_entry(sid, name, "journal", "journal"))
    review.save_panel()
    review.registry["seats"][sid] = {
        "engine": "journal",
        "outcome": None,
        "summary": None,
        "strengths": [],
        "findings": numbered,
        "source": str(letter_file.resolve()),
        "source_sha256": sha256(letter_file.read_bytes()),
        "registered_at": now(),
    }
    write_json(review.folder / "findings.json", review.registry)
    return numbered


def proceed(review: Review, note: str) -> None:
    if not review.blocking_stages():
        raise ReviewError("no screening stage has returned or rejected the manuscript; nothing to override")
    if not note.strip():
        raise ReviewError("record who decided and why, e.g. '负责人 2026-12-14 要求继续送审，以评估科学问题'")
    review.panel["gate_override"] = {"note": note, "at": now()}
    review.save_panel()


def set_scope(review: Review, scope: str) -> None:
    if scope not in SCOPES:
        raise ReviewError(f"scope must be one of {', '.join(sorted(SCOPES))}")
    review.panel["scope"] = scope
    review.save_panel()


# ---------- status, rendering and report checks ----------


def status_lines(review: Review) -> list[str]:
    lines = [
        (f"Journal decision letter, revision round {review.round}" if review.origin == "journal"
         else f"Round {review.round} ({review.scope})") + f": {review.panel['manuscript']['source']}",
        f"Journal: {review.panel.get('journal') or 'not set'}; "
        f"package files: {len(review.panel.get('package', []))}; journal sources: {', '.join(review.panel.get('sources', {})) or 'none'}",
    ]
    for seat in review.panel["seats"]:
        entry = review.registry["seats"].get(seat["id"])
        state = "not registered"
        if entry:
            counts = {s: sum(f["severity"] == s for f in entry["findings"]) for s in SEVERITIES}
            state = ("outcome " + entry["outcome"] + "; " if entry.get("outcome") else "") + "registered: " + ", ".join(
                f"{n} {s}" for s, n in counts.items()
            )
        extra = "".join(f"; {key} {seat[key]}" for key in ("dispatch", "fallback") if seat.get(key))
        lines.append(f"- {seat['id']} ({seat['name']}, {seat['engine']}{extra}): {state}")
    blocked = review.blocking_stages()
    if blocked:
        override = review.panel.get("gate_override")
        lines.append(
            "GATE: " + ", ".join(f"{sid} {o}" for sid, o in blocked)
            + (f" - owner chose to continue: {override['note']}" if override else " - ask the owner before running reviewers")
        )
    missing = [sid for sid in review.required_ids() if sid not in review.registry["seats"]]
    lines.append("All required stages and reviewers registered." if not missing else f"Missing: {', '.join(missing)}")
    return lines


def render(review: Review) -> str:
    out = [f"# 第 {review.round} 轮意见汇总", ""]
    for seat in review.panel["seats"]:
        entry = review.registry["seats"].get(seat["id"])
        out.append(f"## {seat['name']}（{seat['id']}，{seat['engine']}）")
        out.append("")
        if not entry:
            out += ["尚未登记。", ""]
            continue
        if entry.get("outcome"):
            out += [f"结论：{entry['outcome']}", ""]
        if entry.get("summary"):
            out += [f"总体评价：{entry['summary']}", ""]
        for strength in entry["strengths"]:
            out.append(f"- 优点（{', '.join(strength['location'])}）：{strength['note']}")
        if entry["strengths"]:
            out.append("")
        for f in entry["findings"]:
            tags = [f["severity"], f["type"], *([f["necessity"]] if f.get("necessity") else [])]
            if f.get("follows_up"):
                tags.append(f"回应 {f['follows_up']}：{f['resolution']}")
            out += [f"### {f['id']}（{'；'.join(tags)}）", ""]
            if "comment" in f:
                out += [f"- 审稿意见原文：“{f['comment']}”", f"- 要求：{f['request']}"]
                if f.get("location"):
                    out += [f"- 涉及位置：{', '.join(f['location'])}", f"- 稿件原文：“{f['quote']}”"]
                out.append("")
                continue
            out += [f"- 位置：{', '.join(f['location'])}", f"- 原文：“{f['quote']}”"]
            if f.get("source"):
                out.append(f"- 期刊原文（{f['source']}）：“{f['source_quote']}”")
            out += [
                f"- 观察：{f['observation']}",
                f"- 依据：{f['basis']}",
                f"- 影响：{f['impact']}",
                f"- 要求：{f['request']}",
                "",
            ]
    return "\n".join(out)


def check_report(review: Review, report: Path) -> tuple[list[str], list[str]]:
    text = report.read_text(encoding="utf-8")
    prior = review.previous()
    ids = set(review.seat_ids()) | (set(prior.seat_ids()) if prior else set())
    seats = "|".join(re.escape(s) for s in sorted(ids, key=len, reverse=True))
    cited = set(re.findall(rf"\b[RJ]\d+-(?:{seats})-\d+\b", text))
    errors, notes = [], []

    missing = [sid for sid in review.required_ids() if sid not in review.registry["seats"]]
    if missing:
        errors.append(f"stages or reviewers without registered findings: {', '.join(missing)}")
    if review.scope == "full" and review.blocking_stages() and not review.panel.get("gate_override"):
        errors.append("a screening stage stopped the manuscript but no owner decision to continue is recorded")

    current = {f["id"]: f for _, f in review.findings()}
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
    p.add_argument("--journal", help="target journal name")
    p.add_argument("--scope", default="full", choices=sorted(SCOPES), help="screening: stages 1-3 only")
    p.add_argument("--origin", default="panel", choices=sorted(ORIGINS),
                   help="journal: import a real decision letter (use the manuscript version the journal reviewed)")
    p.add_argument("--round", type=int, dest="round_no", help="journal rounds only: revision round number (default 1)")

    p = sub.add_parser("add-file", help="record one file of the submission package")
    p.add_argument("folder", type=Path)
    p.add_argument("file", type=Path)
    p.add_argument("--role", required=True, choices=sorted(FILE_ROLES))

    p = sub.add_parser("add-source", help="save a journal requirement text (web page or owner-supplied file)")
    p.add_argument("folder", type=Path)
    p.add_argument("name", help="short id, e.g. bmc-endo-guidelines")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--url")
    src.add_argument("--file", type=Path, help=".html, .docx, .md or .txt")

    p = sub.add_parser("add", help="validate one stage's or reviewer's JSON and register its findings")
    p.add_argument("folder", type=Path)
    p.add_argument("seat_file", type=Path)

    p = sub.add_parser("add-comments", help="register one editor's or reviewer's comments from a saved decision letter")
    p.add_argument("folder", type=Path)
    p.add_argument("letter_file", type=Path)

    p = sub.add_parser("proceed", help="record the owner's decision to send a stopped manuscript to the reviewers")
    p.add_argument("folder", type=Path)
    p.add_argument("--note", required=True)

    p = sub.add_parser("scope", help="set the round to full (stages and reviewers) or screening (stages only)")
    p.add_argument("folder", type=Path)
    p.add_argument("value", choices=sorted(SCOPES))

    for name, text in (("status", "show the gate and which stages and reviewers are registered"),
                       ("render", "write findings.md, all registered findings grouped by stage and reviewer")):
        p = sub.add_parser(name, help=text)
        p.add_argument("folder", type=Path)

    p = sub.add_parser("check-report", help="check that the editor's report cites registered findings only and handles every major one")
    p.add_argument("folder", type=Path)
    p.add_argument("report", type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            review = prepare(args.manuscript, args.out, args.previous, args.journal, args.scope, args.origin, args.round_no)
            print(f"Round {review.round}: {len(review.paragraphs)} paragraphs written to {args.out / 'manuscript.txt'}")
            return 0
        review = Review(args.folder)
        if args.command == "add-file":
            entry = add_file(review, args.file, args.role)
            print(f"Recorded {entry['role']}: {entry['path']}" + (f" (text in {entry['text']})" if entry["text"] else ""))
        elif args.command == "add-source":
            print(f"Saved {add_source(review, args.name, args.url, args.file)}")
        elif args.command == "add":
            numbered = add(review, args.seat_file)
            print(f"Registered {len(numbered)} finding(s): {', '.join(f['id'] for f in numbered) or 'none'}")
            if review.blocking_stages() and not review.panel.get("gate_override"):
                print("GATE: a screening stage stopped the manuscript; tell the owner and wait for their decision.")
        elif args.command == "add-comments":
            numbered = add_comments(review, args.letter_file)
            print(f"Registered {len(numbered)} comment(s): {', '.join(f['id'] for f in numbered)}")
        elif args.command == "proceed":
            proceed(review, args.note)
            print("Owner decision recorded; reviewers may now be registered.")
        elif args.command == "scope":
            set_scope(review, args.value)
            print(f"Scope set to {args.value}.")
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
