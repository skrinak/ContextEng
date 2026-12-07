from __future__ import annotations

import copy
import importlib
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

UTILS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(UTILS))

fsi_corpus = importlib.import_module("fsi_corpus")
fsi_sources = importlib.import_module("fsi_sources")

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "fsi"
BASE = FIXTURES / "base"
CASES = sorted((FIXTURES / "source-cases").glob("*.yaml"))
SCHEMA_DIR = fsi_corpus.DEFAULT_ROOT / "schema"
KNOWN_RULES = {
    "schema", "duplicate-id", "dangling-ref", "licence-not-cleared", "fetch-missing", "pointer-fetches",
    "pointer-without-reason", "unknown-address", "address-claimed-twice", "uncovered-address", "fetch-off-host",
}


def run(manifest: Any) -> list[Any]:
    return fsi_sources.Validator(fsi_corpus.load(BASE), manifest, SCHEMA_DIR).run()


def source(manifest: Any, source_id: str) -> dict[str, Any]:
    return next(s for s in manifest.sources if s["id"] == source_id)


def apply_case(manifest: Any, case: dict[str, Any]) -> None:
    for op in case.get("set") or []:
        record = source(manifest, op["source"])
        for key in op["path"][:-1]:
            record = record[key]
        record[op["path"][-1]] = copy.deepcopy(op["value"])
    for op in case.get("delete") or []:
        record = source(manifest, op["source"])
        for key in op["path"][:-1]:
            record = record[key]
        del record[op["path"][-1]]
    if "delete_source" in case:
        manifest.sources.remove(source(manifest, case["delete_source"]))
    if "delete_licence_key" in case:
        licence, key = case["delete_licence_key"]
        del manifest.licences[licence][key]


def test_base_manifest_is_clean() -> None:
    assert run(fsi_sources.load(BASE)) == []


@pytest.mark.parametrize("case_path", CASES, ids=[p.stem for p in CASES])
def test_each_failure_mode_is_detected(case_path: Path) -> None:
    case = yaml.safe_load(case_path.read_text(encoding="utf-8"))
    manifest = fsi_sources.load(BASE)
    apply_case(manifest, case)
    rules = {finding.rule for finding in run(manifest)}
    assert case["expect"] in rules, f"{case['description']}: expected {case['expect']}, got {sorted(rules)}"


def test_every_rule_has_a_case() -> None:
    expected = {yaml.safe_load(p.read_text(encoding="utf-8"))["expect"] for p in CASES}
    assert expected == KNOWN_RULES


def test_committed_manifest_is_valid() -> None:
    _, _, findings = fsi_sources.validate()
    assert findings == [], "\n".join(str(f) for f in findings)


def test_no_text_under_an_uncleared_licence_is_ingested() -> None:
    manifest = fsi_sources.load()
    for record in manifest.sources:
        if not manifest.licences[record["licence"]]["cleared"]:
            assert record["disposition"] == "pointer", record["id"]
