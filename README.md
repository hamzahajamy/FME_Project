# Store Master Data ETL | Germany & Romania

A complete, reproducible geospatial data-quality pipeline for a fictional retail expansion team. It harmonises German and Romanian store locations, joins their business attributes, validates records against seven business rules, and exports GIS-ready data plus traceable rejects.

**Verified Python/GeoPandas implementation:** 164 logical records → 144 valid + 20 rejected (87.8% valid). Every seeded rejection matches the independent reference, including both copies of a duplicate ID.

> All source data is synthetic: company, store identities, postcodes and coordinates are fictional. The project began as an FME Form learning exercise. The original, unfinished `.fmw` workspace is retained; the completed pipeline and results below are Python, not a verified FME execution.

![Data quality report: 164 logical records, 144 valid, 20 rejected, with rejects per rule and point distributions](output_demo/quality_report.png)

## Business scenario

The expansion department needs one reliable store master dataset for analysis across two countries. Geography and business tables must agree, invalid data must be reported to data owners instead of silently discarded, and the same process must run on future datasets.

This demonstrates **Geo-ETL, schema harmonisation, CRS transformation, join integrity, data governance, automated QA/QC and GIS data delivery**.

## Reproduce the result

No commercial GIS or FME license is required. Python 3.10+; use a virtual environment. The committed demo was generated with Python 3.12.

```bash
# From the repository root
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell (instead): .venv\Scripts\Activate.ps1
python -m pip install -e '.[test]'

# Run and compare the reject multiset to the original known-answer file
python -m store_etl --data-dir data --output-dir output --verify-reference output_reference/stores_rejected.csv
python -m pytest -q
```

Expected CLI output:

```text
Logical records: 164 | valid: 144 | rejected: 20 | valid share: 87.8%
Reference check: PASS (reject IDs, rules, reasons and multiplicity match)
```

Pass alternate `--data-dir` and `--output-dir` paths for new data with the same input schema. Omit `--verify-reference` when processing a different dataset. The optional `requirements-tested.txt` records the dependency versions used in the verified Linux/Python 3.12 run.

## Workflow

```mermaid
flowchart TD
  A[German GeoJSON<br/>EPSG:4326] --> D[Harmonise location schema]
  B[Romanian CSV<br/>EPSG:3844] --> C[Create points and reproject to WGS84]
  C --> D
  E[Business attributes CSV] --> F[Trim and normalise status<br/>Check business ID uniqueness]
  D --> G[Outer join on store ID]
  F --> G
  G -->|Missing counterpart| R[Reject R1 / R2]
  G -->|Matched| H[Duplicate, geometry, country, mandatory and value checks]
  H -->|First failure| S[Reject R3 to R7]
  H -->|Pass| V[Valid stores GeoPackage]
  R --> J[Reject CSV with provenance]
  S --> J
  V --> K[Quality summary and report]
  J --> K
```

### Input contracts

| File | Records | Transformations |
|---|---:|---|
| `data/stores_de.geojson` | 101 | WGS84; German field names and text postcodes |
| `data/stores_ro.csv` | 60 | EPSG:3844 (Stereo 70) → EPSG:4326; zero-pad store IDs; preserve postcode strings |
| `data/store_attributes.csv` | 161 | Standardise status; join on `store_id` |

**Record accounting:** 322 physical input rows are joined into 164 logical records (161 location records + 3 business-only records). Every logical record receives a stable input-based record identifier and goes to exactly one output. The outer join is explicitly many-to-one: duplicate business IDs or missing join IDs stop the run with a structural error instead of multiplying records. Duplicate matched location IDs are rejected by R3.

## Validation rules & verified results

Each rejected record is assigned its **first** failing rule, with a specific German-language reason for correction at source.

| Rule | Check | Count rejected |
|---|---|---:|
| R1 | Location without business data | 2 |
| R2 | Business data without location | 3 |
| R3 | Both matched locations sharing a store ID | 2 |
| R4 | Missing or unusable point geometry | 1 |
| R5 | Country/coordinate plausibility (bounding box) | 4 |
| R6 | Mandatory fields are empty | 3 |
| R7 | Status domain, positive finite sales area, real ISO date, country-specific postcode format | 5 |
| **Total** | | **20** |

| Output | Count |
|---|---:|
| Germany: valid stores | 89 |
| Romania: valid stores | 55 |
| All valid | **144** |
| Rejects | **20** |
| Valid share | **87.8%** |

The known-answer file is [`docs/known_errors.md`](docs/known_errors.md). Verification compares the **entire multiset** of `store_id`, `rule` and `reject_reason` against the pre-existing [`output_reference/stores_rejected.csv`](output_reference/stores_rejected.csv), not only the total. The checks exercise CRS, leading zeros, status normalisation, duplicate provenance, first-failure precedence, strict calendar dates, numerical validity, schema errors, empty input, exported GeoPackage round-tripping and repeat runs.

## Outputs

Browse a real, locally generated run in [`output_demo/`](output_demo/). The CLI writes these same five files to `output/` by default.

| File | Description |
|---|---|
| [`stores_valid.gpkg`](output_demo/stores_valid.gpkg) | Point layer `stores_valid`, WGS84, 144 unique stores; open in QGIS, ArcGIS Pro or FME |
| [`stores_rejected.csv`](output_demo/stores_rejected.csv) | Rejected IDs, first failing rule, German reason, raw status and location/business source records |
| [`quality_summary.csv`](output_demo/quality_summary.csv) | Valid + rejected records by rule and reason, counts and percentages |
| [`summary.json`](output_demo/summary.json) | Machine-readable counts by source, rule and country for monitoring or dashboards |
| [`quality_report.png`](output_demo/quality_report.png) | Human-readable visual report with counts and coordinate plots |

## Engineering choices & scope

- **Reject both duplicates** rather than silently choose a location. The distinct `record_id` values and source record numbers make both rows identifiable.
- **Preserve text identifiers and leading postcode zeros.** A postcode is not a number.
- **Separate data defects from structural errors.** Missing input columns or ambiguous business IDs stop the run; rejectable record defects are routed to the reject report.
- **No silent fixes.** Normalise status case and whitespace; do not repair impossible dates or replace missing attributes with guessed values.
- **First failure only** keeps reject reports actionable. All-rule diagnostics could be added later.
- **Bounding boxes are approximate, not country polygons.** They catch the seeded coordinate errors, but not every wrong-country point. A production extension should use authoritative administrative boundaries.
- **WGS84 for exchange, not metric distance/area.** Use an appropriate projected CRS for analysis requiring metres.
- **Small-batch design.** Data is processed in memory. Large production feeds would benefit from streaming or a database-backed implementation, stronger schema contracts and transaction-managed output publication.
- GeoPackage, CSV and report files are generated in a staging folder before replacement. Repeated runs replace the outputs; this is not a multi-file transactional datastore.

## Project structure

```text
data/                  Synthetic source files (unchanged)
src/store_etl/         Importable ETL, exports, visual report and CLI
tests/                 Automated regression and edge-case tests
output_demo/           Verified Python example run
output_reference/      Original independent reference results (unchanged)
tools/                 Original generator and reference script (unchanged)
docs/                  Original FME build guide and known errors
store_master_data_etl.fmw  Original FME prototype (incomplete, preserved)
pyproject.toml         Installation and test configuration
```

### FME prototype status

The FME workspace covers data loading, CRS conversion, schema standardisation and joining, but the committed original does not implement all validation/writer stages. Its original `.fmw`, build guide and reference outputs are preserved for use if an FME license becomes available. The tested implementation in this repository is the open-source Python pipeline. No FME execution or certification is claimed.
