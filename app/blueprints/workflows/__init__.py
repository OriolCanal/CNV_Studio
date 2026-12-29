from flask import Blueprint, abort, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Project, WorkflowRun

bp = Blueprint("workflows", __name__, url_prefix="/workflows")


@bp.route("", methods=["GET", "POST"])
@login_required
def workflows():
    if request.method == "POST":
        job_type = request.form.get("job_type", "").strip()
        project_id = request.form.get("project_id") or None
        if not job_type:
            abort(400, "Workflow type is required")
        if project_id is None and current_user.role != "admin":
            abort(400, "A project is required for standard users")
        if project_id and not db.session.get(Project, project_id):
            abort(404)
        project = db.session.get(Project, project_id) if project_id else None
        if project and current_user.role != "admin" and project.owner_id != current_user.id:
            abort(403)
        run = WorkflowRun(job_type=job_type, project_id=project_id, submitted_by_id=current_user.id)
        db.session.add(run)
        db.session.commit()
        return redirect(url_for("workflows.workflow_detail", workflow_id=run.id), code=303)
    run_query = WorkflowRun.query
    project_query = Project.query
    if current_user.role != "admin":
        run_query = run_query.join(Project, WorkflowRun.project_id == Project.id).filter(Project.owner_id == current_user.id)
        project_query = project_query.filter_by(owner_id=current_user.id)
    return render_template("workflows.html", runs=run_query.order_by(WorkflowRun.created_at.desc()).limit(100).all(), projects=project_query.order_by(Project.name).all())


@bp.get("/<workflow_id>")
@login_required
def workflow_detail(workflow_id):
    run = db.session.get(WorkflowRun, workflow_id)
    if run is None:
        abort(404)
    if current_user.role != "admin" and run.project_id:
        project = db.session.get(Project, run.project_id)
        if project is None or project.owner_id != current_user.id:
            abort(403)
    elif current_user.role != "admin" and run.project_id is None:
        abort(403)
    return render_template("workflow_detail.html", run=run)
