from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import html
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

import truststore

import fsi_corpus
import fsi_render
import fsi_sources
from fsi_corpus import Corpus, Record, normalize_url

truststore.inject_into_ssl()

CONTACT_ENV = "FSI_LINKCHECK_CONTACT"
DEFAULT_OUT = fsi_corpus.REPO / "scratch" / "fsi-kb"
TIMEOUT_S = 180
MAX_CHARS = 4000
CONTEXT_CHARS = 220
MIN_DOCUMENT_CHARS = 200
PARAGRAPH_MARKER = re.compile(r"^(?:\(([0-9]{1,3}|[a-z]{1,5}|[A-Z]{1,3})\)|([0-9]{1,3})\.)\s")
ROMAN = re.compile(r"^[ivxlc]+$")
NOT_LAW = {"withdrawn", "not_enacted", "proposed", "repealed", "superseded"}
SPARQL = "https://publications.europa.eu/webapi/rdf/sparql"
SKIP_TAGS = {"script", "style", "nav", "header", "footer", "noscript", "aside", "svg"}
BLOCK_TAGS = {
    "p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "article", "ul", "ol",
    "dt", "dd", "blockquote", "pre", "hr",
}


class FetchError(Exception):
    pass


@dataclass
class Unit:
    citation: str
    heading: str
    text: str
    url: str


@dataclass
class Part:
    context: list[str]
    text: str


@dataclass
class Fetched:
    units: list[Unit]
    text_as_of: str
    fetched_from: list[str]


@dataclass
class Document:
    key: str
    text: str
    metadata: dict[str, Any]


@dataclass
class Cache:
    root: Path
    refresh: bool
    offline: bool
    log: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    last_host: str = ""

    def get(self, source_id: str, name: str, url: str, headers: dict[str, str] | None = None, data: bytes | None = None) -> bytes:
        path = self.root / source_id / name
        meta_path = self.root / source_id / (name + ".fetch.json")
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        if path.exists() and meta.get("url") == url and not self.refresh:
            body = path.read_bytes()
        else:
            if self.offline:
                raise FetchError(f"{url} is not in the raw cache and --offline was given")
            host = urllib.parse.urlsplit(url).hostname or ""
            if host == self.last_host:
                time.sleep(0.4)
            self.last_host = host
            body = http_get(url, headers or {}, data)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
            meta = {
                "name": name,
                "url": url,
                "sha256": hashlib.sha256(body).hexdigest(),
                "bytes": len(body),
                "retrieved": dt.datetime.now(dt.UTC).date().isoformat(),
            }
            meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        self.log.setdefault(source_id, []).append(meta)
        return body


def user_agent() -> str:
    contact = os.environ.get(CONTACT_ENV, "").strip()
    return f"fsi-corpus-fetch/1.0 ({contact})" if contact else "fsi-corpus-fetch/1.0"


def http_get(url: str, headers: dict[str, str], data: bytes | None = None) -> bytes:
    request_headers = {"User-Agent": user_agent(), "Accept-Encoding": "gzip", **headers}
    last: Exception | None = None
    for attempt in range(3):
        request = urllib.request.Request(url, headers=request_headers, data=data)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
                if response.status != 200:
                    raise FetchError(f"{url} answered HTTP {response.status}")
                body = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body
        except urllib.error.HTTPError as error:
            if error.code in (400, 401, 403, 404, 406, 410):
                raise FetchError(f"{url} answered HTTP {error.code}") from error
            last = error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last = error
        time.sleep(2 * (attempt + 1))
    raise FetchError(f"{url} could not be fetched: {last}")


def squash(text: str) -> str:
    return re.sub(r"[ \t\r\f\v    ]+", " ", text).strip()


MARKER = re.compile(r"^(?:\(?[0-9a-zA-Z]{1,5}[.)]|[\u2014\u2013\u2022-])$")
EDITORIAL = re.compile(r"^[\u25bc\u25ba\u25c4]\s*[A-Z][0-9]*$")


def tidy(text: str) -> str:
    out: list[str] = []
    pending = ""
    for raw in text.replace("\r", "\n").split("\n"):
        line = squash(raw)
        if not line or EDITORIAL.match(line):
            continue
        if MARKER.match(line):
            pending = f"{pending} {line}".strip()
            continue
        out.append(f"{pending} {line}" if pending else line)
        pending = ""
    if pending:
        out.append(pending)
    return "\n".join(out)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.all: list[str] = []
        self.main: list[str] = []
        self.title: list[str] = []
        self.skip = 0
        self.in_main = 0
        self.in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIP_TAGS:
            self.skip += 1
        if tag == "title":
            self.in_title = True
        if tag == "main" or dict(attrs).get("role") == "main":
            self.in_main += 1
        elif self.in_main and tag in ("div", "section", "article"):
            pass
        if tag in BLOCK_TAGS:
            self._emit("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIP_TAGS and self.skip:
            self.skip -= 1
        if tag == "title":
            self.in_title = False
        if tag == "main" and self.in_main:
            self.in_main -= 1
        if tag in BLOCK_TAGS:
            self._emit("\n")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title.append(data)
        elif not self.skip:
            self._emit(data)

    def _emit(self, data: str) -> None:
        self.all.append(data)
        if self.in_main:
            self.main.append(data)


def html_to_text(markup: str, prefer_main: bool = True) -> tuple[str, str]:
    parser = _Text()
    parser.feed(markup)
    parser.close()
    main = tidy("".join(parser.main))
    everything = tidy("".join(parser.all))
    body = main if prefer_main and len(main) >= MIN_DOCUMENT_CHARS else everything
    return squash("".join(parser.title)), body


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml_paragraphs(element: ET.Element, skip: set[str]) -> str:
    paragraphs: list[str] = []
    for child in element:
        if _local(child.tag) in skip:
            continue
        text = squash("".join(child.itertext()))
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def fetch_ecfr(source: Record, cache: Cache) -> Fetched:
    fetch = source["fetch"]
    title = fetch["title"]
    titles = json.loads(cache.get(source["id"], "titles.json", "https://www.ecfr.gov/api/versioner/v1/titles.json"))
    as_of = next(t["up_to_date_as_of"] for t in titles["titles"] if t["number"] == title)
    wanted = set(fetch.get("sections") or [])
    units: list[Unit] = []
    urls: list[str] = []
    for part in fetch["parts"]:
        url = f"https://www.ecfr.gov/api/versioner/v1/full/{as_of}/title-{title}.xml?part={part}"
        urls.append(url)
        root = ET.fromstring(cache.get(source["id"], f"title-{title}-part-{part}.xml", url, {"Accept": "application/xml"}))
        for element in root.iter():
            kind = element.get("TYPE")
            if kind not in ("SECTION", "APPENDIX"):
                continue
            number = squash(element.get("N") or "")
            if wanted and number not in wanted:
                continue
            head = element.find("HEAD")
            heading = squash("".join(head.itertext())) if head is not None else number
            body = _xml_paragraphs(element, {"HEAD"})
            if not body or re.search(r"\[Reserved\]\s*$", heading) and len(body) < 40:
                continue
            if kind == "SECTION":
                units.append(Unit(
                    f"{title} CFR {number}", heading, body, f"https://www.ecfr.gov/current/title-{title}/section-{number}"
                ))
            else:
                units.append(Unit(
                    f"{title} CFR part {part}, {number}", heading, body,
                    f"https://www.ecfr.gov/current/title-{title}/part-{part}",
                ))
    return Fetched(units, f"eCFR, current as of {as_of}", urls)


def fetch_uscode(source: Record, cache: Cache) -> Fetched:
    fetch = source["fetch"]
    stem = f"USCODE-{fetch['edition']}-title{fetch['title']}"
    url = f"https://www.govinfo.gov/content/pkg/{stem}/html/{stem}-{fetch['granule']}.htm"
    markup = cache.get(source["id"], f"{stem}-{fetch['granule']}.htm", url).decode("utf-8", "replace")
    wanted = set(fetch.get("sections") or [])
    units: list[Unit] = []
    through = ""
    for block in re.split(r"(?=<!-- documentid:)", markup):
        head = re.search(r'<h3 class="section-head">(.*?)</h3>', block, re.S)
        ident = re.match(r"<!-- documentid:(\S+).*?currentthrough:(\d{8})", block, re.S)
        if head is None or ident is None:
            continue
        number = ident.group(1).split("_", 1)[1]
        through = ident.group(2)
        if wanted and number not in wanted:
            continue
        fields = re.findall(r"<!-- field-start:(statute|sourcecredit) -->(.*?)<!-- field-end:\1 -->", block, re.S)
        body = tidy("\n".join(html_to_text(text, prefer_main=False)[1] for _, text in fields))
        if not body:
            continue
        heading = squash(html.unescape(re.sub(r"<[^>]+>", "", head.group(1))))
        units.append(Unit(f"{fetch['title']} U.S.C. {number}", heading, body, url))
    as_of = f"United States Code, {fetch['edition']} edition"
    if through:
        as_of += f", current through {through[:4]}-{through[4:6]}-{through[6:]}"
    return Fetched(units, as_of + ". Statutory text and source credits; editorial notes omitted", [url])


def fetch_govinfo(source: Record, cache: Cache) -> Fetched:
    package = source["fetch"]["package"]
    url = f"https://www.govinfo.gov/content/pkg/{package}/html/{package}.htm"
    markup = cache.get(source["id"], f"{package}.htm", url).decode("utf-8", "replace")
    pre = re.search(r"<pre>(.*)</pre>", markup, re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", pre.group(1) if pre else markup))
    text = re.sub(r"\n\[\[Page [^\]]+\]\]\n", "\n", text)
    pieces = re.split(r"(?m)^(?=(?:SECTION 1|SEC\. \d+[A-Z]?)\. )", text)
    units: list[Unit] = []
    seen: dict[str, int] = {}
    for index, piece in enumerate(pieces):
        body = tidy(piece)
        if not body:
            continue
        match = re.match(r"(?:SECTION|SEC\.) (\d+[A-Z]?)\.", body)
        if index == 0 and match is None:
            units.append(Unit(f"{source['citation']}, front matter", "Front matter", body, url))
            continue
        number = match.group(1) if match else str(index)
        seen[number] = seen.get(number, 0) + 1
        label = f"§{number}" if seen[number] == 1 else f"§{number} (occurrence {seen[number]})"
        units.append(Unit(f"{source['citation']}, {label}", squash(body.split("\n", 1)[0])[:200], body, url))
    kind = "as enacted" if package.startswith("PLAW") else "bill text as published, never enacted"
    return Fetched(units, f"govinfo {package}, {kind}", [url])


def fetch_federalregister(source: Record, cache: Cache) -> Fetched:
    number = source["fetch"]["document"]
    api = f"https://www.federalregister.gov/api/v1/documents/{number}.json"
    info = json.loads(cache.get(source["id"], f"{number}.json", api))
    raw = cache.get(source["id"], f"{number}.txt", info["raw_text_url"]).decode("utf-8", "replace")
    body = tidy(html.unescape(re.sub(r"<[^>]+>", "", raw)))
    unit = Unit(source["citation"], info["title"], body, info["html_url"])
    return Fetched([unit], f"Federal Register, published {info['publication_date']}", [api, info["raw_text_url"]])


def _consolidated_versions(celex: str, source_id: str, cache: Cache, today: dt.date) -> list[tuple[str, str]]:
    prefix = "0" + celex[1:]
    query = (
        "PREFIX cdm: <http://publications.europa.eu/ontology/cdm#> SELECT ?celex ?date WHERE { "
        "?w cdm:resource_legal_id_celex ?celex . ?w cdm:act_consolidated_date ?date . "
        f'FILTER(STRSTARTS(STR(?celex),"{prefix}-")) }} ORDER BY DESC(?date)'
    )
    body = cache.get(
        source_id, "consolidated-versions.json", SPARQL,
        {"Accept": "application/sparql-results+json", "Content-Type": "application/x-www-form-urlencoded"},
        urllib.parse.urlencode({"query": query}).encode(),
    )
    found = []
    for row in json.loads(body)["results"]["bindings"]:
        if dt.date.fromisoformat(row["date"]["value"]) <= today:
            found.append((row["celex"]["value"], row["date"]["value"]))
    return found


def fetch_cellar(source: Record, cache: Cache, today: dt.date | None = None) -> Fetched:
    celex = source["fetch"]["celex"]
    today = today or dt.datetime.now(dt.UTC).date()
    headers = {"Accept": "application/xhtml+xml", "Accept-Language": "eng"}
    markup = ""
    as_of = ""
    url = ""
    for version, date in _consolidated_versions(celex, source["id"], cache, today)[:4]:
        url = f"http://publications.europa.eu/resource/celex/{version}"
        try:
            markup = cache.get(source["id"], f"{version}.xhtml", url, headers).decode("utf-8", "replace")
        except FetchError:
            continue
        as_of = f"consolidated version of {date} (CELEX {version}); a documentation tool, not the authentic text"
        break
    if not markup:
        url = f"http://publications.europa.eu/resource/celex/{celex}"
        markup = cache.get(source["id"], f"{celex}.xhtml", url, headers).decode("utf-8", "replace")
        as_of = f"Official Journal text as first published (CELEX {celex}); later amendments are not applied"
    return Fetched(split_eu(markup, source["citation"], source["cites"][0]), as_of, [url])


EU_ARTICLE = re.compile(r'<p[^>]*class="(?:oj-ti-art|ti-art|title-article-norm)"[^>]*>\s*(?:<[^>]+>\s*)*Article\s+([0-9]+[a-z]*)', re.I)
EU_ANNEX = re.compile(r'<p[^>]*class="(?:oj-doc-ti|doc-ti|title-annex-1)"[^>]*>\s*(?:<[^>]+>\s*)*(ANNEX(?:\s+[IVXLC0-9]+[a-z]?)?)')
EU_ELI = re.compile(r'<div[^>]*\bid="((?:art|anx)_[0-9A-Za-z]+)"')


def split_eu(markup: str, citation: str, url: str) -> list[Unit]:
    marks: list[tuple[int, str]] = []
    eli = list(EU_ELI.finditer(markup))
    if eli:
        for match in eli:
            kind, _, number = match.group(1).partition("_")
            marks.append((match.start(), f"Article {number}" if kind == "art" else f"Annex {number}"))
    else:
        last_article = 0
        for match in EU_ARTICLE.finditer(markup):
            marks.append((match.start(), f"Article {match.group(1)}"))
            last_article = match.start()
        for match in EU_ANNEX.finditer(markup):
            if match.start() > last_article:
                marks.append((match.start(), squash(match.group(1)).title()))
        marks.sort()
    units: list[Unit] = []
    preamble = html_to_text(markup[: marks[0][0]] if marks else markup, prefer_main=False)[1]
    if preamble:
        units.append(Unit(f"{citation}, preamble and recitals", "Preamble and recitals", preamble, url))
    counts: dict[str, int] = {}
    for index, (start, label) in enumerate(marks):
        end = marks[index + 1][0] if index + 1 < len(marks) else len(markup)
        body = html_to_text(markup[start:end], prefer_main=False)[1]
        if not body:
            continue
        counts[label] = counts.get(label, 0) + 1
        if counts[label] > 1:
            previous = next(u for u in reversed(units) if u.citation.endswith(f", {label}"))
            previous.text += "\n" + body
            continue
        lines = body.split("\n")
        heading = " — ".join(lines[:2]) if len(lines) > 1 and len(lines[1]) < 160 else lines[0]
        units.append(Unit(f"{citation}, {label}", heading[:240], body, url))
    return units


def _uk_lines(element: ET.Element, lines: list[str], pending: list[str], top: bool = False) -> None:
    for child in element:
        name = _local(child.tag)
        if name in ("CommentaryRef", "Commentaries", "Commentary") or (top and name == "Pnumber"):
            continue
        if name == "Pnumber":
            number = squash("".join(child.itertext()))
            pending.append(number if re.match(r"^(?:Article|Section)\b", number) or not re.match(r"^[0-9A-Za-z]+$", number) else f"({number})")
        elif name in ("Text", "Title"):
            text = squash("".join(child.itertext()))
            if text:
                lines.append(squash(" ".join(pending + [text])))
                pending.clear()
        else:
            _uk_lines(child, lines, pending)


def _uk_citation(identifier: str, path: str) -> str:
    tail = identifier.split(path + "/", 1)[-1].split("/")
    words = []
    for index in range(0, len(tail), 2):
        kind = tail[index]
        value = tail[index + 1] if index + 1 < len(tail) else ""
        words.append({"section": f"s. {value}", "article": f"Article {value}"}.get(kind, f"{kind.capitalize()} {value}".strip()))
    return ", ".join(words)


def fetch_uk(source: Record, cache: Cache) -> Fetched:
    path = source["fetch"]["path"]
    url = f"https://www.legislation.gov.uk/{path}/data.xml"
    root = ET.fromstring(cache.get(source["id"], "data.xml", url))
    parents = {child: parent for parent in root.iter() for child in parent}
    modified = next((squash(e.text or "") for e in root.iter() if _local(e.tag) == "modified"), "")
    units: list[Unit] = []
    for element in root.iter():
        if _local(element.tag) != "P1" or not element.get("IdURI"):
            continue
        ancestor = parents.get(element)
        quoted = False
        title = ""
        while ancestor is not None:
            name = _local(ancestor.tag)
            if name in ("BlockAmendment", "BlockExtract"):
                quoted = True
                break
            if name == "P1group" and not title:
                found = next((c for c in ancestor if _local(c.tag) == "Title"), None)
                title = squash("".join(found.itertext())) if found is not None else ""
            ancestor = parents.get(ancestor)
        if quoted:
            continue
        lines: list[str] = []
        _uk_lines(element, lines, [], top=True)
        body = "\n".join(lines)
        if len(re.sub(r"[.\s]", "", body)) < 20:
            continue
        label = _uk_citation(element.get("IdURI") or "", path)
        units.append(Unit(
            f"{source['citation']}, {label}", f"{label} — {title}" if title else label, body,
            element.get("DocumentURI") or url,
        ))
    as_of = "revised text published by legislation.gov.uk"
    if modified:
        as_of += f", last modified {modified[:10]}"
    return Fetched(units, as_of, [url])


IRB_ITEM = re.compile(r'<a (?:name|id)="((?:NOT|REV-RUL|REV-PROC|RR|RP|ANN|TD|REG)-[0-9A-Za-z-]+)"')


def fetch_html(source: Record, cache: Cache) -> Fetched:
    fetch = source["fetch"]
    markup = cache.get(source["id"], "page.html", fetch["url"]).decode("utf-8", "replace")
    url = fetch["url"]
    if "anchor" in fetch:
        anchor = fetch["anchor"]
        items = list(IRB_ITEM.finditer(markup))
        at = next((i for i, m in enumerate(items) if m.group(1) == anchor), None)
        if at is None:
            raise FetchError(f"{url} has no item anchored at {anchor!r}")
        end = items[at + 1].start() if at + 1 < len(items) else len(markup)
        _, body = html_to_text(markup[items[at].start():end], prefer_main=False)
        url = f"{url}#{anchor}"
    else:
        _, body = html_to_text(markup)
    if len(body) < MIN_DOCUMENT_CHARS:
        raise FetchError(f"{url} yielded {len(body)} characters of text, too few to be the document")
    return Fetched([Unit(source["citation"], source["title"], body, url)], f"as published at {url}", [fetch["url"]])


def fetch_pdf(source: Record, cache: Cache) -> Fetched:
    import pypdf

    url = source["fetch"]["url"]
    data = cache.get(source["id"], "document.pdf", url)
    if not data.startswith(b"%PDF"):
        raise FetchError(f"{url} did not return a PDF")
    reader = pypdf.PdfReader(io.BytesIO(data))
    pages = [tidy(page.extract_text() or "") for page in reader.pages]
    body = "\n".join(p for p in pages if p)
    if len(body) < MIN_DOCUMENT_CHARS * 2:
        raise FetchError(f"{url} yielded {len(body)} characters of text; it may be a scanned image")
    return Fetched([Unit(source["citation"], source["title"], body, url)], f"as published at {url}", [url])


ADAPTERS: dict[str, Callable[[Record, Cache], Fetched]] = {
    "ecfr": fetch_ecfr,
    "uscode": fetch_uscode,
    "govinfo": fetch_govinfo,
    "federalregister": fetch_federalregister,
    "cellar": fetch_cellar,
    "uk-legislation": fetch_uk,
    "html": fetch_html,
    "pdf": fetch_pdf,
}


def classify_marker(label: str, numbered: bool, stack: list[tuple[str, str, str]]) -> str:
    if numbered:
        return "numbered"
    if label.isdigit():
        return "digit"
    if label.isupper():
        return "upper"
    if ROMAN.match(label):
        letters = [entry for entry in stack if entry[0] == "letter"]
        if letters:
            previous = letters[-1][1]
            follows = len(label) == 1 and len(previous) == 1 and ord(label) - ord(previous) == 1
            return "letter" if follows and stack[-1][0] == "letter" else "roman"
        if len(label) > 1 or not stack:
            return "roman"
    return "letter"


def outline(text: str) -> list[tuple[str, list[str], int | None]]:
    stack: list[tuple[str, str, str]] = []
    rows: list[tuple[str, list[str], int | None]] = []
    for line in text.split("\n"):
        match = PARAGRAPH_MARKER.match(line)
        if match is None:
            rows.append((line, [entry[2] for entry in stack], None))
            continue
        label = match.group(1) or match.group(2)
        kind = classify_marker(label, bool(match.group(2)), stack)
        kinds = [entry[0] for entry in stack]
        if kind in kinds:
            del stack[kinds.index(kind):]
        rows.append((line, [entry[2] for entry in stack], len(stack)))
        stack.append((kind, label, line))
    return rows


def cut_line(line: str, limit: int) -> list[str]:
    pieces: list[str] = []
    rest = line
    while len(rest) > limit:
        cut = max(rest.rfind(". ", 0, limit) + 1, rest.rfind(" ", 0, limit))
        cut = cut if cut > limit // 2 else limit
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        pieces.append(rest)
    return pieces


def clip(line: str, limit: int = CONTEXT_CHARS) -> str:
    if len(line) <= limit:
        return line
    cut = line.rfind(" ", 0, limit)
    return line[:cut if cut > limit // 2 else limit].rstrip(" ,;:") + " …"


def split_parts(text: str, limit: int = MAX_CHARS) -> list[Part]:
    parts: list[Part] = []
    current: list[str] = []
    context: list[str] = []
    size = 0
    for line, ancestors, depth in outline(text):
        pieces = cut_line(line, limit) if len(line) > limit else [line]
        for number, piece in enumerate(pieces):
            opens_paragraph = depth == 0 and number == 0 and size > limit // 3
            if current and (size + len(piece) + 1 > limit or opens_paragraph):
                parts.append(Part(context, "\n".join(current)))
                current, size = [], 0
            if not current:
                inside = [line] if number and depth is not None else []
                context = [clip(entry) for entry in ancestors + inside]
            current.append(piece)
            size += len(piece) + 1
    if current:
        parts.append(Part(context, "\n".join(current)))
    return parts


def slugify(text: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9.]+", "-", text.lower())).strip("-.")[:80] or "document"


def context_for(source: Record, corpus: Corpus) -> dict[str, str]:
    by_address = fsi_sources.records_by_address(corpus)
    instruments = {r["id"]: r for r in corpus.instruments}
    record: Record | None = None
    for url in source["cites"]:
        record = by_address.get(normalize_url(url))
        if record is not None:
            break
    if record is None:
        cited = {normalize_url(u) for u in source["cites"]}
        for obligation in corpus.obligations:
            if normalize_url(obligation["source"]["url"]) in cited:
                record = instruments[obligation["instrument"]]
                break
    record = record or {}
    topics = record.get("topics") or [record.get("topic", "recordkeeping")]
    authority = corpus.registry["authorities"][source["authority"]]
    return {
        "topic": topics[0],
        "kind": record.get("type") or record.get("kind") or "regulation",
        "status": record.get("status") or "not_assessed",
        "status_note": record.get("status_note") or "",
        "authority_name": authority["name"],
        "jurisdiction": authority["jurisdiction"],
        "jurisdiction_name": corpus.registry["jurisdictions"][authority["jurisdiction"]]["name"],
    }


def status_line(context: dict[str, str]) -> str:
    status = context["status"]
    if status in NOT_LAW:
        note = f" {context['status_note']}" if context["status_note"] else ""
        return f"NOT LAW IN FORCE. Status: {status.replace('_', ' ')}.{note}"
    if status == "not_assessed":
        return "Status: not assessed by the corpus. This is the publisher's text; whether and how it applies has not been verified."
    return f"Status: {status.replace('_', ' ')}."


def documents_for(source: Record, fetched: Fetched, corpus: Corpus, manifest: fsi_sources.Manifest) -> list[Document]:
    context = context_for(source, corpus)
    licence = manifest.licences[source["licence"]]
    documents: list[Document] = []
    used: dict[str, int] = {}
    for unit in fetched.units:
        slug = slugify(unit.citation.replace(source["citation"], "", 1) or unit.citation)
        used[slug] = used.get(slug, 0) + 1
        if used[slug] > 1:
            slug = f"{slug}-{used[slug]}"
        parts = split_parts(unit.text)
        for number, part in enumerate(parts, start=1):
            suffix = f" (part {number} of {len(parts)})" if len(parts) > 1 else ""
            title = unit.citation if unit.heading in ("", unit.citation) else f"{unit.citation} — {unit.heading}"
            header = [
                f"{title}{suffix}",
                f"{source['title']} · {context['authority_name']} · {context['jurisdiction_name']}",
                status_line(context),
                f"Text as of: {fetched.text_as_of}. Source: {unit.url}",
                licence["attribution"],
            ]
            if part.context:
                header += ["", "This part falls under:", *part.context]
            name = f"{slug}-p{number:03d}.md" if len(parts) > 1 else f"{slug}.md"
            documents.append(Document(
                key=f"normalized/{source['layer']}/{source['id']}/{name}",
                text="\n".join(header) + "\n\n" + part.text + "\n",
                metadata={
                    "citation": unit.citation,
                    "source": source["id"],
                    "authority": source["authority"],
                    "jurisdiction": context["jurisdiction"],
                    "topic": context["topic"],
                    "kind": context["kind"],
                    "status": context["status"],
                    "layer": source["layer"],
                    "licence": source["licence"],
                    "text_as_of": fetched.text_as_of[:200],
                    "source_url": unit.url,
                    "part": number,
                    "parts": len(parts),
                },
            ))
    return documents


def pointer_document(source: Record, corpus: Corpus, manifest: fsi_sources.Manifest) -> Document:
    context = context_for(source, corpus)
    lines = [
        f"{source['title']} — text not held",
        f"{context['authority_name']} · {context['jurisdiction_name']}",
        "",
        "This knowledge base does not hold the text of this source, so no answer may quote or paraphrase it from here.",
        f"Why: {source['reason']}",
        f"Licence class: {manifest.licences[source['licence']]['name']}.",
        "Read it at the publisher:",
        *[f"- {url}" for url in source["cites"]],
    ]
    return Document(
        key=f"normalized/guidance/{source['id']}/pointer.md",
        text="\n".join(lines) + "\n",
        metadata={
            "citation": source["citation"],
            "source": source["id"],
            "authority": source["authority"],
            "jurisdiction": context["jurisdiction"],
            "topic": context["topic"],
            "kind": context["kind"],
            "status": context["status"],
            "layer": "pointer",
            "licence": source["licence"],
            "text_as_of": "not held",
            "source_url": source["cites"][0],
            "part": 1,
            "parts": 1,
        },
    )


INTERPRETATION_NOTICE = (
    "Engineering interpretation, not legal advice and not the text of the law. "
    "Written by {by}. Confidence: {confidence}. Verified {date}; review due {review_due}."
)


def interpretation_documents(corpus: Corpus) -> list[Document]:
    export = fsi_render.build_export(corpus)
    instruments = {r["id"]: r for r in export["instruments"]}
    obligations = {r["id"]: r for r in export["obligations"]}
    documents: list[Document] = []

    def metadata(record: Record, instrument: Record, citation: str, kind: str, url: str) -> dict[str, Any]:
        return {
            "citation": citation,
            "source": record["id"],
            "authority": instrument["authority"],
            "jurisdiction": instrument["jurisdiction"],
            "topic": instrument["topics"][0],
            "kind": kind,
            "status": instrument["status"],
            "layer": "interpretation",
            "licence": "corpus",
            "confidence": record["confidence"],
            "text_as_of": record["verified"]["date"],
            "source_url": url,
            "part": 1,
            "parts": 1,
        }

    def notice(record: Record) -> str:
        return INTERPRETATION_NOTICE.format(
            by=record["verified"]["by"], confidence=record["confidence"],
            date=record["verified"]["date"], review_due=record["review_due"],
        )

    for record in export["obligations"]:
        instrument = instruments[record["instrument"]]
        lines = [
            f"Obligation {record['id']} — {record['title']}",
            notice(record),
            f"Instrument: {instrument['title']} ({instrument['citation']}), {instrument['jurisdiction']}. Kind of obligation: {record['kind']}.",
            f"Applies to: {record['applies_to']}",
            f"Requirement: {record['requirement']}",
        ]
        retention = record.get("retention")
        if retention:
            lines.append("Retention: " + fsi_render._retention_line(retention).replace("**", ""))
        lines += [
            f"Source: {record['source']['citation']} — {record['source']['url']} (retrieved {record['source']['retrieved']})",
            f"Quoted from the source: \"{record['source']['quote']}\"",
        ]
        if record.get("controls"):
            lines.append("Controls that implement it: " + ", ".join(record["controls"]))
        documents.append(Document(
            f"normalized/interpretation/obligations/{record['id']}.md", "\n".join(lines) + "\n",
            metadata(record, instrument, record["source"]["citation"], "obligation", record["source"]["url"]),
        ))
    for record in export["controls"]:
        instrument = instruments[obligations[record["satisfies"][0]]["instrument"]]
        lines = [
            f"Control {record['id']} — {record['title']}",
            notice(record) + " Design guidance, not an attestation.",
            f"Kind: {record['kind']}. Satisfies obligations: {', '.join(record['satisfies'])}",
            f"Implementation: {record['implementation']}",
            "Evidence:",
            *[f"- {item}" for item in record["evidence"]],
        ]
        if record.get("limits"):
            lines.append(f"Limits: {record['limits']}")
        if record["aws"]:
            lines.append("AWS bindings:")
            lines += [f"- {b['service']}: {b['configuration']} ({b['doc']})" for b in record["aws"]]
        documents.append(Document(
            f"normalized/interpretation/controls/{record['id']}.md", "\n".join(lines) + "\n",
            metadata(record, instrument, record["id"], "control", record["aws"][0]["doc"] if record["aws"] else instrument["url"]),
        ))
    return documents


def comparable(text: str) -> str:
    text = text.translate(str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "}))
    return re.sub(r"\s+", " ", text).strip().lower()


def check_quotes(corpus: Corpus, manifest: fsi_sources.Manifest, texts: dict[str, str]) -> list[dict[str, str]]:
    by_address = {normalize_url(url): source for source in manifest.sources for url in source["cites"]}
    results: list[dict[str, str]] = []
    for obligation in corpus.obligations:
        source = by_address.get(normalize_url(obligation["source"]["url"]))
        entry = {"obligation": obligation["id"], "source": source["id"] if source else ""}
        if source is None:
            entry["result"] = "no-source"
        elif source["disposition"] == "pointer":
            entry["result"] = "held-out"
        elif source["id"] not in texts:
            entry["result"] = "not-fetched"
        else:
            haystack = texts[source["id"]]
            fragments = [f for f in re.split(r"\s*(?:\.\.\.|…|\[…\]|\[\.\.\.\])\s*", comparable(obligation["source"]["quote"])) if f]
            entry["result"] = "found" if all(f in haystack for f in fragments) else "not-found"
        results.append(entry)
    return results


def build(out: Path, only: set[str] | None, refresh: bool, offline: bool) -> int:
    corpus, manifest, findings = fsi_sources.validate()
    findings += fsi_corpus.Validator(corpus, dt.datetime.now(dt.UTC).date()).run()
    if findings:
        for finding in findings:
            sys.stderr.write(f"{finding}\n")
        sys.stderr.write("refusing to build from an invalid corpus or manifest\n")
        return 2
    cache = Cache(out / "raw", refresh, offline)
    documents: list[Document] = []
    report: dict[str, Any] = {}
    texts: dict[str, str] = {}
    failed: list[str] = []
    for source in manifest.sources:
        if only and source["id"] not in only:
            continue
        if source["disposition"] == "pointer":
            documents.append(pointer_document(source, corpus, manifest))
            report[source["id"]] = {"disposition": "pointer", "documents": 1}
            continue
        try:
            fetched = ADAPTERS[source["fetch"]["adapter"]](source, cache)
            if not fetched.units:
                raise FetchError("the adapter found no citable unit in what it fetched")
        except (FetchError, ET.ParseError, KeyError, StopIteration, ValueError) as error:
            failed.append(source["id"])
            report[source["id"]] = {"disposition": "ingest", "error": f"{type(error).__name__}: {error}"}
            sys.stderr.write(f"FAILED {source['id']}: {error}\n")
            continue
        built = documents_for(source, fetched, corpus, manifest)
        documents += built
        texts[source["id"]] = comparable(" ".join(unit.text for unit in fetched.units))
        report[source["id"]] = {
            "disposition": "ingest",
            "adapter": source["fetch"]["adapter"],
            "text_as_of": fetched.text_as_of,
            "fetched_from": fetched.fetched_from,
            "raw": cache.log.get(source["id"], []),
            "units": len(fetched.units),
            "documents": len(built),
            "characters": sum(len(unit.text) for unit in fetched.units),
        }
        sys.stdout.write(f"{source['id']}: {len(fetched.units)} units, {len(built)} documents\n")
    if not only:
        documents += interpretation_documents(corpus)
    quotes = check_quotes(corpus, manifest, texts) if not only else []
    normalized = out / "normalized"
    if not only and normalized.exists():
        for path in sorted(normalized.rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
    index: list[dict[str, Any]] = []
    keys: set[str] = set()
    for document in documents:
        if document.key in keys:
            raise RuntimeError(f"two documents share the key {document.key}")
        keys.add(document.key)
        path = out / document.key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(document.text, encoding="utf-8")
        sidecar = json.dumps({"metadataAttributes": document.metadata}, ensure_ascii=False, indent=1)
        Path(str(path) + ".metadata.json").write_text(sidecar + "\n", encoding="utf-8")
        index.append({
            "key": document.key,
            "sha256": hashlib.sha256(document.text.encode("utf-8")).hexdigest(),
            **{
                k: document.metadata[k]
                for k in (
                    "citation", "source", "layer", "status", "jurisdiction", "authority", "licence",
                    "text_as_of", "part", "parts", "source_url",
                )
            },
        })
    missing_quotes = [q for q in quotes if q["result"] not in ("found", "held-out")]
    summary = {
        "schema_version": 1,
        "generated_by": "utils/fsi_fetch.py",
        "built": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "complete": not only and not failed and not missing_quotes,
        "counts": {
            "sources": len(report),
            "ingested": sum(1 for r in report.values() if r["disposition"] == "ingest" and "error" not in r),
            "pointers": sum(1 for r in report.values() if r["disposition"] == "pointer"),
            "failed": len(failed),
            "documents": len(documents),
            "by_layer": {layer: sum(1 for d in documents if d.metadata["layer"] == layer) for layer in ("primary", "guidance", "pointer", "interpretation")},
        },
        "failed": failed,
        "quote_check": quotes,
        "sources": report,
        "documents": index,
    }
    if not only:
        export = json.dumps(fsi_render.build_export(corpus), ensure_ascii=False, indent=1)
        (out / "corpus.json").write_text(export + "\n", encoding="utf-8")
    (out / "manifest.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    counts = summary["counts"]
    sys.stdout.write(
        f"fsi fetch {'OK' if summary['complete'] or only else 'FAILED'}: {counts['ingested']} sources ingested, "
        f"{counts['pointers']} pointers, {counts['failed']} failed, {counts['documents']} documents; "
        f"quotes found {sum(1 for q in quotes if q['result'] == 'found')}/{len(quotes)}, "
        f"held out {sum(1 for q in quotes if q['result'] == 'held-out')}\n"
    )
    for quote in missing_quotes:
        sys.stderr.write(f"QUOTE {quote['result']}: {quote['obligation']} in {quote['source'] or '(no source)'}\n")
    return 0 if (only or summary["complete"]) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch and normalise the text behind every source in specs/fsi/sources.yaml.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--only", default="", help="comma-separated source ids; builds a partial tree for inspection")
    parser.add_argument("--refresh", action="store_true", help="re-fetch even when the raw bytes are cached")
    parser.add_argument("--offline", action="store_true", help="never touch the network; fail on a cache miss")
    args = parser.parse_args(argv)
    only = {s for s in args.only.split(",") if s} or None
    return build(args.out, only, args.refresh, args.offline)


if __name__ == "__main__":
    sys.exit(main())
