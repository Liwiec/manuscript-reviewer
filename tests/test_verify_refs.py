import sys
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "panel-review" / "scripts"))
import verify_refs  # noqa: E402

DOI = "10.1000/retracted.1"
RETRACTED = {
    "DOI": DOI, "type": "journal-article", "title": ["RETRACTED: Sleep and diabetes"],
    "container-title": ["Journal A"], "issued": {"date-parts": [[2015, 3]]},
    "author": [{"family": f"Author{i}"} for i in range(5)],
    "updated-by": [{"type": "retraction", "DOI": "10.1000/notice", "source": "retraction-watch"}],
}
CLEAN = {"DOI": "10.1000/clean.2", "type": "journal-article", "title": ["Exercise and mortality"],
         "container-title": ["Journal B"], "issued": {"date-parts": [[2020]]}, "author": [{"family": "Lee"}]}
SUMMARIES = {
    "111": {"title": "Sleep and diabetes.", "fulljournalname": "Journal A", "pubdate": "2015 Mar",
            "authors": [{"name": "Author0 A"}], "pubtype": ["Journal Article", "Retracted Publication"],
            "articleids": [{"idtype": "pubmed", "value": "111"}, {"idtype": "doi", "value": DOI}]},
    "222": {"title": "Exercise and mortality.", "fulljournalname": "Journal B", "pubdate": "2020",
            "authors": [], "pubtype": ["Journal Article"],
            "articleids": [{"idtype": "pubmed", "value": "222"}, {"idtype": "doi", "value": "10.1000/clean.2"}]},
    "333": {"title": "Exercise and mortality.", "fulljournalname": "Journal C", "pubdate": "2020",
            "authors": [], "pubtype": ["Journal Article"], "articleids": [{"idtype": "pubmed", "value": "333"}]},
}


class FakeNet:
    """Stands in for Crossref and PubMed; records the URLs asked for."""

    def __init__(self, title_hits=None, crossref_items=None):
        self.urls = []
        self.title_hits = title_hits or []
        self.crossref_items = crossref_items or []

    def __call__(self, url):
        self.urls.append(url)
        parsed = urllib.parse.urlparse(url)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        if parsed.netloc == "api.crossref.org":
            if "query.bibliographic" in query:
                return {"message": {"items": self.crossref_items}}
            doi = urllib.parse.unquote(parsed.path.split("/works/", 1)[1])
            for record in (RETRACTED, CLEAN):
                if record["DOI"] == doi:
                    return {"message": record}
            raise verify_refs.NotFound(url)
        if parsed.path.endswith("esearch.fcgi"):
            term = query["term"]
            if term.endswith("[doi]"):
                doi = term[: -len("[doi]")]
                ids = [p for p, s in SUMMARIES.items() if {"idtype": "doi", "value": doi} in s["articleids"]]
            else:
                ids = self.title_hits
            return {"esearchresult": {"idlist": ids}}
        if parsed.path.endswith("esummary.fcgi"):
            ids = query["id"].split(",")
            return {"result": {p: SUMMARIES.get(p, {"error": "cannot get document summary"}) for p in ids}}
        raise AssertionError(f"unexpected URL {url}")


@mock.patch.object(verify_refs, "NCBI_PAUSE", 0)
class VerifyRefsTests(unittest.TestCase):
    def test_classify_doi_url_pmid_and_title(self):
        self.assertEqual(verify_refs.classify("https://doi.org/10.1136/BMJ.n71."), ("doi", "10.1136/bmj.n71"))
        self.assertEqual(verify_refs.classify("PMID: 33782057"), ("pmid", "33782057"))
        self.assertEqual(verify_refs.classify("Exercise and mortality")[0], "title")

    def test_doi_merges_crossref_and_pubmed_and_flags_retraction(self):
        result = verify_refs.check(DOI, FakeNet())
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["retracted"])
        self.assertEqual(result["record"]["pmid"], "111")
        self.assertEqual(result["record"]["authors"], ["Author0", "Author1", "Author2", "et al."])
        self.assertEqual({n["source"] for n in result["notices"]}, {"retraction-watch", "pubmed"})

    def test_pmid_goes_through_its_doi_to_crossref(self):
        result = verify_refs.check("222", FakeNet())
        self.assertEqual((result["status"], result["retracted"]), ("verified", False))
        self.assertEqual(result["record"]["doi"], "10.1000/clean.2")
        self.assertEqual(result["sources"], ["pubmed", "crossref"])

    def test_unknown_doi_and_pmid_are_not_found(self):
        self.assertEqual(verify_refs.check("10.1000/missing", FakeNet())["status"], "not_found")
        self.assertEqual(verify_refs.check("999", FakeNet())["status"], "not_found")

    def test_title_verified_only_when_one_record_matches_exactly(self):
        one = verify_refs.check("Exercise and Mortality", FakeNet(title_hits=["222"]))
        self.assertEqual(one["status"], "verified")
        self.assertEqual(one["record"]["pmid"], "222")
        two = verify_refs.check("Exercise and mortality", FakeNet(title_hits=["222", "333"]))
        self.assertEqual(two["status"], "candidates")
        self.assertEqual([c["pmid"] for c in two["candidates"]], ["222", "333"])

    def test_title_search_drops_short_stopwords(self):
        net = FakeNet(title_hits=["222"])
        verify_refs.check("The exercise and an mortality", net)
        term = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(net.urls[0]).query))["term"]
        self.assertEqual(term, "exercise[ti] AND mortality[ti]")

    def test_title_falls_back_to_crossref_and_lists_near_misses(self):
        found = verify_refs.check("Exercise and mortality", FakeNet(crossref_items=[CLEAN]))
        self.assertEqual(found["status"], "verified")
        near = verify_refs.check("Exercise, diet and mortality", FakeNet(crossref_items=[CLEAN]))
        self.assertEqual(near["status"], "candidates")
        self.assertEqual(near["candidates"][0]["title"], "Exercise and mortality")
        self.assertEqual(verify_refs.check("Nothing like it", FakeNet())["status"], "not_found")

    def test_network_failure_is_reported_not_hidden(self):
        def broken(url):
            raise urllib.error.URLError("offline")

        result = verify_refs.check(DOI, broken)
        self.assertEqual(result["status"], "error")
        self.assertIn("offline", result["error"])

    def test_exit_code_marks_unverified_or_retracted(self):
        with mock.patch.object(verify_refs, "check", side_effect=[
            {"status": "verified", "retracted": False}, {"status": "verified", "retracted": True}]):
            with mock.patch("builtins.print"):
                self.assertEqual(verify_refs.main(["a", "b"]), 1)
        with mock.patch.object(verify_refs, "check", return_value={"status": "verified", "retracted": False}):
            with mock.patch("builtins.print"):
                self.assertEqual(verify_refs.main(["a"]), 0)


if __name__ == "__main__":
    unittest.main()
