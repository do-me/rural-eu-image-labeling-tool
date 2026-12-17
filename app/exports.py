"""JSON, Apache Parquet, and NDJSON audit-log exporters."""

from __future__ import annotations

import io
import json
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from app.analytics import fetch_all_annotations, fetch_all_events
from app.db import Database, utc_now_iso

PARQUET_SCHEMA = pa.schema(
    [
        ("campaign_id", pa.string()),
        ("campaign_name", pa.string()),
        ("session_id", pa.string()),
        ("attempt_no", pa.int32()),
        ("labeler_name", pa.string()),
        ("image_id", pa.string()),
        ("blind_id", pa.string()),
        ("original_filename", pa.string()),
        ("image_seq", pa.int32()),
        ("batch", pa.int32()),
        ("status", pa.string()),
        ("stage0_usability", pa.string()),
        ("stage0_viewpoint", pa.string()),
        ("layer1_codes", pa.string()),
        ("layer1_code_count", pa.int32()),
        ("labels_json", pa.string()),
        ("dominant_code", pa.string()),
        ("flagged_uncertain", pa.bool_()),
        ("unmapped_feature", pa.bool_()),
        ("historic_or_archival_photo", pa.bool_()),
        ("notes", pa.string()),
        ("elapsed_ms", pa.int64()),
        ("revision", pa.int32()),
        ("created_at", pa.string()),
        ("updated_at", pa.string()),
    ]
)


def build_json_export_bytes(db: Database, campaign_id: str | None = None) -> bytes:
    campaigns = db.list_campaigns(active_only=False)
    if campaign_id:
        campaigns = [c for c in campaigns if c["id"] == campaign_id]
    annotations = fetch_all_annotations(db, campaign_id=campaign_id)
    event_count = db.count_events(campaign_id=campaign_id)
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "exported_at": utc_now_iso(),
        "campaign_filter": campaign_id,
        "campaigns": campaigns,
        "annotation_count": len(annotations),
        "event_count": event_count,
        "annotations": annotations,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def build_parquet_export_bytes(db: Database, campaign_id: str | None = None) -> bytes:
    rows = fetch_all_annotations(db, campaign_id=campaign_id)
    columns: dict[str, list[Any]] = {field.name: [] for field in PARQUET_SCHEMA}
    for r in rows:
        labels_dict = r.get("labels") or {}
        sorted_codes = sorted(labels_dict.keys())
        columns["campaign_id"].append(str(r["campaign_id"]))
        columns["campaign_name"].append(str(r.get("campaign_name", "")))
        columns["session_id"].append(str(r["session_id"]))
        columns["attempt_no"].append(int(r["attempt_no"]))
        columns["labeler_name"].append(str(r["labeler_name"]))
        columns["image_id"].append(str(r["image_id"]))
        columns["blind_id"].append(str(r["blind_id"]))
        columns["original_filename"].append(str(r.get("original_filename", "")))
        columns["image_seq"].append(int(r.get("image_seq", 0)))
        columns["batch"].append(int(r["batch"]))
        columns["status"].append(str(r.get("status", "submitted")))
        columns["stage0_usability"].append(str(r["stage0_usability"]))
        columns["stage0_viewpoint"].append(r["stage0_viewpoint"])
        columns["layer1_codes"].append("|".join(sorted_codes))
        columns["layer1_code_count"].append(len(sorted_codes))
        columns["labels_json"].append(
            json.dumps(labels_dict, ensure_ascii=False, sort_keys=True)
        )
        columns["dominant_code"].append(r["dominant_code"])
        columns["flagged_uncertain"].append(bool(r["flagged_uncertain"]))
        columns["unmapped_feature"].append(bool(r.get("unmapped_feature", False)))
        columns["historic_or_archival_photo"].append(
            bool(r.get("historic_or_archival_photo", False))
        )
        columns["notes"].append(str(r.get("notes", "")))
        columns["elapsed_ms"].append(int(r.get("elapsed_ms", 0)))
        columns["revision"].append(int(r.get("revision", 1)))
        columns["created_at"].append(str(r["created_at"]))
        columns["updated_at"].append(str(r["updated_at"]))

    table = pa.Table.from_pydict(columns, schema=PARQUET_SCHEMA)
    buf = io.BytesIO()
    pq.write_table(table, buf, compression="zstd")
    return buf.getvalue()


def build_events_ndjson_bytes(db: Database, campaign_id: str | None = None) -> bytes:
    events = fetch_all_events(db, campaign_id=campaign_id)
    lines = [json.dumps(ev, ensure_ascii=False, separators=(",", ":")) for ev in events]
    return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
