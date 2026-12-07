from __future__ import annotations

import argparse
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema

import fsi_corpus
from fsi_corpus import SCHEMA_BASE, Corpus, Finding, Record, normalize_url

ADAPTER_HOSTS = {
    "ecfr": "ecfr.gov",
    "uscode": "govinfo.gov",
    "govinfo": "govinfo.gov",
    "federalregister": "federalregister.gov",
    "cellar": "publications.europa.eu",
    "uk-legislation": "legislation.gov.uk",
}


@dataclass
class Manifest:
    licences: dict[str, Record]
    sources: list[Record]


def load(root: Path = fsi_corpus.DEFAULT_ROOT) -> Manifest:
    data = fsi_corpus._read_yaml(root / "sources.yaml") or {}
    return Manifest(licences=data.get("licences") or {}, sources=data.get("sources") or [])


def cited_addresses(corpus: Corpus) -> dict[str, str]:
    found: dict[str, str] = {}
    for record in corpus.instruments + corpus.holdings:
        found.setdefault(normalize_url(record["url"]), corpus.where(record))
    for record in corpus.obligations:
        found.setdefault(normalize_url(record["source"]["url"]), corpus.where(record))
    return found


def records_by_address(corpus: Corpus) -> dict[str, Record]:
    found: dict[str, Record] = {}
    for record in corpus.instruments + corpus.holdings:
        found.setdefault(normalize_url(record["url"]), record)
    return found


def where(source: Any) -> str:
    label = source.get("id", "?") if isinstance(source, dict) else "?"
    return f"sources.yaml#{label}"


class Validator:
    def __init__(self, corpus: Corpus, manifest: Manifest, schema_dir: Path | None = None) -> None:
        self.corpus = corpus
        self.manifest = manifest
        self.schema_dir = schema_dir or corpus.root / "schema"
        self.findings: list[Finding] = []

    def add(self, rule: str, location: str, message: str) -> None:
        self.findings.append(Finding(rule, location, message))

    def run(self) -> list[Finding]:
        self._schema()
        if self.findings:
            return self.findings
        self._ids()
        self._licences()
        self._coverage()
        self._hosts()
        return self.findings

    def _schema(self) -> None:
        registry = fsi_corpus._schema_registry(self.schema_dir)
        validator = jsonschema.Draft202012Validator(
            registry.contents(SCHEMA_BASE + "sources.schema.json"), registry=registry
        )
        document = {"licences": self.manifest.licences, "sources": self.manifest.sources}
        for error in sorted(validator.iter_errors(document), key=lambda e: [str(p) for p in e.absolute_path]):
            path = list(error.absolute_path)
            location = "sources.yaml"
            if len(path) >= 2 and path[0] == "sources" and isinstance(path[1], int):
                location = where(self.manifest.sources[path[1]])
            self.add("schema", location, f"{'/'.join(str(p) for p in path) or '(root)'}: {error.message}")

    def _ids(self) -> None:
        counts = Counter(s["id"] for s in self.manifest.sources)
        for source in self.manifest.sources:
            if counts[source["id"]] > 1:
                self.add("duplicate-id", where(source), f"id {source['id']!r} is used {counts[source['id']]} times")
            if source["authority"] not in self.corpus.registry["authorities"]:
                self.add("dangling-ref", where(source), f"unknown authority {source['authority']!r}")

    def _licences(self) -> None:
        for source in self.manifest.sources:
            licence = self.manifest.licences.get(source["licence"])
            ingest = source["disposition"] == "ingest"
            if licence is None:
                self.add("dangling-ref", where(source), f"unknown licence {source['licence']!r}")
                continue
            if ingest and not licence["cleared"]:
                self.add(
                    "licence-not-cleared",
                    where(source),
                    f"{licence['name']} is not cleared for reuse, so the text cannot be ingested; hold it as a pointer",
                )
            if ingest and licence["cleared"] and not licence.get("attribution"):
                self.add("licence-not-cleared", where(source), f"licence {source['licence']!r} has no attribution line")
            if ingest and "fetch" not in source:
                self.add("fetch-missing", where(source), "an ingested source must say how its text is fetched")
            if not ingest and "fetch" in source:
                self.add("pointer-fetches", where(source), "a pointer holds no text, so it must not name a fetch")
            if not ingest and not source.get("reason"):
                self.add("pointer-without-reason", where(source), "a pointer must say why the text is not held")

    def _coverage(self) -> None:
        cited = cited_addresses(self.corpus)
        claimed: dict[str, Record] = {}
        for source in self.manifest.sources:
            for url in source["cites"]:
                key = normalize_url(url)
                if key not in cited:
                    self.add("unknown-address", where(source), f"{url} is not an address the corpus cites")
                elif key in claimed:
                    self.add("address-claimed-twice", where(source), f"{url} is already answered by {where(claimed[key])}")
                else:
                    claimed[key] = source
        for key, location in sorted(cited.items()):
            if key not in claimed:
                self.add("uncovered-address", location, f"{key} has no entry in sources.yaml")

    def _hosts(self) -> None:
        authorities = self.corpus.registry["authorities"]
        jurisdictions = self.corpus.registry["jurisdictions"]
        for source in self.manifest.sources:
            fetch = source.get("fetch")
            authority = authorities.get(source["authority"])
            if fetch is None or authority is None:
                continue
            if "url" not in fetch:
                continue
            allowed = list(authority["hosts"]) + list(jurisdictions[authority["jurisdiction"]]["publisher_hosts"])
            host = fsi_corpus._host(fetch["url"])
            if not fsi_corpus._host_allowed(host, allowed):
                self.add(
                    "fetch-off-host",
                    where(source),
                    f"{host} is neither a {authority['name']} host nor an official publisher for it",
                )


def validate(root: Path = fsi_corpus.DEFAULT_ROOT) -> tuple[Corpus, Manifest, list[Finding]]:
    corpus = fsi_corpus.load(root)
    manifest = load(root)
    return corpus, manifest, Validator(corpus, manifest).run()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the FSI source manifest against the corpus.")
    parser.add_argument("--root", type=Path, default=fsi_corpus.DEFAULT_ROOT)
    args = parser.parse_args(argv)
    _, manifest, findings = validate(args.root)
    for finding in findings:
        sys.stdout.write(f"{finding}\n")
    counts = Counter(s["disposition"] for s in manifest.sources if isinstance(s, dict))
    sys.stdout.write(
        f"fsi sources {'OK' if not findings else 'FAILED'}: {len(manifest.sources)} sources, "
        f"{counts.get('ingest', 0)} ingested, {counts.get('pointer', 0)} held as pointers\n"
    )
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
