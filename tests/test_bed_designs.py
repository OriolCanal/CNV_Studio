import tempfile
import unittest
from pathlib import Path

from app.services.bed_designs import BedValidationError, load_reference_assets, normalize_contig, parse_bed


class BedValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bed = self.root / "targets.bed"
        self.bed.write_text(
            "# fixture\nchr1\t0\t10\tfirst\tA\n"
            "1\t5\t15\tsecond\tB\n"
            "chr1\t5\t15\tduplicate\tC\n"
            "chrMT\t99\t100\tmito\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_dictionary_assets_validate_and_aliases_preserve_source(self):
        fasta = self.root / "ref.fa"
        fai = self.root / "ref.fa.fai"
        dictionary = self.root / "ref.dict"
        fasta.write_text(">chr1\nN\n>chrM\nN\n", encoding="utf-8")
        fai.write_text("chr1\t1000\t0\t50\t51\nchrM\t100\t10\t50\t51\n", encoding="utf-8")
        dictionary.write_text("@HD\tVN:1.6\n@SQ\tSN:chr1\tLN:1000\n@SQ\tSN:chrM\tLN:100\n", encoding="utf-8")
        _, contigs = load_reference_assets({"fasta": fasta, "fai": fai, "dict": dictionary})
        rows, report = parse_bed(self.bed, contigs)
        self.assertEqual(rows[0]["original_contig"], "chr1")
        self.assertEqual(rows[0]["interval_id"], "row-000000002")
        self.assertEqual(rows[-1]["contig"], "chrM")
        self.assertEqual(report["duplicate_count"], 1)
        self.assertEqual(report["overlap_count"], 3)
        self.assertEqual(normalize_contig("1", contigs), "chr1")

    def test_rejects_bad_coordinates_unknown_contig_and_compression(self):
        for contents, expected in (
            ("chr1\t3\t3\n", "end must be greater"),
            ("chrUn\t0\t1\n", "absent from the reference"),
            ("chr1\t0\t1001\n", "exceeds chr1 length"),
        ):
            path = self.root / "invalid.bed"
            path.write_text(contents, encoding="utf-8")
            with self.subTest(contents=contents), self.assertRaisesRegex(BedValidationError, expected):
                parse_bed(path, {"chr1": 1000})
        zipped = self.root / "compressed.bed"
        zipped.write_bytes(b"\x1f\x8bnot-a-bed")
        with self.assertRaisesRegex(BedValidationError, "uncompressed BED"):
            parse_bed(zipped, {"chr1": 1000})


if __name__ == "__main__":
    unittest.main()
