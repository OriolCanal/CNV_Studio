import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.services.gatk_intervals import GATKAnnotationError, reconcile_annotated_intervals, write_interval_list


class GATKIntervalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.intervals = [
            SimpleNamespace(id="db-1", interval_id="row-1", interval_order=1,
                            start0=99, end0=100, contig="chr1"),
            SimpleNamespace(id="db-2", interval_id="row-2", interval_order=2,
                            start0=200, end0=210, contig="chr1"),
        ]

    def tearDown(self):
        self.temp.cleanup()

    def test_interval_list_uses_one_based_inclusive_coordinates_and_sidecar_ids(self):
        dictionary = self.root / "ref.dict"
        dictionary.write_text("@HD\tVN:1.6\n@SQ\tSN:chr1\tLN:1000\n", encoding="utf-8")
        interval_list = self.root / "targets.interval_list"
        mapping = self.root / "interval-map.tsv"
        manifest = write_interval_list(self.intervals, dictionary, interval_list, mapping)
        text = interval_list.read_text()
        self.assertIn("chr1\t100\t100\t+\trow-1", text)
        self.assertIn("chr1\t201\t210\t+\trow-2", text)
        self.assertIn("row-1\t1\tchr1\t100\t100", mapping.read_text())
        self.assertEqual(manifest["interval_count"], 2)

    def test_annotation_rows_reconcile_by_coordinates_not_output_order(self):
        annotation = self.root / "annotations.tsv"
        annotation.write_text(
            "@HD\tVN:1.6\n@SQ\tSN:chr1\tLN:1000\n"
            "CONTIG\tSTART\tEND\tGC_CONTENT\n"
            "chr1\t201\t210\t0.5\nchr1\t100\t100\t0.25\n",
            encoding="utf-8",
        )
        values, report = reconcile_annotated_intervals(self.intervals, annotation)
        self.assertEqual(values["row-1"]["gc_content"], 0.25)
        self.assertEqual(values["row-2"]["gc_content"], 0.5)
        self.assertEqual(report["matched_intervals"], 2)
        self.assertIsNone(values["row-1"]["mappability"])

    def test_missing_or_unexpected_output_rows_fail_reconciliation(self):
        annotation = self.root / "partial.tsv"
        annotation.write_text("CONTIG\tSTART\tEND\tGC_CONTENT\nchr1\t100\t100\t0.25\n", encoding="utf-8")
        with self.assertRaisesRegex(GATKAnnotationError, "reconciliation failed") as caught:
            reconcile_annotated_intervals(self.intervals, annotation)
        self.assertEqual(caught.exception.report["missing_count"], 1)


if __name__ == "__main__":
    unittest.main()
