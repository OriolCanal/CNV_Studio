from flask import Blueprint, abort, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Project

bp = Blueprint("projects", __name__, url_prefix="/projects")


@bp.route("", methods=["GET", "POST"])
@login_required
def projects():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            return render_template("projects.html", projects=Project.query.order_by(Project.created_at.desc()).all(), error="Project name is required."), 400
        project = Project(name=name, description=request.form.get("description", "").strip(), owner_id=current_user.id)
        db.session.add(project)
        db.session.commit()
        return redirect(url_for("projects.projects"))
    query = Project.query if current_user.role == "admin" else Project.query.filter_by(owner_id=current_user.id)
    return render_template("projects.html", projects=query.order_by(Project.created_at.desc()).all())
