#!/usr/bin/env python3
"""Check that cited works exist, and whether they were retracted, before they go into a review report.

Each reference is a DOI, a PMID or a title. DOIs are looked up in Crossref and PubMed, PMIDs in PubMed
(then Crossref through the DOI it lists), and titles in PubMed's title search, then Crossref's bibliographic search. A title counts as
verified only when exactly one PubMed (or, failing that, Crossref) record has the same title; otherwise the
candidates are listed for a person to judge. Retractions, withdrawals and expressions of concern come from Crossref's update notices
(which include Retraction Watch data) and PubMed's publication types.

Prints one JSON object per reference. Exits 1 when any reference is not verified or is retracted, so the
editor cannot miss it. Set NCBI_API_KEY to raise PubMed's request limit; it works without one.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

USER_AGENT = "manuscript-reviewer/1.2 (reference check)"
CROSSREF = "https://api.crossref.org/works"
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
DOI = re.compile(r"(10\.\d{4,9}/\S+)", re.IGNORECASE)
PMID = re.compile(r"^(?:pmid:?\s*)?(\d{1,9})$", re.IGNORECASE)
RETRACTING = {"retraction", "withdrawal", "removal"}
NOTICE_TYPES = RETRACTING | {"expression_of_concern", "correction", "erratum"}
SKIPPED_TYPES = {"component", "peer-review"}
NCBI_PAUSE = 0.12 if os.environ.get("NCBI_API_KEY") else 0.35


class NotFound(Exception):
    pass


def http_json(url: str, retry: bool = True) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise NotFound(url) from exc
        if exc.code == 429 and retry:  # PubMed rate limit when several references are checked in a row
            time.sleep(2)
            return http_json(url, retry=False)
        raise


Fetch = Callable[[str], Any]


def classify(ref: str) -> tuple[str, str]:
    ref = ref.strip()
    if match := DOI.search(ref):
        return "doi", match.group(1).rstrip(".,;)").lower()
    if match := PMID.match(ref):
        return "pmid", match.group(1)
    return "title", ref


def simple_title(title: str) -> str:
    title = re.sub(r"^(retracted|withdrawn)\s*:\s*", "", title.strip(), flags=re.IGNORECASE)
    return re.sub(r"[^0-9a-z一-鿿]+", " ", title.casefold()).strip()


# ---------- Crossref ----------


def crossref_record(message: dict) -> dict:
    issued = (message.get("issued") or {}).get("date-parts") or [[None]]
    authors = [a.get("family") or a.get("name") for a in message.get("author", [])]
    return {
        "title": (message.get("title") or [""])[0],
        "authors": [a for a in authors if a][:3] + (["et al."] if len(authors) > 3 else []),
        "journal": (message.get("container-title") or [""])[0],
        "year": issued[0][0],
        "doi": (message.get("DOI") or "").lower(),
        "type": message.get("type"),
    }


def crossref_notices(message: dict) -> list[dict]:
    notices = []
    for item in message.get("updated-by", []) or []:
        if item.get("type") in NOTICE_TYPES:
            notices.append({"type": item["type"], "doi": item.get("DOI"), "source": item.get("source", "crossref")})
    # The record itself is a retraction or correction notice for another work.
    for item in message.get("update-to", []) or []:
        if item.get("type") in NOTICE_TYPES:
            notices.append({"type": f"is a {item['type']} notice for", "doi": item.get("DOI"), "source": "crossref"})
    return notices


def crossref_by_doi(doi: str, fetch: Fetch) -> dict:
    return fetch(f"{CROSSREF}/{urllib.parse.quote(doi, safe='/()')}")["message"]


def crossref_by_title(title: str, fetch: Fetch) -> list[dict]:
    query = urllib.parse.urlencode({"query.bibliographic": title, "rows": 5})
    items = fetch(f"{CROSSREF}?{query}")["message"]["items"]
    return [i for i in items if i.get("type") not in SKIPPED_TYPES]


# ---------- PubMed ----------


def ncbi(path: str, params: dict, fetch: Fetch) -> Any:
    if os.environ.get("NCBI_API_KEY"):
        params = {**params, "api_key": os.environ["NCBI_API_KEY"]}
    time.sleep(NCBI_PAUSE)
    return fetch(f"{EUTILS}/{path}?{urllib.parse.urlencode({**params, 'retmode': 'json'})}")


def pubmed_summaries(pmids: list[str], fetch: Fetch) -> list[dict]:
    if not pmids:
        return []
    result = ncbi("esummary.fcgi", {"db": "pubmed", "id": ",".join(pmids)}, fetch).get("result", {})
    return [result[p] for p in pmids if p in result and "error" not in result[p]]


def pubmed_summary(pmid: str, fetch: Fetch) -> dict | None:
    found = pubmed_summaries([pmid], fetch)
    return found[0] if found else None


def pmid_for_doi(doi: str, fetch: Fetch) -> str | None:
    ids = ncbi("esearch.fcgi", {"db": "pubmed", "term": f"{doi}[doi]"}, fetch)["esearchresult"]["idlist"]
    return ids[0] if len(ids) == 1 else None


def pmids_for_title(title: str, fetch: Fetch) -> list[str]:
    # Phrase searches fail on punctuation and short stopwords ("the", "an") return nothing as [ti] terms, so the
    # search uses the longer words only; the exact title comparison afterwards restores precision.
    words = [w for w in simple_title(title).split() if not (w.isalpha() and w.isascii() and len(w) <= 3)]
    term = " AND ".join(f"{word}[ti]" for word in words)
    return ncbi("esearch.fcgi", {"db": "pubmed", "term": term, "retmax": 20}, fetch)["esearchresult"]["idlist"]


def pubmed_record(summary: dict) -> dict:
    ids = {i["idtype"]: i["value"] for i in summary.get("articleids", [])}
    year = re.match(r"\d{4}", summary.get("pubdate", ""))
    return {
        "title": summary.get("title", "").rstrip("."),
        "authors": [a["name"] for a in summary.get("authors", [])][:3] + (["et al."] if len(summary.get("authors", [])) > 3 else []),
        "journal": summary.get("fulljournalname", ""),
        "year": int(year.group()) if year else None,
        "doi": ids.get("doi", "").lower(),
        "pmid": ids.get("pubmed"),
    }


def pubmed_notices(summary: dict) -> list[dict]:
    types = summary.get("pubtype", [])
    notices = []
    if "Retracted Publication" in types:
        notices.append({"type": "retraction", "doi": None, "source": "pubmed"})
    if "Expression of Concern" in types:
        notices.append({"type": "is an expression_of_concern notice", "doi": None, "source": "pubmed"})
    if "Retraction of Publication" in types:
        notices.append({"type": "is a retraction notice for", "doi": None, "source": "pubmed"})
    return notices


# ---------- one reference ----------


def check(ref: str, fetch: Fetch = http_json) -> dict:
    kind, value = classify(ref)
    result: dict = {"query": ref, "kind": kind, "status": "not_found", "record": None, "notices": [], "sources": []}
    try:
        lookup(result, kind, value, fetch)
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as exc:
        result["status"] = "error"
        result["error"] = f"{type(exc).__name__}: {exc}"
    except NotFound:
        result["status"] = "not_found"
    result["retracted"] = any(n["type"] in RETRACTING for n in result["notices"])
    return result


def lookup(result: dict, kind: str, value: str, fetch: Fetch) -> None:
    if kind == "title":
        # A title is verified only when exactly one record carries it; several (a statement published in
        # several journals, a letter sharing the article's title) are listed for a person to choose from.
        wanted = simple_title(value)
        result["sources"].append("pubmed")
        exact = [s for s in pubmed_summaries(pmids_for_title(value, fetch), fetch) if simple_title(s.get("title", "")) == wanted]
        if len(exact) == 1:
            kind, value = "pmid", pubmed_record(exact[0])["pmid"]
        elif exact:
            result["status"] = "candidates"
            result["candidates"] = [pubmed_record(s) for s in exact]
            return
        else:
            items = crossref_by_title(value, fetch)
            result["sources"].append("crossref")
            same = [i for i in items if simple_title((i.get("title") or [""])[0]) == wanted]
            if len(same) == 1:
                kind, value = "doi", same[0]["DOI"].lower()
            else:
                result["status"] = "candidates" if items else "not_found"
                result["candidates"] = [crossref_record(i) for i in (same or items)]
                return

    crossref_msg, summary = None, None
    if kind == "pmid":
        summary = pubmed_summary(value, fetch)
        result["sources"].append("pubmed")
        if summary is None:
            return
        doi = pubmed_record(summary)["doi"]
    else:
        doi = value
    if doi:
        try:
            crossref_msg = crossref_by_doi(doi, fetch)
            result["sources"].append("crossref")
        except NotFound:
            if kind == "doi":
                return
    if summary is None and doi:
        pmid = pmid_for_doi(doi, fetch)
        result["sources"].append("pubmed")
        summary = pubmed_summary(pmid, fetch) if pmid else None

    record = crossref_record(crossref_msg) if crossref_msg else pubmed_record(summary)
    record["pmid"] = pubmed_record(summary)["pmid"] if summary else None
    result["record"] = record
    result["notices"] = (crossref_notices(crossref_msg) if crossref_msg else []) + (pubmed_notices(summary) if summary else [])
    result["status"] = "verified"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("refs", nargs="+", help="DOI, PMID or quoted title")
    parser.add_argument("--pretty", action="store_true", help="indent the JSON output")
    args = parser.parse_args(argv)
    results = [check(ref) for ref in args.refs]
    print(json.dumps(results if len(results) > 1 else results[0], ensure_ascii=False, indent=2 if args.pretty else None))
    return 0 if all(r["status"] == "verified" and not r["retracted"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
