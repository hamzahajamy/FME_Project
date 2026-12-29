"""Golden-data and edge-case tests for the portable ETL."""
from collections import Counter
import json
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point

from store_etl.cli import main
from store_etl.pipeline import BBOX, InputError, first_failure, load_business, run_pipeline, verify_reference
from store_etl.reporting import export_result

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
REFERENCE = ROOT / "output_reference" / "stores_rejected.csv"
EXPECTED_COUNTS = {"R1": 2, "R2": 3, "R3": 2, "R4": 1, "R5": 4, "R6": 3, "R7": 5}


@pytest.fixture(scope="module")
def result():
    return run_pipeline(DATA)


def test_original_fixture_and_reference(result):
    assert result.metrics["source_records"] == {"stores_de.geojson": 101, "stores_ro.csv": 60, "store_attributes.csv": 161}
    assert (result.metrics["logical_records"], len(result.valid), len(result.rejected)) == (164, 144, 20)
    assert result.metrics["rejected_by_rule"] == EXPECTED_COUNTS
    assert result.metrics["valid_share_percent"] == 87.8
    verify_reference(result, REFERENCE)
    assert sum(result.quality_summary["count"]) == 164


def test_record_conservation_and_duplicate_provenance(result):
    ids = list(result.valid.record_id) + list(result.rejected.record_id)
    assert len(set(ids)) == len(ids) == 164
    assert result.valid.store_id.is_unique
    dup = result.rejected[result.rejected.store_id == "DE-0042"]
    assert list(dup.rule) == ["R3", "R3"]
    assert dup.location_record.nunique() == 2
    assert dup.business_record.nunique() == 1
    assert not result.rejected[result.rejected.rule == "R2"].business_record.isna().any()


def test_geometries_postcodes_and_standardised_status(result):
    valid = result.valid
    assert valid.crs.to_epsg() == 4326
    assert set(valid.geom_type) == {"Point"}
    assert valid.geometry.is_valid.all()
    assert valid[valid.country == "DE"].postcode.str.fullmatch(r"[0-9]{5}").all()
    assert valid[valid.country == "RO"].postcode.str.fullmatch(r"[0-9]{6}").all()
    assert valid[valid.country == "DE"].postcode.str.startswith("0").any()
    assert valid[valid.country == "RO"].postcode.str.startswith("0").any()
    statuses = valid.set_index("store_id").status
    assert statuses["DE-0003"] == statuses["DE-0019"] == statuses["RO-0005"] == "open"
    assert statuses["RO-0012"] == "closed"
    for country, (x0, y0, x1, y1) in BBOX.items():
        rows = valid[valid.country == country]
        assert rows.lon.between(x0, x1).all() and rows.lat.between(y0, y1).all()
    assert (valid.sales_area_m2 > 0).all()


BASE_ROW = {"_merge": "both", "store_id": "DE-0001", "country": "DE", "location_country": "DE",
            "geometry": Point(9.73, 52.38), "store_name": "Test", "postcode": "01234", "status": "open",
            "opening_date": "2020-02-29", "sales_area_m2": "100"}


@pytest.mark.parametrize("change,dups,expected", [
    ({}, set(), None),
    ({"_merge": "left_only", "geometry": None}, {"DE-0001"}, "R1"),
    ({"_merge": "right_only"}, set(), "R2"),
    ({"geometry": None}, {"DE-0001"}, "R3"),
    ({"geometry": None}, set(), "R4"),
    ({"geometry": Point(52.38, 9.73), "status": ""}, set(), "R5"),
    ({"country": "RO"}, set(), "R5"),
    ({"status": "  "}, set(), "R6"),
    ({"store_name": ""}, set(), "R6"),
    ({"status": "unknown"}, set(), "R7"),
    ({"sales_area_m2": "NaN"}, set(), "R7"),
    ({"sales_area_m2": "inf"}, set(), "R7"),
    ({"sales_area_m2": "0"}, set(), "R7"),
    ({"opening_date": "2021-02-29"}, set(), "R7"),
    ({"opening_date": "2021-2-03"}, set(), "R7"),
    ({"postcode": "1234"}, set(), "R7"),
])
def test_first_failure_precedence_and_edge_cases(change, dups, expected):
    verdict = first_failure(BASE_ROW | change, dups)
    assert (verdict[0] if verdict else None) == expected


def test_duplicate_business_ids_fail_before_join(tmp_path):
    df = pd.read_csv(DATA / "store_attributes.csv", dtype=str, keep_default_na=False)
    pd.concat([df, df.iloc[:1]]).to_csv(tmp_path / "store_attributes.csv", index=False)
    with pytest.raises(InputError, match="duplicate business IDs"):
        load_business(tmp_path)


def test_reference_mismatch_is_not_silently_accepted(result, tmp_path):
    bad = pd.read_csv(REFERENCE, dtype=str).iloc[:-1]
    path = tmp_path / "bad.csv"; bad.to_csv(path, index=False)
    with pytest.raises(InputError, match="Reference mismatch"):
        verify_reference(result, path)


def test_exports_roundtrip_and_repeatability(result, tmp_path):
    out = tmp_path / "output"
    export_result(result, out)
    assert {p.name for p in out.iterdir()} == {"stores_valid.gpkg", "stores_rejected.csv", "quality_summary.csv", "summary.json", "quality_report.png"}
    gpkg = gpd.read_file(out / "stores_valid.gpkg", layer="stores_valid")
    assert len(gpkg) == 144 and gpkg.crs.to_epsg() == 4326
    assert gpkg.set_index("store_id").postcode.to_dict() == result.valid.set_index("store_id").postcode.to_dict()
    reject = pd.read_csv(out / "stores_rejected.csv", dtype=str, keep_default_na=False)
    assert len(reject) == 20
    assert Counter(reject.rule) == EXPECTED_COUNTS
    assert json.loads((out / "summary.json").read_text()) == result.metrics
    assert (out / "quality_report.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    export_result(result, out)
    assert len(gpd.read_file(out / "stores_valid.gpkg")) == 144


def test_cli_rejects_bad_reference_without_writing(tmp_path):
    ref = tmp_path / "bad.csv"
    ref.write_text("store_id,rule,reject_reason\n", encoding="utf-8")
    out = tmp_path / "out"
    assert main(["--data-dir", str(DATA), "--output-dir", str(out), "--verify-reference", str(ref)]) == 1
    assert not out.exists()


def test_empty_input_produces_empty_outputs(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "stores_de.geojson").write_text('{"type":"FeatureCollection","features":[]}')
    (data / "stores_ro.csv").write_text("store_code,store_name,postal_code,city,x,y\n")
    (data / "store_attributes.csv").write_text("store_id,country,status,opening_date,sales_area_m2,store_format\n")
    empty = run_pipeline(data)
    assert empty.metrics["logical_records"] == 0
    assert empty.metrics["valid_share_percent"] == 0.0
    out = tmp_path / "out"; export_result(empty, out)
    gpkg = gpd.read_file(out / "stores_valid.gpkg")
    assert len(gpkg) == 0 and gpkg.crs.to_epsg() == 4326


def test_missing_required_csv_field_is_reported(tmp_path):
    (tmp_path / "store_attributes.csv").write_text("store_id,country\nDE-0001,DE\n")
    with pytest.raises(InputError, match="missing fields"):
        load_business(tmp_path)
