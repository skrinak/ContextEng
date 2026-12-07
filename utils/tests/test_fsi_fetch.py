from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from typing import Any

UTILS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(UTILS))

fsi_corpus = importlib.import_module("fsi_corpus")
fsi_sources = importlib.import_module("fsi_sources")
fsi_fetch = importlib.import_module("fsi_fetch")

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "fsi"
FETCH = FIXTURES / "fetch"
BASE = FIXTURES / "base"


class FixtureCache(fsi_fetch.Cache):
    def __init__(self, files: dict[str, str]) -> None:
        super().__init__(Path("unused"), refresh=False, offline=True)
        self.files = files

    def get(self, source_id: str, name: str, url: str, headers: Any = None, data: Any = None) -> bytes:
        for suffix, fixture in self.files.items():
            if name.endswith(suffix):
                return (FETCH / fixture).read_bytes()
        raise fsi_fetch.FetchError(f"no fixture for {name}")


def source(**fetch: Any) -> dict[str, Any]:
    return {"id": "fixture", "title": "Fixture", "citation": "Fixture Act", "cites": ["https://example.gov/x"], "fetch": fetch}


def by_citation(fetched: Any) -> dict[str, Any]:
    return {unit.citation: unit for unit in fetched.units}


def test_ecfr_emits_one_unit_per_section_and_skips_reserved_ones() -> None:
    cache = FixtureCache({"titles.json": "titles.json", ".xml": "ecfr.xml"})
    fetched = fsi_fetch.fetch_ecfr(source(adapter="ecfr", title=17, parts=["999"]), cache)
    units = by_citation(fetched)
    assert list(units) == ["17 CFR 999.1", "17 CFR 999.3", "17 CFR part 999, Appendix A to Part 999"]
    assert "not less than six years all records" in units["17 CFR 999.1"].text
    assert units["17 CFR 999.1"].url == "https://www.ecfr.gov/current/title-17/section-999.1"
    assert "2026-01-02" in fetched.text_as_of


def test_ecfr_section_filter_keeps_only_the_named_sections() -> None:
    cache = FixtureCache({"titles.json": "titles.json", ".xml": "ecfr.xml"})
    fetched = fsi_fetch.fetch_ecfr(source(adapter="ecfr", title=17, parts=["999"], sections=["999.3"]), cache)
    assert [u.citation for u in fetched.units] == ["17 CFR 999.3"]


def test_uscode_keeps_statute_and_source_credit_and_omits_editorial_notes() -> None:
    cache = FixtureCache({".htm": "uscode.htm"})
    fetched = fsi_fetch.fetch_uscode(source(adapter="uscode", edition=2024, title=99, granule="chap1"), cache)
    units = by_citation(fetched)
    assert list(units) == ["99 U.S.C. 1", "99 U.S.C. 2a"]
    assert "national concern" in units["99 U.S.C. 1"].text
    assert "Pub. L. 1–1" in units["99 U.S.C. 1"].text
    assert "editorial note" not in units["99 U.S.C. 1"].text
    assert "current through 2025-01-06" in fetched.text_as_of


def test_govinfo_splits_on_sections_and_drops_page_markers() -> None:
    cache = FixtureCache({".htm": "plaw.htm"})
    fetched = fsi_fetch.fetch_govinfo(source(adapter="govinfo", package="PLAW-999publ1"), cache)
    units = by_citation(fetched)
    assert list(units) == ["Fixture Act, front matter", "Fixture Act, §1", "Fixture Act, §2", "Fixture Act, §3"]
    assert "7 years" in units["Fixture Act, §3"].text
    assert all("[[Page" not in u.text for u in fetched.units)


def test_eu_text_with_eli_ids_splits_into_articles_and_annexes() -> None:
    units = fsi_fetch.split_eu((FETCH / "eu-eli.xhtml").read_text(encoding="utf-8"), "Regulation 9999/1", "https://example.eu/x")
    assert [u.citation for u in units] == [
        "Regulation 9999/1, preamble and recitals", "Regulation 9999/1, Article 1",
        "Regulation 9999/1, Article 2", "Regulation 9999/1, Annex I",
    ]
    assert units[1].heading == "Article 1 — Subject matter"
    assert "(a) firms shall keep records;" in units[1].text
    assert "five years" in units[2].text


def test_eu_text_without_eli_ids_folds_a_quoted_article_into_the_one_that_quotes_it() -> None:
    units = fsi_fetch.split_eu((FETCH / "eu-classes.xhtml").read_text(encoding="utf-8"), "Directive 9999/2", "https://example.eu/y")
    assert [u.citation for u in units] == [
        "Directive 9999/2, preamble and recitals", "Directive 9999/2, Article 1",
        "Directive 9999/2, Article 2", "Directive 9999/2, Annex Ii",
    ]
    assert "quoted replacement text" in units[1].text
    assert "▼" not in units[1].text


def test_uk_legislation_cites_sections_and_schedules_and_never_emits_quoted_or_repealed_text_as_a_unit() -> None:
    cache = FixtureCache({"data.xml": "uk.xml"})
    record = source(adapter="uk-legislation", path="ukpga/2999/1")
    fetched = fsi_fetch.fetch_uk(record, cache)
    units = by_citation(fetched)
    assert list(units) == ["Fixture Act, s. 19", "Fixture Act, Schedule 1, Paragraph 3"]
    assert units["Fixture Act, s. 19"].heading == "s. 19 — The general prohibition"
    assert "(1) No person may carry on a regulated activity unless he is authorised." in units["Fixture Act, s. 19"].text
    assert units["Fixture Act, s. 19"].text.startswith("(1) No person")
    assert "(19A) Quoted amendment text" in units["Fixture Act, s. 19"].text
    assert "2025-03-13" in fetched.text_as_of


def test_split_parts_respects_the_limit_and_loses_nothing() -> None:
    text = (FETCH / "ecfr.xml").read_text(encoding="utf-8") * 40
    parts = fsi_fetch.split_parts(text, limit=500)
    assert all(len(part.text) <= 500 for part in parts)
    assert "".join(part.text for part in parts).replace("\n", "").replace(" ", "") == text.replace("\n", "").replace(" ", "")


def test_a_part_carries_the_paragraphs_it_falls_under_and_breaks_at_a_new_top_level_paragraph() -> None:
    text = (FETCH / "outline.txt").read_text(encoding="utf-8").strip()
    parts = fsi_fetch.split_parts(text, limit=400)
    assert [[line[:4].strip() for line in part.text.split("\n")] for part in parts] == [
        ["(a)"], ["(b)", "(1)", "(2)"], ["(i)", "(ii)"], ["(h)", "(i)"],
    ]
    assert [part.context for part in parts] == [
        [],
        [],
        ["(b) Every broker must preserve for a period of not less than three years:", "(2) Records of the following kinds:"],
        [],
    ]
    assert all(len(line) <= fsi_fetch.CONTEXT_CHARS + 2 for part in parts for line in part.context)


def test_quotes_are_checked_against_the_fetched_text() -> None:
    corpus = fsi_corpus.load(BASE)
    manifest = fsi_sources.load(BASE)
    quote = corpus.obligations[0]["source"]["quote"]
    found = fsi_fetch.check_quotes(corpus, manifest, {"fixture-cfr": fsi_fetch.comparable(f"before  {quote}\nafter")})
    missing = fsi_fetch.check_quotes(corpus, manifest, {"fixture-cfr": "some other text"})
    absent = fsi_fetch.check_quotes(corpus, manifest, {})
    assert {q["result"] for q in found} == {"found"}
    assert {q["result"] for q in missing} == {"not-found"}
    assert {q["result"] for q in absent} == {"not-fetched"}


def test_text_that_is_not_law_says_so_in_its_first_lines() -> None:
    corpus = fsi_corpus.load(BASE)
    manifest = fsi_sources.load(BASE)
    record = manifest.sources[0]
    corpus.instruments[0]["status"] = "withdrawn"
    corpus.instruments[0]["status_note"] = "Withdrawn on 2025-06-17."
    fetched = fsi_fetch.Fetched([fsi_fetch.Unit("17 CFR 999.1", "Records", "Body text.", "https://example.gov/x")], "fixture", [])
    document = fsi_fetch.documents_for(record, fetched, corpus, manifest)[0]
    assert "NOT LAW IN FORCE. Status: withdrawn. Withdrawn on 2025-06-17." in document.text.split("\n\n")[0]
    assert document.metadata["status"] == "withdrawn"
    assert document.key == "normalized/primary/fixture-cfr/999.1.md"


def test_cache_does_not_reuse_bytes_fetched_from_another_address(tmp_path: Path) -> None:
    cache = fsi_fetch.Cache(tmp_path, refresh=False, offline=True)
    folder = tmp_path / "s"
    folder.mkdir()
    (folder / "page.html").write_bytes(b"old")
    (folder / "page.html.fetch.json").write_text(json.dumps({"url": "https://example.gov/old"}), encoding="utf-8")
    assert cache.get("s", "page.html", "https://example.gov/old") == b"old"
    try:
        cache.get("s", "page.html", "https://example.gov/new")
    except fsi_fetch.FetchError:
        return
    raise AssertionError("bytes from the old address were served for the new one")
