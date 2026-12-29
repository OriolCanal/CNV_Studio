import csv
import hashlib
import json
import math
from collections import defaultdict, deque
from pathlib import Path

from app.models import Interval


class GATKAnnotationError(ValueError):
    def __init__(self, message, report=None):
        super().__init__(message)
        self.report = report or {}


def sha256_file(path, chunk_size=1024 * 1024):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def write_interval_list(intervals, dictionary_path, interval_list_path, mapping_path):
    """Write SAM interval_list coordinates and a stable-ID sidecar."""
    intervals = list(intervals)
    if not intervals:
        raise GATKAnnotationError("Cannot write interval list with no intervals")
    output = Path(interval_list_path)
    mapping = Path(mapping_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    headers = []
    with open(dictionary_path, encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("@SQ\t"):
                headers.append(line.rstrip("\r\n"))
    if not headers:
        raise GATKAnnotationError("Sequence dictionary has no @SQ headers")
    with output.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("@HD\tVN:1.6\tSO:coordinate\n")
        for line in headers:
            handle.write(line + "\n")
        with mapping.open("w", encoding="utf-8", newline="") as map_handle:
            writer = csv.writer(map_handle, delimiter="\t", lineterminator="\n")
            writer.writerow(["interval_id", "interval_order", "contig", "start1", "end1"])
            for interval in intervals:
                if interval.start0 < 0 or interval.end0 <= interval.start0:
                    raise GATKAnnotationError(f"Invalid coordinates for {interval.interval_id}")
                start1, end1 = interval.start0 + 1, interval.end0
                handle.write(f"{interval.contig}\t{start1}\t{end1}\t+\t{interval.interval_id}\n")
                writer.writerow([interval.interval_id, interval.interval_order,
                                 interval.contig, start1, end1])
    return {"interval_list_sha256": sha256_file(output), "mapping_sha256": sha256_file(mapping),
            "interval_count": len(intervals)}


def _read_annotation_tsv(path):
    columns = None
    rows = []
    with open(path, encoding="utf-8", newline="") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip() or line.startswith("@"):
                continue
            fields = line.rstrip("\r\n").split("\t")
            if columns is None:
                columns = fields
                continue
            if len(fields) != len(columns):
                raise GATKAnnotationError(
                    f"Annotated TSV row {line_number} has {len(fields)} fields; expected {len(columns)}"
                )
            rows.append(dict(zip(columns, fields, strict=True)))
    if not columns:
        raise GATKAnnotationError("Annotated TSV has no column header")
    required = {"CONTIG", "START", "END", "GC_CONTENT"}
    missing = required - set(columns)
    if missing:
        raise GATKAnnotationError("Annotated TSV is missing required columns: " + ", ".join(sorted(missing)))
    return columns, rows


def _number(value, column, row_number):
    if value in (None, "", "."):
        return None
    try:
        result = float(value)
    except ValueError as exc:
        raise GATKAnnotationError(f"Invalid {column} value at annotated row {row_number}: {value!r}") from exc
    return result if math.isfinite(result) else None


def reconcile_annotated_intervals(intervals, annotation_tsv):
    """Match every tool output coordinate to stable IDs without relying on row order."""
    columns, rows = _read_annotation_tsv(annotation_tsv)
    expected = defaultdict(deque)
    for interval in intervals:
        expected[(interval.contig, interval.start0 + 1, interval.end0)].append(interval)
    reconciled = {}
    duplicate_output_keys = []
    for row_number, row in enumerate(rows, 1):
        try:
            key = (row["CONTIG"], int(row["START"]), int(row["END"]))
        except (ValueError, KeyError) as exc:
            raise GATKAnnotationError(f"Invalid CONTIG/START/END at annotated row {row_number}") from exc
        if not expected.get(key):
            raise GATKAnnotationError(f"Unexpected or duplicate GATK interval at row {row_number}: {key}")
        if len(expected[key]) > 1:
            duplicate_output_keys.append(key)
        interval = expected[key].popleft()
        values = {column: row.get(column) for column in columns}
        reconciled[interval.interval_id] = {
            "gc_content": _number(row.get("GC_CONTENT"), "GC_CONTENT", row_number),
            "mappability": _number(row.get("MAPPABILITY"), "MAPPABILITY", row_number) if "MAPPABILITY" in columns else None,
            "segmental_duplication": _number(row.get("SEGMENTAL_DUPLICATION_CONTENT"), "SEGMENTAL_DUPLICATION_CONTENT", row_number) if "SEGMENTAL_DUPLICATION_CONTENT" in columns else None,
            "raw_row": values,
        }
    missing = [interval.interval_id for bucket in expected.values() for interval in bucket]
    report = {
        "expected_intervals": len(intervals), "output_rows": len(rows),
        "matched_intervals": len(reconciled), "missing_interval_ids": missing[:100],
        "missing_count": len(missing), "duplicate_coordinate_rows": len(duplicate_output_keys),
        "columns": columns,
    }
    if missing or len(rows) != len(intervals):
        raise GATKAnnotationError(
            f"GATK interval reconciliation failed: expected {len(intervals)} rows, got {len(rows)}, missing {len(missing)}",
            report,
        )
    return reconciled, report


def write_merged_tsv(intervals, gatk_values, feature_matches, path, *,
                     mappability_configured=False, segmental_duplication_configured=False):
    columns = ["interval_id", "interval_order", "source_row", "original_contig", "contig",
               "start0", "end0", "name", "extra_columns", "gc_content",
               "mappability", "mappability_status", "segmental_duplication",
               "segmental_duplication_status", "api_annotation_status",
               "primary_annotation_label", "primary_annotation", "feature_matches"]
    from app.services.annotation_policy import select_primary_annotation
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for interval in intervals:
            gatk = gatk_values[interval.id]
            matches = feature_matches.get(interval.id) if feature_matches is not None else None
            primary = select_primary_annotation(matches or []) if matches is not None else None
            writer.writerow({
                "interval_id": interval.interval_id, "interval_order": interval.interval_order,
                "source_row": interval.source_row, "original_contig": interval.original_contig,
                "contig": interval.contig, "start0": interval.start0, "end0": interval.end0,
                "name": interval.name or "", "extra_columns": json.dumps(interval.extra_columns, separators=(",", ":")),
                "gc_content": gatk["gc_content"], "mappability": gatk["mappability"],
                "mappability_status": ("not_available" if not mappability_configured else
                                        "available" if gatk["mappability"] is not None else "missing_from_output"),
                "segmental_duplication": gatk["segmental_duplication"],
                "segmental_duplication_status": ("not_available" if not segmental_duplication_configured else
                                                  "available" if gatk["segmental_duplication"] is not None else "missing_from_output"),
                "api_annotation_status": "complete" if matches is not None else "not_run",
                "primary_annotation_label": primary.label if primary else "not_run",
                "primary_annotation": json.dumps(primary.match, separators=(",", ":")) if primary and primary.match else "",
                "feature_matches": json.dumps(matches, separators=(",", ":")) if matches is not None else "",
            })
    return sha256_file(output)


def track_identity(path, *, read_length=None):
    if not path:
        return None
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_file():
        raise GATKAnnotationError(f"Configured annotation track is not readable: {resolved}")
    return {"path": str(resolved), "sha256": sha256_file(resolved), "read_length": read_length}


def import_gatk_annotation(*, design_version_id, interval_list_path, annotation_tsv_path,
                           gatk_version, nextflow_version, reference_assets,
                           mappability_track=None, mappability_read_length=None,
                           segmental_duplication_track=None, output_manifest=None):
    from datetime import datetime, timezone
    from uuid import uuid4
    from app.extensions import db
    from app.models import GatkAnnotationRun, Interval, IntervalGatkAnnotation, IntervalDesignVersion

    version = db.session.get(IntervalDesignVersion, design_version_id)
    if version is None:
        raise GATKAnnotationError("Interval design version not found")
    if mappability_track and (not isinstance(mappability_read_length, int) or mappability_read_length < 1):
        raise GATKAnnotationError("A positive read length is required when importing a mappability track")
    intervals = list(Interval.query.filter_by(design_version_id=version.id).order_by(Interval.interval_order))
    values, report = reconcile_annotated_intervals(intervals, annotation_tsv_path)
    map_identity = track_identity(mappability_track, read_length=mappability_read_length)
    segdup_identity = track_identity(segmental_duplication_track)
    run = GatkAnnotationRun(
        id=str(uuid4()), design_version_id=version.id, status="IMPORTED",
        gatk_version=gatk_version, nextflow_version=nextflow_version,
        interval_list_uri=str(Path(interval_list_path).resolve()),
        interval_list_sha256=sha256_file(interval_list_path),
        annotation_tsv_uri=str(Path(annotation_tsv_path).resolve()),
        annotation_tsv_sha256=sha256_file(annotation_tsv_path),
        reference_assets=reference_assets, mappability_track=map_identity,
        segmental_duplication_track=segdup_identity,
        reconciliation_report=report, output_manifest=output_manifest or {},
        finished_at=datetime.now(timezone.utc),
    )
    db.session.add(run)
    db.session.flush()
    by_id = {interval.interval_id: interval.id for interval in intervals}
    items = list(values.items())
    for offset in range(0, len(items), 1000):
        db.session.bulk_insert_mappings(IntervalGatkAnnotation, [
            {"id": str(uuid4()), "gatk_run_id": run.id, "interval_id": by_id[stable_id],
             "gc_content": value["gc_content"], "mappability": value["mappability"],
             "segmental_duplication": value["segmental_duplication"], "raw_row": value["raw_row"]}
            for stable_id, value in items[offset:offset + 1000]
        ])
    db.session.commit()
    return run, report


def merge_design_annotations(*, gatk_run_id, output_path, api_run_id=None):
    from datetime import datetime, timezone
    from app.extensions import db
    from app.models import AnnotationRun, GatkAnnotationRun, Interval, IntervalFeatureMatch, IntervalGatkAnnotation

    gatk_run = db.session.get(GatkAnnotationRun, gatk_run_id)
    if gatk_run is None or gatk_run.status not in {"IMPORTED", "MERGED"}:
        raise GATKAnnotationError("GATK annotation run is missing or not imported")
    intervals = list(Interval.query.filter_by(design_version_id=gatk_run.design_version_id)
                     .order_by(Interval.interval_order))
    gatk_rows = IntervalGatkAnnotation.query.filter_by(gatk_run_id=gatk_run.id).all()
    gatk_values = {row.interval_id: {
        "gc_content": row.gc_content, "mappability": row.mappability,
        "segmental_duplication": row.segmental_duplication,
    } for row in gatk_rows}
    if len(gatk_values) != len(intervals):
        raise GATKAnnotationError("Stored GATK annotations do not cover the full design version")
    feature_matches = None
    if api_run_id:
        api_run = db.session.get(AnnotationRun, api_run_id)
        if api_run is None or api_run.design_version_id != gatk_run.design_version_id:
            raise GATKAnnotationError("GenomeCoordsAPI run does not belong to this design version")
        if api_run.status != "SUCCEEDED" or api_run.completed_intervals != api_run.total_intervals:
            raise GATKAnnotationError("GenomeCoordsAPI annotation is incomplete; merge it only after successful completion")
        feature_matches = defaultdict(list)
        matches = IntervalFeatureMatch.query.filter_by(annotation_run_id=api_run.id).all()
        for match in matches:
            feature_matches[match.interval_id].append(match.raw_match)
    checksum = write_merged_tsv(
        intervals, gatk_values, feature_matches, output_path,
        mappability_configured=gatk_run.mappability_track is not None,
        segmental_duplication_configured=gatk_run.segmental_duplication_track is not None,
    )
    gatk_run.merged_tsv_uri = str(Path(output_path).resolve())
    gatk_run.merged_tsv_sha256 = checksum
    gatk_run.status = "MERGED"
    gatk_run.output_manifest = {
        **(gatk_run.output_manifest or {}),
        "merged_tsv": {"path": gatk_run.merged_tsv_uri, "sha256": checksum},
        "api_run_id": api_run_id,
    }
    gatk_run.finished_at = datetime.now(timezone.utc)
    db.session.commit()
    return gatk_run
