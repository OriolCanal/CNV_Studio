import os
import unittest
from concurrent.futures import ThreadPoolExecutor

from app import create_app
from app.extensions import db
from app.models import WorkflowRun
from app.runner import claim_workflow


class PostgreSQLQueueConcurrencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database_url = os.getenv("PG_TEST_DATABASE_URL")
        if not cls.database_url:
            raise unittest.SkipTest(
                "Set PG_TEST_DATABASE_URL to a disposable PostgreSQL test database; SQLite is not accepted here."
            )
        cls.app = create_app({"DATABASE_URL": cls.database_url, "MAX_ACTIVE_WORKFLOWS": 2})
        with cls.app.app_context():
            db.create_all()

    def setUp(self):
        with self.app.app_context():
            WorkflowRun.query.delete()
            db.session.add(WorkflowRun(job_type="single"))
            db.session.commit()

    def test_two_workers_never_claim_same_job(self):
        def claim():
            with self.app.app_context():
                return claim_workflow(2)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: claim(), range(2)))
        claimed = [value for value in results if value]
        self.assertEqual(len(claimed), 1)

    def test_active_workflow_ceiling_is_serialized(self):
        with self.app.app_context():
            db.session.add_all([WorkflowRun(job_type="one"), WorkflowRun(job_type="two")])
            db.session.commit()

        def claim():
            with self.app.app_context():
                return claim_workflow(1)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: claim(), range(2)))
        self.assertEqual(sum(value is not None for value in results), 1)


if __name__ == "__main__":
    unittest.main()
