#!/usr/bin/env python3
"""Measure what an editorial office checks mechanically before a manuscript goes anywhere: abstract and
main-text word counts, keywords, references, table and figure numbering, required sections and required
package files, against a journal profile (JSON).

Every measure names the paragraphs it was taken from. Section boundaries are found from headings, so a
measure the script could not locate is reported as `unknown`, never guessed.
"""

from __future__ import annotations

import argparse
import itertools
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "panel-review" / "scripts"))
from panel import Review, ReviewError, load_json, normalize, write_json  # noqa: E402

KNOWN_HEADINGS = {
    "abstract", "background", "introduction", "methods", "materials and methods", "results", "discussion",
    "conclusion", "conclusions", "keywords", "key words", "references", "declarations", "acknowledgements",
    "acknowledgments", "abbreviations", "funding", "competing interests", "ethics approval and consent to participate",
    "consent for publication", "availability of data and materials", "authors' contributions", "author contributions",
    "supplementary information", "supplementary material", "strengths and limitations", "list of abbreviations",
    "figure legends", "figure captions", "figures", "tables", "table legends", "appendix", "supplementary materials",
}
MAIN_START = {"introduction", "background"}
MAIN_END = {
    "references", "declarations", "abbreviations", "list of abbreviations", "acknowledgements", "acknowledgments", "funding",
    "competing interests", "supplementary information", "supplementary material", "availability of data and materials",
    "authors' contributions", "author contributions", "ethics approval and consent to participate",
}
WORD = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|[A-Za-z0-9]+(?:['’.\-][A-Za-z0-9]+)*")
CJK = re.compile(r"[㐀-鿿]")
NUMBERED = re.compile(r"^\s*\[?\d{1,4}[\].)]\s")
DISPLAY = re.compile(r"\b(Table|Tables|Fig\.?|Figs\.?|Figure|Figures)\s+(S?\d+)", re.IGNORECASE)


def heading(text: str) -> str | None:
    """The heading name a paragraph is, or None. Numbering ('2.', '2.1') and a trailing colon are ignored."""
    t = re.sub(r"^\s*\d+(\.\d+)*\.?\s*", "", normalize(text)).rstrip(":").strip().lower()
    return t if t in KNOWN_HEADINGS else None


def word_count(text: str) -> int:
    return len(WORD.findall(text)) + len(CJK.findall(text))


def is_table_row(text: str) -> bool:
    return " | " in text


def section_heading_at(text: str, target: str) -> bool:
    """A paragraph opens the section: a heading on its own line, or an inline heading such as 'Funding: ...'."""
    if not text.startswith(target):
        return False
    rest = text[len(target):].lstrip()
    return not rest or rest[0] in ":：" or len(text) <= len(target) + 20


def keywords_paragraph(pid: str, text: str) -> bool:
    return bool(re.match(r"^\s*(keywords|key words)\b", normalize(text), re.IGNORECASE))


def locate(paragraphs: dict[str, str]) -> dict[str, Any]:
    ids = list(paragraphs)
    heads = {pid: heading(paragraphs[pid]) for pid in ids}
    first = lambda names, start=0: next((i for i in range(start, len(ids)) if heads[ids[i]] in names), None)  # noqa: E731

    abstract_at = first({"abstract"})
    keywords_at = next((i for i, pid in enumerate(ids) if keywords_paragraph(pid, paragraphs[pid])), None)
    abstract = None
    if abstract_at is not None:
        end = keywords_at if keywords_at is not None and keywords_at > abstract_at else first({"introduction"}, abstract_at + 1)
        if end is not None:
            abstract = ids[abstract_at + 1 : end]

    after_abstract = max(i for i in (abstract_at, keywords_at, -1) if i is not None) + 1
    main_at = first(MAIN_START, after_abstract)
    main = None
    if main_at is not None:
        end = first(MAIN_END, main_at + 1)
        main = ids[main_at : end if end is not None else len(ids)]

    refs_at = first({"references"})
    references = None
    if refs_at is not None:
        end = next((i for i in range(refs_at + 1, len(ids)) if heads[ids[i]]), len(ids))
        references = ids[refs_at + 1 : end]
        # A typed numbered list ends at its first unnumbered paragraph (e.g. an unrecognised heading or legend).
        if references and NUMBERED.match(paragraphs[references[0]]):
            references = list(itertools.takewhile(lambda pid: NUMBERED.match(paragraphs[pid]), references))
    return {
        "abstract": abstract,
        "keywords": ids[keywords_at] if keywords_at is not None else None,
        "main": main,
        "references": references,
    }


def display_items(paragraphs: dict[str, str], within: list[str] | None) -> dict[str, list]:
    """First mention of each table and figure number, in reading order, for main and supplementary items."""
    seen: dict[str, dict[str, str]] = {"table": {}, "figure": {}}
    for pid in within or list(paragraphs):
        if is_table_row(paragraphs[pid]):
            continue
        for kind, number in DISPLAY.findall(paragraphs[pid]):
            key = "table" if kind.lower().startswith("table") else "figure"
            seen[key].setdefault(number.upper(), pid)
    return {k: list(v.items()) for k, v in seen.items()}


def numbering_problems(mentions: list[tuple[str, str]]) -> list[str]:
    main = [(int(n), pid) for n, pid in mentions if not n.startswith("S")]
    numbers = [n for n, _ in main]
    problems = []
    if numbers and sorted(numbers) != list(range(1, max(numbers) + 1)):
        problems.append(f"numbers cited are {sorted(numbers)}, not 1..{max(numbers)} without gaps")
    if numbers != sorted(numbers):
        problems.append("first mentions are not in ascending order: " + ", ".join(f"{n} at {pid}" for n, pid in main))
    return problems


def check(review: Review, profile: dict | None) -> dict[str, Any]:
    paragraphs = review.paragraphs
    found = locate(paragraphs)
    profile = profile or {}
    checks: list[dict] = []

    def add(item, status, detail, where=None):
        checks.append({"item": item, "status": status, "detail": detail, "paragraphs": where or []})

    def limit(item, value, maximum, where):
        if value is None:
            add(item, "unknown", "section not located from headings; count it by hand", where)
        elif maximum is None:
            add(item, "info", f"{value}", where)
        else:
            add(item, "pass" if value <= maximum else "fail", f"{value} (limit {maximum})", where)

    abstract = found["abstract"]
    abstract_words = sum(word_count(paragraphs[p]) for p in abstract) if abstract is not None else None
    limit("abstract words", abstract_words, profile.get("abstract_max_words"), abstract and [abstract[0], abstract[-1]])

    wanted = profile.get("abstract_headings") or []
    if wanted:
        if abstract is None:
            add("abstract headings", "unknown", "abstract not located")
        else:
            text = normalize(" ".join(paragraphs[p] for p in abstract)).lower()
            missing = [h for h in wanted if not re.search(rf"(^|\s){re.escape(h.lower())}\s*:?(\s|$)", text)]
            add("abstract headings", "fail" if missing else "pass",
                "missing: " + ", ".join(missing) if missing else "all present", [abstract[0], abstract[-1]])

    kw = found["keywords"]
    rule = profile.get("keywords") or {}
    if kw is None:
        add("keywords", "fail" if rule else "info", "no paragraph starting with 'Keywords'")
    else:
        body = re.sub(r"^\s*(keywords|key words)\s*[:：]?", "", normalize(paragraphs[kw]), flags=re.IGNORECASE)
        n = len([k for k in re.split(r"[;,；，]", body) if k.strip()])
        ok = rule.get("min", 0) <= n <= rule.get("max", 10**6)
        add("keywords", ("pass" if ok else "fail") if rule else "info",
            f"{n}" + (f" (allowed {rule.get('min', 0)}-{rule.get('max', 'any')})" if rule else ""), [kw])

    main = found["main"]
    main_words = None
    if main is not None:
        main_words = sum(word_count(paragraphs[p]) for p in main if not is_table_row(paragraphs[p]))
    limit("main text words (tables excluded)", main_words, profile.get("main_text_max_words"), main and [main[0], main[-1]])

    refs = found["references"]
    limit("references", len(refs) if refs is not None else None, profile.get("references_max"), refs and [refs[0], refs[-1]])

    items = display_items(paragraphs, None)
    for kind in ("table", "figure"):
        problems = numbering_problems(items[kind])
        mentions = items[kind]
        add(f"{kind} numbering", "fail" if problems else "pass",
            "; ".join(problems) if problems else f"{len([n for n, _ in mentions if not n.startswith('S')])} cited in order",
            [pid for _, pid in mentions])
    n_display = sum(1 for kind in items for n, _ in items[kind] if not n.startswith("S"))
    if profile.get("display_items_max") is not None:
        add("tables + figures", "pass" if n_display <= profile["display_items_max"] else "fail",
            f"{n_display} (limit {profile['display_items_max']})")

    for name in profile.get("required_sections") or []:
        target = normalize(name).lower()
        hit = next((pid for pid, t in paragraphs.items() if section_heading_at(normalize(t).lower().lstrip("0123456789. "), target)), None)
        add(f"section: {name}", "pass" if hit else "fail", "found" if hit else "not found", [hit] if hit else [])

    roles = [entry["role"] for entry in review.panel.get("package", [])]
    for role in profile.get("required_files") or []:
        add(f"file: {role}", "pass" if role in roles else "fail", "provided" if role in roles else "not provided")

    return {"profile": profile.get("journal"), "located": found, "checks": checks}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="review round folder made by panel.py prepare")
    parser.add_argument("--profile", type=Path, help="journal profile JSON (see references/journal-profile.md)")
    args = parser.parse_args(argv)
    try:
        review = Review(args.folder)
        profile = load_json(args.profile) if args.profile else None
    except ReviewError as exc:
        print(exc, file=sys.stderr)
        return 1
    result = check(review, profile)
    write_json(args.folder / "techcheck.json", result)
    for c in result["checks"]:
        where = f" [{', '.join(p for p in c['paragraphs'] if p)}]" if c["paragraphs"] else ""
        print(f"{c['status'].upper():7} {c['item']}: {c['detail']}{where}")
    print(f"Wrote {args.folder / 'techcheck.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
