import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from sqlalchemy import select

from app.extensions import db
from app.models import AnnotationChunk, AnnotationRun, Interval, IntervalFeatureMatch, IntervalDesignVersion
from app.services.coordinates import bed_to_api_interval

FEATURE_TYPES = [
    "gene", "transcript", "exon", "CDS", "five_prime_UTR", "three_prime_UTR",
    "start_codon", "stop_codon",
]


def _chunk_digest(intervals, assembly):
    values = [
        [item.interval_id, item.contig, item.start, item.end, item.assembly]
        for item in (bed_to_api_interval(row, assembly) for row in intervals)
    ]
    payload = json.dumps(values, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def create_annotation_run(*, design_version_id, base_url, contract_version, chunk_size,
                          concurrency, timeout, retries, max_response_bytes):
    version = db.session.get(IntervalDesignVersion, design_version_id)
    if version is None:
        raise ValueError("Interval design version not found")
    if chunk_size < 1 or concurrency < 1:
        raise ValueError("Chunk size and concurrency must be positive")
    run = AnnotationRun(
        design_version_id=version.id, api_base_url=base_url,
        api_contract_version=contract_version or None,
        request_settings={"chunk_size": chunk_size, "concurrency": concurrency,
                          "timeout_seconds": timeout, "retries": retries,
                          "max_response_bytes": max_response_bytes,
                          "feature_types": FEATURE_TYPES, "mane_filter": None},
        total_intervals=version.interval_count, status="QUEUED",
    )
    db.session.add(run)
    db.session.flush()
    statement = (select(Interval).where(Interval.design_version_id == version.id)
                 .order_by(Interval.interval_order).execution_options(yield_per=chunk_size))
    chunk_number = 0
    current = []
    for interval in db.session.scalars(statement):
        current.append(interval)
        if len(current) == chunk_size:
            chunk_number += 1
            db.session.add(AnnotationChunk(
                annotation_run_id=run.id, chunk_number=chunk_number,
                first_interval_order=current[0].interval_order,
                last_interval_order=current[-1].interval_order,
                input_sha256=_chunk_digest(current, version.assembly),
            ))
            current = []
    if current:
        chunk_number += 1
        db.session.add(AnnotationChunk(
            annotation_run_id=run.id, chunk_number=chunk_number,
            first_interval_order=current[0].interval_order,
            last_interval_order=current[-1].interval_order,
            input_sha256=_chunk_digest(current, version.assembly),
        ))
    db.session.commit()
    return run


def _run_chunk(app, run_id, chunk_id, client):
    with app.app_context():
        chunk = db.session.get(AnnotationChunk, chunk_id)
        run = db.session.get(AnnotationRun, run_id)
        version = db.session.get(IntervalDesignVersion, run.design_version_id)
        intervals = list(db.session.scalars(
            select(Interval).where(
                Interval.design_version_id == version.id,
                Interval.interval_order.between(chunk.first_interval_order, chunk.last_interval_order),
            ).order_by(Interval.interval_order)
        ))
        if _chunk_digest(intervals, version.assembly) != chunk.input_sha256:
            raise ValueError(f"Chunk {chunk.chunk_number} input checksum no longer matches")
        chunk.status = "RUNNING"
        chunk.attempts += 1
        chunk.error_summary = None
        db.session.commit()
        api_intervals = [bed_to_api_interval(item, version.assembly) for item in intervals]
        results = client.coordinates_batch(api_intervals)
        if len(results) != len(intervals):
            raise ValueError("Decoded API result count does not match interval count")
        for interval, matches in zip(intervals, results, strict=True):
            if not isinstance(matches, list):
                raise ValueError(f"API result for {interval.interval_id} must be a list of feature matches")
            for match in matches:
                if not isinstance(match, dict):
                    raise ValueError("API codec must normalize feature matches as objects")
                db.session.add(IntervalFeatureMatch(
                    annotation_run_id=run.id, interval_id=interval.id,
                    feature_type=str(match["feature_type"]) if match.get("feature_type") is not None else None,
                    intersection_type=match.get("intersection_type"),
                    gene_id=match.get("gene_id"), gene_name=match.get("gene_name"),
                    transcript_id=match.get("transcript_id"), exon_id=match.get("exon_id"),
                    mane_select=match.get("mane_select"),
                    mane_plus_clinical=match.get("mane_plus_clinical"),
                    overlap_length=match.get("overlap_length"), raw_match=match,
                ))
        chunk.response_payload = results
        chunk.status = "SUCCEEDED"
        db.session.commit()
        _update_progress(run_id)
        return len(intervals)


def run_annotation(app, run_id, client):
    """Process queued/pending chunks concurrently; successful chunks survive restart."""
    with app.app_context():
        run = db.session.get(AnnotationRun, run_id)
        if run is None:
            raise ValueError("Annotation run not found")
        codec_version = getattr(getattr(client, "codec", None), "contract_version", None)
        if run.api_contract_version and run.api_contract_version != codec_version:
            raise ValueError("Configured GenomeCoordsAPI codec version does not match queued run contract version")
        run.status = "RUNNING"
        run.started_at = run.started_at or datetime.now(timezone.utc)
        db.session.commit()
        pending = [chunk.id for chunk in AnnotationChunk.query.filter_by(annotation_run_id=run_id)
                   .filter(AnnotationChunk.status != "SUCCEEDED").order_by(AnnotationChunk.chunk_number).all()]
        concurrency = int(run.request_settings["concurrency"])
    failures = []
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = {pool.submit(_run_chunk, app, run_id, chunk_id, client): chunk_id for chunk_id in pending}
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as exc:
                chunk_id = futures[future]
                with app.app_context():
                    db.session.rollback()
                    chunk = db.session.get(AnnotationChunk, chunk_id)
                    chunk.status = "FAILED"
                    chunk.error_summary = str(exc)[:4000]
                    db.session.commit()
                    _update_progress(run_id)
                failures.append(str(exc))
    with app.app_context():
        run = db.session.get(AnnotationRun, run_id)
        chunks = AnnotationChunk.query.filter_by(annotation_run_id=run_id).all()
        run.completed_intervals = sum(chunk.last_interval_order - chunk.first_interval_order + 1 for chunk in chunks if chunk.status == "SUCCEEDED")
        run.failed_intervals = sum(chunk.last_interval_order - chunk.first_interval_order + 1 for chunk in chunks if chunk.status == "FAILED")
        run.status = "PARTIAL" if run.failed_intervals else "SUCCEEDED"
        run.error_summary = "; ".join(failures)[:4000] if failures else None
        run.finished_at = datetime.now(timezone.utc)
        db.session.commit()
        return {
            "id": run.id, "status": run.status,
            "completed_intervals": run.completed_intervals,
            "failed_intervals": run.failed_intervals,
            "error_summary": run.error_summary,
        }


def _update_progress(run_id):
    chunks = AnnotationChunk.query.filter_by(annotation_run_id=run_id).all()
    run = db.session.get(AnnotationRun, run_id)
    run.completed_intervals = sum(
        chunk.last_interval_order - chunk.first_interval_order + 1
        for chunk in chunks if chunk.status == "SUCCEEDED"
    )
    run.failed_intervals = sum(
        chunk.last_interval_order - chunk.first_interval_order + 1
        for chunk in chunks if chunk.status == "FAILED"
    )
    db.session.commit()
