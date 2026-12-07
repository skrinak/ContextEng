# `specs/fsi/` — the FSI regulatory corpus

The source of record for [`docs/FSIregulation.md`](../../docs/FSIregulation.md) and
[`docs/regulations/`](../../docs/regulations/). Those files are generated from this directory. Edit here,
then run `make fsi-render`.

| Path | Layer | Holds |
|---|---|---|
| `registry.yaml` | — | Jurisdictions, authorities and vendors, and the hosts each may be cited from |
| `instruments/<id>.yaml` | 1 | What the law is: citation, authority, jurisdiction, status and when it was established |
| `obligations/<instrument>.yaml` | 2 | What a firm must evidence: ISO 8601 durations, triggers, and a verbatim quote of the primary source |
| `controls/<id>.yaml` | 3 | How obligations are implemented and proved, with AWS bindings |
| `sources.yaml` | — | Where the text behind each cited address is fetched from, under which licence, and whether it may be held at all. Read by `utils/fsi_fetch.py` to build the knowledge-base corpus |
| `holding.yaml` | — | References carried over from the old link list and not yet migrated. They assert nothing beyond their link |
| `schema/*.schema.json` | — | JSON Schema (2020-12) for each record type |
| `export/corpus.json` | — | **Generated.** Every layer joined, plus coverage. Consumers fetch it by address |

Rules the validator enforces, each backed by a fixture in `utils/tests/fixtures/fsi/cases/`:

- Every number in a retention period or a requirement appears in the quoted source.
- Every instrument carries at least one obligation, and obligations come only from law in force.
- Every cited host belongs to the named authority or to an official publisher in its jurisdiction.
- A record's jurisdiction matches its authority's.
- No two entries share an address.
- Bills and proposals state whether they became law.
- Every cited address is answered by exactly one entry in `sources.yaml`, and an entry cites only addresses the corpus cites.
- Text under a licence that is not cleared is never ingested. It is held as a pointer, and a pointer says why.
- Text is fetched only from the authority's own host or an official publisher in its jurisdiction.
- Every record has a review date at most a year after it was verified. Once that date passes, the build fails.

`high` confidence means the current primary text was read and compared against. Do not raise a record to
`high` without doing that. When adding an instrument, move its entry out of `holding.yaml` in the same
change.

## The knowledge-base corpus

`make fsi-fetch` fetches every source in `sources.yaml` and writes the result to `scratch/fsi-kb/`: the bytes
as fetched under `raw/`, one document per citable section under `normalized/`, and `manifest.json`. The output
is transient and is never committed. Each document opens with its citation, its status, the date of the text
and the licence attribution, and has a `.metadata.json` sidecar in the form Amazon Bedrock knowledge bases
read. Text that is not law in force says so in its first lines.

The build fails if a source cannot be fetched, or if the quote on any obligation is not found verbatim in the
text fetched for its source. That second check is the standing verification of the obligations against live
sources.

A source is held as a pointer, with no text, when its licence is not cleared or its address cannot be
retrieved. To clear one, check its terms, change its licence class or add a cleared one, and give it a `fetch`.
