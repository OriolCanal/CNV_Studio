from datetime import datetime, timezone
from uuid import uuid4

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db


def utcnow():
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    """Application identity with adaptive password hashing."""
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    email = db.Column(db.String(320), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(32), nullable=False, default="analyst")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Project(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    owner_id = db.Column(db.String(36), db.ForeignKey("user.id"), nullable=True)
    owner = db.relationship("User", foreign_keys=[owner_id], backref="projects")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


class IntervalDesign(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    project_id = db.Column(db.String(36), db.ForeignKey("project.id"), nullable=False, index=True)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    created_by_id = db.Column(db.String(36), db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    project = db.relationship("Project", backref="interval_designs")
    versions = db.relationship("IntervalDesignVersion", back_populates="design", order_by="IntervalDesignVersion.version")
    __table_args__ = (db.UniqueConstraint("project_id", "name", name="uq_design_project_name"),)


class IntervalDesignVersion(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    design_id = db.Column(db.String(36), db.ForeignKey("interval_design.id"), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=False)
    assembly = db.Column(db.String(16), nullable=False)
    status = db.Column(db.String(24), nullable=False, default="VALIDATED")
    source_filename = db.Column(db.String(512), nullable=False)
    original_bed_uri = db.Column(db.Text, nullable=False)
    normalized_bed_uri = db.Column(db.Text, nullable=False)
    bed_sha256 = db.Column(db.String(64), nullable=False)
    normalized_sha256 = db.Column(db.String(64), nullable=False)
    reference_assets = db.Column(db.JSON, nullable=False, default=dict)
    interval_count = db.Column(db.Integer, nullable=False)
    duplicate_count = db.Column(db.Integer, nullable=False, default=0)
    overlap_count = db.Column(db.Integer, nullable=False, default=0)
    validation_report = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    design = db.relationship("IntervalDesign", back_populates="versions")
    intervals = db.relationship("Interval", back_populates="design_version", order_by="Interval.interval_order")
    __table_args__ = (db.UniqueConstraint("design_id", "version", name="uq_design_version"),)


class Interval(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    design_version_id = db.Column(db.String(36), db.ForeignKey("interval_design_version.id"), nullable=False, index=True)
    interval_id = db.Column(db.String(100), nullable=False)
    source_row = db.Column(db.Integer, nullable=False)
    interval_order = db.Column(db.Integer, nullable=False)
    original_contig = db.Column(db.String(128), nullable=False)
    contig = db.Column(db.String(128), nullable=False)
    start0 = db.Column(db.BigInteger, nullable=False)
    end0 = db.Column(db.BigInteger, nullable=False)
    name = db.Column(db.String(512))
    extra_columns = db.Column(db.JSON, nullable=False, default=list)
    original_line = db.Column(db.Text, nullable=False)
    length = db.Column(db.BigInteger, nullable=False)
    design_version = db.relationship("IntervalDesignVersion", back_populates="intervals")
    __table_args__ = (
        db.UniqueConstraint("design_version_id", "interval_id", name="uq_interval_stable_id"),
        db.UniqueConstraint("design_version_id", "interval_order", name="uq_interval_order"),
        db.Index("ix_interval_version_contig_start", "design_version_id", "contig", "start0"),
    )


class AnnotationRun(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    design_version_id = db.Column(db.String(36), db.ForeignKey("interval_design_version.id"), nullable=False, index=True)
    status = db.Column(db.String(24), nullable=False, default="QUEUED", index=True)
    api_base_url = db.Column(db.Text, nullable=False)
    api_contract_version = db.Column(db.String(128))
    request_settings = db.Column(db.JSON, nullable=False, default=dict)
    total_intervals = db.Column(db.Integer, nullable=False)
    completed_intervals = db.Column(db.Integer, nullable=False, default=0)
    failed_intervals = db.Column(db.Integer, nullable=False, default=0)
    error_summary = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    started_at = db.Column(db.DateTime(timezone=True))
    finished_at = db.Column(db.DateTime(timezone=True))
    design_version = db.relationship("IntervalDesignVersion", backref="annotation_runs")


class AnnotationChunk(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    annotation_run_id = db.Column(db.String(36), db.ForeignKey("annotation_run.id"), nullable=False, index=True)
    chunk_number = db.Column(db.Integer, nullable=False)
    first_interval_order = db.Column(db.Integer, nullable=False)
    last_interval_order = db.Column(db.Integer, nullable=False)
    input_sha256 = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(24), nullable=False, default="PENDING", index=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    response_payload = db.Column(db.JSON)
    error_summary = db.Column(db.Text)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    annotation_run = db.relationship("AnnotationRun", backref="chunks")
    __table_args__ = (db.UniqueConstraint("annotation_run_id", "chunk_number", name="uq_annotation_chunk"),)


class IntervalFeatureMatch(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    annotation_run_id = db.Column(db.String(36), db.ForeignKey("annotation_run.id"), nullable=False, index=True)
    interval_id = db.Column(db.String(36), db.ForeignKey("interval.id"), nullable=False, index=True)
    feature_type = db.Column(db.String(80), nullable=True)
    intersection_type = db.Column(db.String(128))
    gene_id = db.Column(db.String(256))
    gene_name = db.Column(db.String(512))
    transcript_id = db.Column(db.String(256))
    exon_id = db.Column(db.String(256))
    mane_select = db.Column(db.Boolean)
    mane_plus_clinical = db.Column(db.Boolean)
    overlap_length = db.Column(db.BigInteger)
    raw_match = db.Column(db.JSON, nullable=False)
    annotation_run = db.relationship("AnnotationRun", backref="feature_matches")
    interval = db.relationship("Interval", backref="feature_matches")
    __table_args__ = (db.Index("ix_feature_match_interval_type", "interval_id", "feature_type"),)


class GatkAnnotationRun(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    design_version_id = db.Column(db.String(36), db.ForeignKey("interval_design_version.id"), nullable=False, index=True)
    status = db.Column(db.String(24), nullable=False, default="IMPORTING", index=True)
    gatk_version = db.Column(db.String(128), nullable=False)
    nextflow_version = db.Column(db.String(128), nullable=False)
    interval_list_uri = db.Column(db.Text, nullable=False)
    interval_list_sha256 = db.Column(db.String(64), nullable=False)
    annotation_tsv_uri = db.Column(db.Text, nullable=False)
    annotation_tsv_sha256 = db.Column(db.String(64), nullable=False)
    merged_tsv_uri = db.Column(db.Text)
    merged_tsv_sha256 = db.Column(db.String(64))
    reference_assets = db.Column(db.JSON, nullable=False, default=dict)
    mappability_track = db.Column(db.JSON)
    segmental_duplication_track = db.Column(db.JSON)
    reconciliation_report = db.Column(db.JSON, nullable=False, default=dict)
    output_manifest = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    finished_at = db.Column(db.DateTime(timezone=True))
    design_version = db.relationship("IntervalDesignVersion", backref="gatk_annotation_runs")
    interval_annotations = db.relationship("IntervalGatkAnnotation", back_populates="run")


class IntervalGatkAnnotation(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    gatk_run_id = db.Column(db.String(36), db.ForeignKey("gatk_annotation_run.id"), nullable=False, index=True)
    interval_id = db.Column(db.String(36), db.ForeignKey("interval.id"), nullable=False, index=True)
    gc_content = db.Column(db.Float)
    mappability = db.Column(db.Float)
    segmental_duplication = db.Column(db.Float)
    raw_row = db.Column(db.JSON, nullable=False)
    run = db.relationship("GatkAnnotationRun", back_populates="interval_annotations")
    interval = db.relationship("Interval", backref="gatk_annotations")
    __table_args__ = (db.UniqueConstraint("gatk_run_id", "interval_id", name="uq_gatk_annotation_interval"),)


class WorkflowRun(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    project_id = db.Column(db.String(36), db.ForeignKey("project.id"), nullable=True)
    submitted_by_id = db.Column(db.String(36), db.ForeignKey("user.id"), nullable=True)
    project = db.relationship("Project", backref="workflow_runs")
    submitted_by = db.relationship("User", foreign_keys=[submitted_by_id])
    job_type = db.Column(db.String(80), nullable=False)
    status = db.Column(db.String(24), nullable=False, default="QUEUED", index=True)
    parameters = db.Column(db.JSON, nullable=False, default=dict)
    nextflow_session_id = db.Column(db.String(100))
    error_summary = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    started_at = db.Column(db.DateTime(timezone=True))
    finished_at = db.Column(db.DateTime(timezone=True))


class WorkflowArtifact(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    workflow_id = db.Column(db.String(36), db.ForeignKey("workflow_run.id"), nullable=False, index=True)
    workflow = db.relationship("WorkflowRun", backref="artifacts")
    artifact_type = db.Column(db.String(100), nullable=False)
    uri = db.Column(db.Text, nullable=False)
    checksum = db.Column(db.String(128))
    size_bytes = db.Column(db.BigInteger)
    metadata_json = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
