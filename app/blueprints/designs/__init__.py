from pathlib import Path
from tempfile import NamedTemporaryFile

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import AnnotationRun, IntervalDesign, IntervalDesignVersion, Project
from app.services.annotation_runs import create_annotation_run
from app.services.bed_designs import BedValidationError, create_design_version

bp = Blueprint("designs", __name__, url_prefix="/designs")


def visible_projects():
    query = Project.query
    if current_user.role != "admin":
        query = query.filter_by(owner_id=current_user.id)
    return query.order_by(Project.name).all()


@bp.route("", methods=["GET", "POST"])
@login_required
def designs():
    error = None
    report = None
    if request.method == "POST":
        upload = request.files.get("bed_file")
        project_id = request.form.get("project_id", "")
        project = db.session.get(Project, project_id)
        if project is None:
            abort(404)
        if current_user.role != "admin" and project.owner_id != current_user.id:
            abort(403)
        name = request.form.get("name", "").strip()
        assembly = request.form.get("assembly", "")
        if not name or len(name) > 200:
            error = "Design name is required and must be at most 200 characters."
        elif upload is None or not upload.filename:
            error = "Choose an uncompressed BED file."
        else:
            temp_path = None
            try:
                with NamedTemporaryFile(dir=current_app.instance_path, suffix=".bed", delete=False) as temp:
                    upload.save(temp)
                    temp_path = Path(temp.name)
                _, version, report = create_design_version(
                    project_id=project.id, user_id=current_user.id, name=name,
                    description=request.form.get("description", "").strip(),
                    assembly=assembly, upload_path=temp_path,
                    source_filename=upload.filename,
                    reference_paths=current_app.config["REFERENCE_ASSETS"][assembly]
                        if assembly in current_app.config["REFERENCE_ASSETS"] else {},
                    data_root=current_app.config["DATA_ROOT"],
                )
                return redirect(url_for("designs.design_detail", design_id=version.design_id), code=303)
            except BedValidationError as exc:
                error = str(exc)
                report = exc.report
            finally:
                if temp_path:
                    temp_path.unlink(missing_ok=True)
    query = IntervalDesign.query
    if current_user.role != "admin":
        query = query.join(Project).filter(Project.owner_id == current_user.id)
    return render_template("designs.html", designs=query.order_by(IntervalDesign.created_at.desc()).all(), projects=visible_projects(), error=error, report=report), 400 if error else 200


@bp.get("/<design_id>")
@login_required
def design_detail(design_id):
    design = db.session.get(IntervalDesign, design_id)
    if design is None:
        abort(404)
    if current_user.role != "admin" and design.project.owner_id != current_user.id:
        abort(403)
    error = request.args.get("error")
    return render_template("design_detail.html", design=design, versions=design.versions,
                           annotation_runs=AnnotationRun.query.join(IntervalDesignVersion)
                           .filter(IntervalDesignVersion.design_id == design.id)
                           .order_by(AnnotationRun.created_at.desc()).all(), error=error)


@bp.post("/<design_id>/versions/<version_id>/annotations")
@login_required
def queue_annotation(design_id, version_id):
    design = db.session.get(IntervalDesign, design_id)
    version = db.session.get(IntervalDesignVersion, version_id)
    if design is None or version is None or version.design_id != design.id:
        abort(404)
    if current_user.role != "admin" and design.project.owner_id != current_user.id:
        abort(403)
    base_url = current_app.config["GENOME_COORDS_API_BASE_URL"]
    if not current_app.config["GENOME_COORDS_API_ENABLED"] or not base_url:
        return redirect(url_for("designs.design_detail", design_id=design.id,
                                error="GenomeCoordsAPI is disabled or has no locally configured URL."), code=303)
    run = create_annotation_run(
        design_version_id=version.id, base_url=base_url,
        contract_version=current_app.config["GENOME_COORDS_API_CONTRACT_VERSION"],
        chunk_size=current_app.config["GENOME_COORDS_CHUNK_SIZE"],
        concurrency=current_app.config["GENOME_COORDS_CONCURRENCY"],
        timeout=current_app.config["GENOME_COORDS_TIMEOUT_SECONDS"],
        retries=current_app.config["GENOME_COORDS_RETRIES"],
        max_response_bytes=current_app.config["GENOME_COORDS_MAX_RESPONSE_BYTES"],
    )
    return redirect(url_for("designs.design_detail", design_id=design.id,
                            error=f"Annotation run {run.id} queued; start it with the local annotation runner."), code=303)


@bp.get("/annotations/<run_id>/progress")
@login_required
def annotation_progress(run_id):
    run = db.session.get(AnnotationRun, run_id)
    if run is None:
        abort(404)
    if current_user.role != "admin" and run.design_version.design.project.owner_id != current_user.id:
        abort(403)
    return jsonify({
        "id": run.id, "status": run.status,
        "completed_intervals": run.completed_intervals,
        "failed_intervals": run.failed_intervals,
        "total_intervals": run.total_intervals,
        "error_summary": run.error_summary,
    })
