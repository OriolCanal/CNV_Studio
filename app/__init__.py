import click
import importlib
import json
import os
from pathlib import Path
from flask import Flask, render_template
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from app.config import Config
from app.extensions import csrf, db, login_manager, migrate


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
    app.config["SQLALCHEMY_DATABASE_URI"] = app.config.get(
        "DATABASE_URL", app.config["SQLALCHEMY_DATABASE_URI"]
    )
    if app.config["MAX_ACTIVE_WORKFLOWS"] < 1:
        raise ValueError("MAX_ACTIVE_WORKFLOWS must be at least 1")
    if app.config["RUNNER_POLL_SECONDS"] <= 0:
        raise ValueError("RUNNER_POLL_SECONDS must be positive")
    db.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    from app import models  # noqa: F401
    from app.models import User
    from app.blueprints.auth import bp as auth_bp
    from app.blueprints.designs import bp as designs_bp
    from app.blueprints.projects import bp as projects_bp
    from app.blueprints.workflows import bp as workflows_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(designs_bp)
    app.register_blueprint(projects_bp)
    app.register_blueprint(workflows_bp)

    @app.get("/")
    def index():
        return render_template("dashboard.html", user=current_user)

    @app.cli.command("runner")
    @click.option("--once", is_flag=True, help="Process at most one queued run.")
    @click.option("--mock", is_flag=True, help="Complete runs without invoking external tools.")
    def runner_command(once, mock):
        """Run the separate workflow queue consumer."""
        from app.runner import run_loop
        run_loop(app, once=once, mock=mock)

    @app.cli.command("create-user")
    @click.option("--email", prompt=True)
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    @click.option("--role", type=click.Choice(["admin", "analyst"]), default="analyst")
    def create_user(email, password, role):
        """Provision an account interactively; credentials do not enter source."""
        user = User(email=email.strip().lower(), role=role)
        user.set_password(password)
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            raise click.ClickException("A user with that email already exists.")
        click.echo(f"Created {role} account {user.email}")

    @app.cli.command("annotation-run")
    @click.argument("annotation_run_id")
    def annotation_run_command(annotation_run_id):
        """Run/resume a GenomeCoordsAPI annotation outside HTTP requests."""
        factory_path = app.config.get("GENOME_COORDS_CODEC_FACTORY", "")
        if not factory_path or ":" not in factory_path:
            raise click.ClickException("Configure GENOME_COORDS_CODEC_FACTORY=module:factory after confirming the API schema.")
        module_name, factory_name = factory_path.split(":", 1)
        factory = getattr(importlib.import_module(module_name), factory_name)
        codec = factory()
        from app.runner import build_genome_coords_client
        from app.services.annotation_runs import run_annotation
        client = build_genome_coords_client(app, codec, run_id=annotation_run_id)
        result = run_annotation(app, annotation_run_id, client)
        click.echo(f"{result['status']}: {result['completed_intervals']} complete, {result['failed_intervals']} failed")

    @app.cli.command("prepare-gatk-input")
    @click.argument("design_version_id")
    @click.option("--outdir", required=True, type=click.Path(file_okay=False, path_type=str))
    def prepare_gatk_input_command(design_version_id, outdir):
        """Export GATK interval_list and stable interval ID mapping locally."""
        from app.models import Interval, IntervalDesignVersion
        from app.services.gatk_intervals import write_interval_list
        version = db.session.get(IntervalDesignVersion, design_version_id)
        if version is None:
            raise click.ClickException("Interval design version not found")
        reference = version.reference_assets
        dictionary = reference.get("dict", {}).get("path")
        if not dictionary:
            raise click.ClickException("Design version has no recorded sequence dictionary path")
        intervals = Interval.query.filter_by(design_version_id=version.id).order_by(Interval.interval_order).all()
        destination = Path(outdir).expanduser().resolve()
        destination.mkdir(parents=True, exist_ok=True)
        result = write_interval_list(
            intervals, dictionary, destination / "intervals.interval_list",
            destination / "interval-map.tsv",
        )
        click.echo(json.dumps(result, sort_keys=True))

    @app.cli.command("import-gatk-annotation")
    @click.argument("design_version_id")
    @click.argument("interval_list", type=click.Path(exists=True, dir_okay=False, path_type=str))
    @click.argument("annotation_tsv", type=click.Path(exists=True, dir_okay=False, path_type=str))
    @click.option("--gatk-version", required=True)
    @click.option("--nextflow-version", required=True)
    @click.option("--mappability-track", type=click.Path(exists=True, dir_okay=False, path_type=str))
    @click.option("--mappability-read-length", type=click.IntRange(min=1))
    @click.option("--segmental-duplication-track", type=click.Path(exists=True, dir_okay=False, path_type=str))
    @click.option("--manifest", type=click.Path(exists=True, dir_okay=False, path_type=str))
    def import_gatk_annotation_command(design_version_id, interval_list, annotation_tsv,
                                       gatk_version, nextflow_version, mappability_track,
                                       mappability_read_length, segmental_duplication_track, manifest):
        """Validate/reconcile a GATK TSV and persist its annotation provenance."""
        from app.models import IntervalDesignVersion
        from app.services.gatk_intervals import import_gatk_annotation
        version = db.session.get(IntervalDesignVersion, design_version_id)
        if version is None:
            raise click.ClickException("Interval design version not found")
        output_manifest = json.loads(Path(manifest).read_text(encoding="utf-8")) if manifest else {}
        run, report = import_gatk_annotation(
            design_version_id=version.id, interval_list_path=interval_list,
            annotation_tsv_path=annotation_tsv, gatk_version=gatk_version,
            nextflow_version=nextflow_version, reference_assets=version.reference_assets,
            mappability_track=mappability_track, mappability_read_length=mappability_read_length,
            segmental_duplication_track=segmental_duplication_track,
            output_manifest=output_manifest,
        )
        click.echo(json.dumps({"gatk_run_id": run.id, **report}, sort_keys=True))

    @app.cli.command("merge-interval-annotations")
    @click.argument("gatk_run_id")
    @click.option("--api-run-id")
    @click.option("--output", required=True, type=click.Path(dir_okay=False, path_type=str))
    def merge_interval_annotations_command(gatk_run_id, api_run_id, output):
        """Merge validated GATK rows with a complete GenomeCoordsAPI run, if supplied."""
        from app.services.gatk_intervals import merge_design_annotations
        run = merge_design_annotations(gatk_run_id=gatk_run_id, output_path=output, api_run_id=api_run_id)
        click.echo(json.dumps({"status": run.status, "merged_tsv": run.merged_tsv_uri,
                               "sha256": run.merged_tsv_sha256}, sort_keys=True))

    return app
