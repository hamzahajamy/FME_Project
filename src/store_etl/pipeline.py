"""Load, harmonise, join and validate synthetic store master data.

The seven rules and their first-failure ordering match the FME exercise. Each
location produces one logical record; each unmatched business row adds one.
Input IDs are mandatory and business IDs must be unique (a structural contract,
checked before joining to avoid accidental many-to-many row multiplication).
"""
from collections import Counter
from dataclasses import dataclass
from datetime import date
import json
import math
from pathlib import Path
import re

import geopandas as gpd
import pandas as pd
from pyproj import Transformer
from shapely.geometry import Point

TARGET_CRS = "EPSG:4326"
BBOX = {"DE": (5.87, 47.27, 15.04, 55.06), "RO": (20.26, 43.62, 29.71, 48.27)}
POSTCODE = {"DE": r"[0-9]{5}", "RO": r"[0-9]{6}"}
STATUS_DOMAIN = {"open", "closed", "planned"}
MANDATORY = ("store_name", "postcode", "status", "opening_date", "sales_area_m2")
REASONS = {
    "R1": "Standort ohne Geschäftsdaten (keine Zeile in store_attributes.csv)",
    "R2": "Geschäftsdaten ohne Standort (keine Geometrie in den Standortdateien)",
    "R3": "Doppelte Filial-ID – Datensatz nicht eindeutig",
    "R4": "Geometrie fehlt",
    "R5": "Koordinaten außerhalb des Landes (vertauscht, 0/0 oder falsches Koordinatensystem)",
    "R6": "Pflichtfeld fehlt (Name, PLZ, Status, Eröffnungsdatum oder Verkaufsfläche)",
    "R7_status": "Status nicht im Wertebereich (open, closed, planned)",
    "R7_area": "Verkaufsfläche muss größer als 0 sein",
    "R7_date": "Eröffnungsdatum ungültig",
    "R7_postcode": "PLZ-Format falsch (DE: 5 Ziffern, RO: 6 Ziffern)",
}
LOCATION_COLUMNS = ["record_id", "store_id", "store_name", "postcode", "city", "location_country", "location_source", "location_record", "geometry"]
BUSINESS_COLUMNS = ["store_id", "country", "status", "opening_date", "sales_area_m2", "store_format"]
VALID_COLUMNS = ["record_id", "store_id", "country", "store_name", "postcode", "city", "status", "opening_date", "sales_area_m2", "store_format", "location_source", "location_record", "business_record", "lon", "lat", "geometry"]
REJECT_COLUMNS = ["record_id", "store_id", "rule", "reject_reason", "country", "location_source", "location_record", "business_record", "store_name", "postcode", "status_raw", "opening_date", "sales_area_m2", "lon", "lat"]


class InputError(ValueError):
    """An input violates a structural contract; no outputs should be published."""


@dataclass
class Result:
    valid: gpd.GeoDataFrame
    rejected: pd.DataFrame
    quality_summary: pd.DataFrame
    metrics: dict


def clean(value):
    """Preserve strings (including postcode zeroes), treating missing as empty."""
    return "" if value is None or pd.isna(value) else str(value).strip()


def as_float(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def point(x, y):
    x, y = as_float(x), as_float(y)
    return Point(x, y) if x is not None and y is not None else None


def require_columns(frame, columns, name):
    missing = set(columns) - set(frame.columns)
    if missing:
        raise InputError(f"{name}: missing fields {', '.join(sorted(missing))}")


def read_csv(path, columns):
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    require_columns(df, columns, path.name)
    return df


def require_id(value, description):
    value = clean(value)
    if not value:
        raise InputError(f"Missing store ID: {description}")
    return value


def load_locations(data_dir):
    locations = []
    de_path = data_dir / "stores_de.geojson"
    document = json.loads(de_path.read_text(encoding="utf-8"))
    if document.get("type") != "FeatureCollection" or not isinstance(document.get("features"), list):
        raise InputError(f"{de_path.name}: expected a GeoJSON FeatureCollection")
    # GeoJSON input is assumed to follow RFC 7946 (WGS84 lon/lat).
    for i, feature in enumerate(document["features"], 1):
        props = feature.get("properties") or {}
        geo = feature.get("geometry") or {}
        coords = geo.get("coordinates", [])
        geom = point(*coords[:2]) if geo.get("type") == "Point" and isinstance(coords, list) and len(coords) >= 2 else None
        locations.append(dict(record_id=f"DE:{i:04d}", store_id=require_id(props.get("filial_nr"), f"{de_path.name} feature {i}"),
                              store_name=clean(props.get("filialname")), postcode=clean(props.get("plz")), city=clean(props.get("ort")),
                              location_country="DE", location_source=de_path.name, location_record=i, geometry=geom))
    ro_path = data_dir / "stores_ro.csv"
    ro = read_csv(ro_path, ["store_code", "store_name", "postal_code", "city", "x", "y"])
    to_wgs84 = Transformer.from_crs("EPSG:3844", TARGET_CRS, always_xy=True)
    for i, row in enumerate(ro.to_dict("records"), 2):
        store_code = require_id(row["store_code"], f"{ro_path.name} row {i}")
        if not re.fullmatch(r"[0-9]{1,4}", store_code):
            raise InputError(f"{ro_path.name} row {i}: expected a 1–4 digit store_code")
        raw = point(row["x"], row["y"])
        geom = point(*to_wgs84.transform(raw.x, raw.y)) if raw is not None else None
        locations.append(dict(record_id=f"RO:{i-1:04d}", store_id=f"RO-{store_code.zfill(4)}", store_name=clean(row["store_name"]),
                              postcode=clean(row["postal_code"]), city=clean(row["city"]), location_country="RO", location_source=ro_path.name,
                              location_record=i, geometry=geom))
    frame = gpd.GeoDataFrame(locations, columns=LOCATION_COLUMNS, geometry="geometry", crs=TARGET_CRS)
    frame["store_id"] = frame["store_id"].astype("string")
    return frame, len(document["features"]), len(ro)


def load_business(data_dir):
    path = data_dir / "store_attributes.csv"
    frame = read_csv(path, BUSINESS_COLUMNS)[BUSINESS_COLUMNS].copy()
    frame["business_record"] = range(2, len(frame) + 2)
    frame["store_id"] = pd.Series([require_id(v, f"{path.name} row {i}") for v, i in zip(frame.store_id, frame.business_record)], index=frame.index, dtype="string")
    duplicates = frame.loc[frame.store_id.duplicated(keep=False), "store_id"].unique()
    if len(duplicates):
        raise InputError(f"{path.name}: duplicate business IDs (join would multiply records): {', '.join(sorted(duplicates))}")
    frame["status_raw"] = frame["status"]
    for col in BUSINESS_COLUMNS[1:]:
        frame[col] = frame[col].map(clean)
    frame["status"] = frame["status"].str.lower()
    return frame


def coordinates(geom):
    if isinstance(geom, Point) and not geom.is_empty:
        return geom.x, geom.y
    return None, None


def first_failure(row, duplicate_ids):
    """Return the first rule and a German fix-oriented reason, or None."""
    # R1 and R2 precede location ID duplicate checks to match the FME design.
    if row["_merge"] == "left_only":
        return "R1", REASONS["R1"]
    if row["_merge"] == "right_only":
        return "R2", REASONS["R2"]
    if row["store_id"] in duplicate_ids:
        return "R3", REASONS["R3"]
    lon, lat = coordinates(row.get("geometry"))
    if lon is None or lat is None:
        return "R4", REASONS["R4"]
    country = clean(row.get("country"))
    bbox = BBOX.get(country)
    if not bbox or country != row.get("location_country") or not (bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]):
        return "R5", REASONS["R5"]
    if any(not clean(row.get(field)) for field in MANDATORY):
        return "R6", REASONS["R6"]
    if clean(row["status"]) not in STATUS_DOMAIN:
        return "R7", REASONS["R7_status"]
    area = as_float(row["sales_area_m2"])
    if area is None or area <= 0:
        return "R7", REASONS["R7_area"]
    opening = clean(row["opening_date"])
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", opening):
            raise ValueError("not an ISO calendar date")
        date.fromisoformat(opening)
    except ValueError:
        return "R7", REASONS["R7_date"]
    if not re.fullmatch(POSTCODE[country], clean(row["postcode"])):
        return "R7", REASONS["R7_postcode"]
    return None


def run_pipeline(data_dir):
    """Perform a loss-checked, one-pass first-failure ETL."""
    data_dir = Path(data_dir)
    loc, n_de, n_ro = load_locations(data_dir)
    business = load_business(data_dir)
    # Each location is retained exactly once. Attribute-only rows add one.
    merged = loc.merge(business, how="outer", on="store_id", indicator=True, validate="many_to_one")
    matched = merged.loc[merged["_merge"] == "both", "store_id"]
    duplicate_ids = set(matched[matched.duplicated(keep=False)])
    valid_rows, rejected_rows = [], []
    for row in merged.to_dict("records"):
        if row["_merge"] == "right_only":
            row["record_id"] = f"ATTR:{int(row['business_record'])-1:04d}"
        lon, lat = coordinates(row.get("geometry"))
        details = dict(record_id=row["record_id"], store_id=row["store_id"], country=clean(row.get("country")) or clean(row.get("location_country")),
                       store_name=clean(row.get("store_name")), postcode=clean(row.get("postcode")), location_source=clean(row.get("location_source")),
                       location_record=row.get("location_record"), business_record=row.get("business_record"),
                       opening_date=clean(row.get("opening_date")), sales_area_m2=clean(row.get("sales_area_m2")), lon=lon, lat=lat)
        failure = first_failure(row, duplicate_ids)
        if failure is not None:
            rejected_rows.append(dict(**details, rule=failure[0], reject_reason=failure[1], status_raw="" if pd.isna(row.get("status_raw")) else row["status_raw"]))
        else:
            details["sales_area_m2"] = float(details["sales_area_m2"])
            valid_rows.append(dict(**details, city=clean(row.get("city")), status=clean(row.get("status")), store_format=clean(row.get("store_format")), geometry=row["geometry"]))
    valid = gpd.GeoDataFrame(valid_rows, columns=VALID_COLUMNS, crs=TARGET_CRS, geometry="geometry").sort_values("store_id").reset_index(drop=True)
    rejected = pd.DataFrame(rejected_rows, columns=REJECT_COLUMNS).sort_values(["rule", "store_id", "record_id"]).reset_index(drop=True)
    for frame in (valid, rejected):
        for col in ("location_record", "business_record"):
            frame[col] = frame[col].astype("Int64")
    valid["sales_area_m2"] = valid["sales_area_m2"].astype(float)
    expected_total = len(loc) + int((merged["_merge"] == "right_only").sum())
    record_ids = list(valid.record_id) + list(rejected.record_id)
    if len(record_ids) != expected_total or len(set(record_ids)) != expected_total:
        raise RuntimeError("Record conservation failed: logical records were silently lost or duplicated")
    if valid.store_id.duplicated().any():
        raise RuntimeError("Valid store IDs are not unique")
    counts = Counter(zip(rejected.rule, rejected.reject_reason))
    summary_rows = [("OK", "gültig", len(valid))] + [(rule, reason, n) for (rule, reason), n in sorted(counts.items())]
    summary = pd.DataFrame(summary_rows, columns=["rule", "reject_reason", "count"])
    summary["share_percent"] = (summary["count"] * 100 / expected_total).round(2) if expected_total else 0.0
    by_rule = {f"R{i}": int((rejected.rule == f"R{i}").sum()) for i in range(1, 8)}
    metrics = {"source_records": {"stores_de.geojson": n_de, "stores_ro.csv": n_ro, "store_attributes.csv": len(business)},
               "logical_records": expected_total, "valid": len(valid), "rejected": len(rejected),
               "valid_share_percent": round(100 * len(valid) / expected_total, 2) if expected_total else 0.0,
               "valid_by_country": {c: int((valid.country == c).sum()) for c in BBOX}, "rejected_by_rule": by_rule,
               "target_crs": TARGET_CRS, "data_is_synthetic": True}
    return Result(valid, rejected, summary, metrics)


def verify_reference(result, path):
    """Check the complete reject multiset, including both copies of a duplicate ID."""
    expected = read_csv(Path(path), ["store_id", "rule", "reject_reason"])
    cols = ["store_id", "rule", "reject_reason"]
    expected_counts = Counter(expected[cols].itertuples(index=False, name=None))
    actual_counts = Counter(result.rejected[cols].itertuples(index=False, name=None))
    if actual_counts != expected_counts:
        raise InputError(f"Reference mismatch: missing={dict(expected_counts-actual_counts)}, unexpected={dict(actual_counts-expected_counts)}")
