import unittest
import tempfile
from pathlib import Path
from io import BytesIO
import csv

from app import create_app
from app.extensions import db
from app.models import AnnotationChunk, AnnotationRun, GatkAnnotationRun, IntervalDesignVersion, IntervalFeatureMatch, Project, User, WorkflowRun
from app.runner import claim_workflow, process_one
from app.services.annotation_runs import create_annotation_run, run_annotation
from app.services.gatk_intervals import (
    GATKAnnotationError, import_gatk_annotation, merge_design_annotations, write_interval_list,
)
from app.services.bed_designs import create_design_version


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        ref_fasta = self.root / "ref.fa"
        ref_fai = self.root / "ref.fa.fai"
        ref_dict = self.root / "ref.dict"
        ref_fasta.write_text(">chr1\nN\n", encoding="utf-8")
        ref_fai.write_text("chr1\t1000000\t0\t50\t51\n", encoding="utf-8")
        ref_dict.write_text("@SQ\tSN:chr1\tLN:1000000\n", encoding="utf-8")
        self.app = create_app({
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "DATABASE_URL": "sqlite://",
            "MAX_ACTIVE_WORKFLOWS": 1,
            "REFERENCE_ASSETS": {"GRCh37": {"fasta": str(ref_fasta), "fai": str(ref_fai), "dict": str(ref_dict)}, "GRCh38": {"fasta": str(ref_fasta), "fai": str(ref_fai), "dict": str(ref_dict)}},
            "DATA_ROOT": self.root / "data",
        })
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.client = self.app.test_client()
        self.user = self.add_user("analyst@example.test")
        self.admin = self.add_user("admin@example.test", "admin")

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        db.engine.dispose()
        self.ctx.pop()
        self.temp.cleanup()

    def add_user(self, email, role="analyst", password="correct horse battery staple"):
        user = User(email=email, role=role)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        return user

    def login(self, email, password="correct horse battery staple"):
        return self.client.post("/login", data={"email": email, "password": password})

    def test_password_hash_and_login_logout(self):
        self.assertNotEqual(self.user.password_hash, "correct horse battery staple")
        self.assertTrue(self.user.check_password("correct horse battery staple"))
        self.assertFalse(self.user.check_password("wrong"))
        response = self.login(self.user.email)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/projects").status_code, 200)
        self.client.post("/logout")
        self.assertEqual(self.client.get("/projects").status_code, 302)

    def test_project_ownership_and_admin_visibility(self):
        self.login(self.user.email)
        self.client.post("/projects", data={"name": "Owned"})
        owned = Project.query.one()
        self.assertEqual(owned.owner_id, self.user.id)
        self.client.post("/logout")
        other = self.add_user("other@example.test")
        self.login(other.email)
        page = self.client.get("/projects")
        self.assertNotIn(b"Owned", page.data)
        response = self.client.post("/workflows", data={"job_type": "mock", "project_id": owned.id})
        self.assertEqual(response.status_code, 403)
        self.client.post("/logout")
        self.login(self.admin.email)
        self.assertIn(b"Owned", self.client.get("/projects").data)

    def test_protected_workflow_submission_requires_login(self):
        self.assertEqual(self.client.post("/workflows", data={"job_type": "mock"}).status_code, 302)

    def test_csrf_rejects_post_without_token(self):
        strict_app = create_app({
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "DATABASE_URL": "sqlite://",
            "WTF_CSRF_ENABLED": True,
        })
        response = strict_app.test_client().post("/login", data={"email": "x", "password": "y"})
        self.assertEqual(response.status_code, 400)

    def test_web_submission_only_queues_and_mock_runner_completes(self):
        self.login(self.user.email)
        project = Project(name="Panel", owner_id=self.user.id)
        db.session.add(project)
        db.session.commit()
        response = self.client.post("/workflows", data={"job_type": "mock", "project_id": project.id})
        self.assertEqual(response.status_code, 303)
        run = WorkflowRun.query.one()
        self.assertEqual(run.status, "QUEUED")
        self.assertTrue(process_one(self.app, mock=True))
        db.session.expire_all()
        self.assertEqual(db.session.get(WorkflowRun, run.id).status, "SUCCEEDED")

    def test_bed_upload_persists_version_and_stable_intervals(self):
        self.login(self.user.email)
        project = Project(name="Targets", owner_id=self.user.id)
        db.session.add(project)
        db.session.commit()
        response = self.client.post("/designs", data={
            "project_id": project.id, "name": "Panel", "assembly": "GRCh37",
            "bed_file": (BytesIO(b"1\t99\t100\tone\nchr1\t200\t210\ttwo\textra\n"), "panel.bed"),
        }, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 303)
        design = project.interval_designs[0]
        version = design.versions[0]
        self.assertEqual(version.interval_count, 2)
        self.assertEqual(version.assembly, "GRCh37")
        self.assertEqual([interval.interval_id for interval in version.intervals], ["row-000000001", "row-000000002"])
        self.assertEqual(version.intervals[0].contig, "chr1")
        self.assertEqual(version.intervals[0].start0, 99)
        self.assertEqual(version.intervals[0].end0, 100)
        self.assertEqual(version.intervals[1].extra_columns, ["extra"])
        self.assertTrue(Path(version.normalized_bed_uri).exists())
        original_checksum = version.bed_sha256
        second = self.client.post("/designs", data={
            "project_id": project.id, "name": "Panel", "assembly": "GRCh37",
            "bed_file": (BytesIO(b"chr1\t300\t310\tchanged\n"), "panel-v2.bed"),
        }, content_type="multipart/form-data")
        self.assertEqual(second.status_code, 303)
        db.session.expire_all()
        versions = IntervalDesignVersion.query.filter_by(design_id=design.id).order_by(IntervalDesignVersion.version).all()
        self.assertEqual([item.version for item in versions], [1, 2])
        self.assertEqual(versions[0].bed_sha256, original_checksum)
        self.assertEqual(versions[1].interval_count, 1)

    def test_synthetic_300k_bed_import(self):
        project = Project(name="Large synthetic", owner_id=self.user.id)
        db.session.add(project)
        db.session.commit()
        bed = self.root / "large.bed"
        with bed.open("w", encoding="utf-8") as handle:
            for index in range(300_000):
                start = index * 2
                handle.write(f"chr1\t{start}\t{start + 1}\ti{index}\n")
        design, version, report = create_design_version(
            project_id=project.id, user_id=self.user.id, name="Large design",
            description="synthetic test", assembly="GRCh37", upload_path=bed,
            source_filename=bed.name, reference_paths=self.app.config["REFERENCE_ASSETS"]["GRCh37"],
            data_root=self.root / "large-data",
        )
        self.assertEqual(version.interval_count, 300_000)
        self.assertEqual(IntervalDesignVersion.query.filter_by(design_id=design.id).count(), 1)
        self.assertEqual(version.duplicate_count, 0)
        self.assertEqual(version.overlap_count, 0)

    def test_annotation_chunks_resume_and_preserve_feature_matches(self):
        project = Project(name="Annotated", owner_id=self.user.id)
        db.session.add(project)
        db.session.commit()
        bed = self.root / "annotation.bed"
        bed.write_text("chr1\t0\t1\ta\nchr1\t10\t11\tb\nchr1\t20\t21\tc\n", encoding="utf-8")
        _, version, _ = create_design_version(
            project_id=project.id, user_id=self.user.id, name="Annotations",
            description="", assembly="GRCh37", upload_path=bed, source_filename=bed.name,
            reference_paths=self.app.config["REFERENCE_ASSETS"]["GRCh37"], data_root=self.root / "annotations",
        )
        run = create_annotation_run(
            design_version_id=version.id, base_url="http://127.0.0.1:8000/",
            contract_version="test-fixture", chunk_size=2, concurrency=1, timeout=1,
            retries=0, max_response_bytes=10000,
        )

        class FakeClient:
            class Codec:
                contract_version = "test-fixture"

            codec = Codec()
            calls = 0

            def coordinates_batch(self, intervals):
                self.calls += 1
                if self.calls == 1:
                    raise TimeoutError("mock transient failure")
                return [[{"feature_type": "transcript", "transcript_id": "T1",
                          "mane_select": True, "intersection_type": "overlaps_exon",
                          "mock_provenance": "kept"}] for _ in intervals]

        client = FakeClient()
        partial = run_annotation(self.app, run.id, client)
        self.assertEqual(partial["status"], "PARTIAL")
        self.assertEqual(partial["completed_intervals"], 1)
        self.assertEqual(partial["failed_intervals"], 2)
        self.assertEqual(IntervalFeatureMatch.query.count(), 1)
        resumed = run_annotation(self.app, run.id, client)
        self.assertEqual(resumed["status"], "SUCCEEDED")
        self.assertEqual(resumed["completed_intervals"], 3)
        self.assertEqual(client.calls, 3)
        self.assertEqual(AnnotationChunk.query.filter_by(annotation_run_id=run.id, status="SUCCEEDED").count(), 2)
        self.assertEqual(IntervalFeatureMatch.query.count(), 3)

    def test_gatk_tsv_import_reconciles_then_merges_without_fake_tracks(self):
        project = Project(name="GATK intervals", owner_id=self.user.id)
        db.session.add(project)
        db.session.commit()
        bed = self.root / "gatk.bed"
        bed.write_text("chr1\t99\t100\tone\nchr1\t200\t210\ttwo\n", encoding="utf-8")
        _, version, _ = create_design_version(
            project_id=project.id, user_id=self.user.id, name="GATK design", description="",
            assembly="GRCh37", upload_path=bed, source_filename=bed.name,
            reference_paths=self.app.config["REFERENCE_ASSETS"]["GRCh37"], data_root=self.root / "gatk-data",
        )
        intervals = version.intervals
        interval_list = self.root / "gatk.interval_list"
        mapping = self.root / "interval-map.tsv"
        write_interval_list(intervals, self.app.config["REFERENCE_ASSETS"]["GRCh37"]["dict"], interval_list, mapping)
        annotation_tsv = self.root / "gatk.tsv"
        annotation_tsv.write_text(
            "@HD\tVN:1.6\n@SQ\tSN:chr1\tLN:1000000\nCONTIG\tSTART\tEND\tGC_CONTENT\n"
            "chr1\t201\t210\t0.5\nchr1\t100\t100\t0.25\n", encoding="utf-8",
        )
        run, report = import_gatk_annotation(
            design_version_id=version.id, interval_list_path=interval_list,
            annotation_tsv_path=annotation_tsv, gatk_version="MOCK_GATK_NOT_RUN",
            nextflow_version="26.04.3", reference_assets=version.reference_assets,
        )
        self.assertEqual(report["matched_intervals"], 2)
        output = self.root / "merged.tsv"
        merged = merge_design_annotations(gatk_run_id=run.id, output_path=output)
        self.assertEqual(merged.status, "MERGED")
        with output.open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle, delimiter="\t"))
        self.assertEqual(rows[0]["gc_content"], "0.25")
        self.assertEqual(rows[0]["mappability_status"], "not_available")
        self.assertEqual(rows[0]["segmental_duplication_status"], "not_available")
        self.assertEqual(rows[0]["api_annotation_status"], "not_run")
        self.assertEqual(GatkAnnotationRun.query.count(), 1)

        with self.assertRaisesRegex(GATKAnnotationError, "positive read length"):
            import_gatk_annotation(
                design_version_id=version.id, interval_list_path=interval_list,
                annotation_tsv_path=annotation_tsv, gatk_version="MOCK_GATK_NOT_RUN",
                nextflow_version="26.04.3", reference_assets=version.reference_assets,
                mappability_track=str(self.root / "unvalidated-track.bed"),
            )

    def test_active_workflow_limit_blocks_second_claim(self):
        db.session.add_all([WorkflowRun(job_type="a"), WorkflowRun(job_type="b")])
        db.session.commit()
        self.assertIsNotNone(claim_workflow(1))
        self.assertIsNone(claim_workflow(1))


if __name__ == "__main__":
    unittest.main()
