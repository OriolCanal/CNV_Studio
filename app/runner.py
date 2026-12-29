import time
from datetime import datetime, timezone

from sqlalchemy import func, select, text, update

from app.extensions import db
from app.models import WorkflowRun
from app.services.genome_coords_client import GenomeCoordsClient

ACTIVE = ("PREPARING", "RUNNING", "FINALIZING")


def claim_workflow(max_active):
    """Atomically claim one job; PostgreSQL serializes the cap check via advisory lock."""
    dialect = db.engine.dialect.name
    with db.engine.begin() as conn:
        if dialect == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(81723041)"))
        active = conn.scalar(select(func.count()).select_from(WorkflowRun).where(WorkflowRun.status.in_(ACTIVE)))
        if active >= max_active:
            return None
        stmt = select(WorkflowRun.id).where(WorkflowRun.status == "QUEUED").order_by(WorkflowRun.created_at, WorkflowRun.id).limit(1)
        if dialect == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        workflow_id = conn.scalar(stmt)
        if not workflow_id:
            return None
        result = conn.execute(update(WorkflowRun).where(WorkflowRun.id == workflow_id, WorkflowRun.status == "QUEUED").values(status="PREPARING", started_at=datetime.now(timezone.utc)))
        return workflow_id if result.rowcount == 1 else None


def process_one(app, mock=False):
    with app.app_context():
        workflow_id = claim_workflow(app.config["MAX_ACTIVE_WORKFLOWS"])
        if workflow_id is None:
            return False
        run = db.session.get(WorkflowRun, workflow_id)
        if mock:
            run.status = "SUCCEEDED"
            run.finished_at = datetime.now(timezone.utc)
            db.session.commit()
            return True
        run.status = "FAILED"
        run.error_summary = "No production workflow backend is configured in Phase 1."
        run.finished_at = datetime.now(timezone.utc)
        db.session.commit()
        return True


def run_loop(app, once=False, mock=False):
    while True:
        did_work = process_one(app, mock=mock)
        if once or not did_work:
            if once:
                return
            time.sleep(app.config["RUNNER_POLL_SECONDS"])


def build_genome_coords_client(app, codec, run_id=None):
    settings = {
        "base_url": app.config["GENOME_COORDS_API_BASE_URL"],
        "timeout": app.config["GENOME_COORDS_TIMEOUT_SECONDS"],
        "retries": app.config["GENOME_COORDS_RETRIES"],
        "max_response_bytes": app.config["GENOME_COORDS_MAX_RESPONSE_BYTES"],
    }
    if run_id:
        from app.models import AnnotationRun
        with app.app_context():
            run = db.session.get(AnnotationRun, run_id)
            if run is None:
                raise ValueError("Annotation run not found")
            settings.update({
                "base_url": run.api_base_url,
                "timeout": run.request_settings["timeout_seconds"],
                "retries": run.request_settings["retries"],
                "max_response_bytes": run.request_settings["max_response_bytes"],
            })
    return GenomeCoordsClient(
        settings["base_url"], codec,
        timeout=settings["timeout"], retries=settings["retries"],
        max_response_bytes=settings["max_response_bytes"],
    )
