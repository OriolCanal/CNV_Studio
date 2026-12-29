import unittest

from app.services.annotation_policy import select_primary_annotation
from app.services.coordinates import bed_to_api_interval


class CoordinateAndPolicyTests(unittest.TestCase):
    def test_one_base_bed_interval_maps_to_one_base_api_interval(self):
        class IntervalStub:
            interval_id = "row-1"
            contig = "chr1"
            start0 = 99
            end0 = 100

        converted = bed_to_api_interval(IntervalStub(), "GRCh38")
        self.assertEqual((converted.start, converted.end), (100, 100))

    def test_mane_priority_and_deterministic_tie_break(self):
        matches = [
            {"feature_type": "exon", "transcript_id": "T-b", "mane_plus_clinical": True, "overlap_length": 10},
            {"feature_type": "exon", "transcript_id": "T-z", "mane_select": True, "overlap_length": 5},
            {"feature_type": "exon", "transcript_id": "T-a", "mane_select": True, "overlap_length": 5},
        ]
        result = select_primary_annotation(matches)
        self.assertEqual(result.label, "MANE Select")
        self.assertEqual(result.match["transcript_id"], "T-a")

    def test_non_mane_gene_only_and_intergenic_labels(self):
        exon = {"feature_type": "exon", "transcript_id": "T1", "intersection_type": "exon", "mane_select": False}
        self.assertEqual(select_primary_annotation([exon]).label, "non-MANE fallback")
        self.assertEqual(select_primary_annotation([{"feature_type": "gene", "gene_id": "G1"}]).label, "gene-only overlap")
        self.assertEqual(select_primary_annotation([]).label, "no annotation")


if __name__ == "__main__":
    unittest.main()
