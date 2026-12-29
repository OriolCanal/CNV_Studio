import json
import unittest
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError

from app.services.coordinates import ApiInterval
from app.services.genome_coords_client import GenomeCoordsApiV01Codec, GenomeCoordsClient, GenomeCoordsProtocolError


class FixtureCodec:
    contract_version = "test-only-fixture-v1"

    def encode_batch(self, intervals, *, feature_types, mane=None):
        return json.dumps({"queries": [item.interval_id for item in intervals],
                           "feature_types": list(feature_types), "mane": mane}).encode()

    def decode_batch(self, payload, submitted):
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise GenomeCoordsProtocolError("bad test fixture")
        if len(payload["results"]) != len(submitted):
            raise GenomeCoordsProtocolError("response/query count mismatch")
        return payload["results"]

    def encode_single(self, interval):
        return {"chromosome": interval.contig, "start": interval.start,
                "end": interval.end, "assembly": interval.assembly}

    def decode_single(self, payload):
        return payload


class FakeResponse:
    def __init__(self, body):
        self.body = BytesIO(body)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def read(self, size=-1):
        return self.body.read(size)


class GenomeCoordsClientTests(unittest.TestCase):
    def test_api_v01_codec_matches_openapi_batch_envelope_and_echo_validation(self):
        codec = GenomeCoordsApiV01Codec()
        interval = ApiInterval("row-1", "chr1", 100, 100, "GRCh38")
        body = json.loads(codec.encode_batch([interval], feature_types=("gene", "transcript")))
        self.assertEqual(body, {"queries": [{
            "chrom": "chr1", "start": 100, "end": 100, "assembly": "grch38",
            "feature_types": ["gene", "transcript"],
        }]})
        response = [{
            "query": {"chrom": "chr1", "start": 100, "end": 100, "assembly": "grch38"},
            "matches": [{"source": "transcript", "feature_type": "transcript",
                         "intersection_type": "interval_inside_feature", "mane_select": 0,
                         "mane_plus_clinical": 1}],
        }]
        matches = codec.decode_batch(response, [interval])
        self.assertFalse(matches[0][0]["mane_select"])
        self.assertTrue(matches[0][0]["mane_plus_clinical"])
        with self.assertRaises(GenomeCoordsProtocolError):
            codec.decode_batch([{"query": {"chrom": "chr2"}, "matches": []}], [interval])

    def test_batch_transport_retries_429_and_preserves_query_order(self):
        requests, delays = [], []

        def opener(request, timeout):
            requests.append((request, timeout))
            if len(requests) == 1:
                headers = Message()
                headers["Retry-After"] = "0"
                raise HTTPError(request.full_url, 429, "rate limited", headers, BytesIO())
            body = json.loads(request.data)
            response = json.dumps({"results": [[{"feature_type": "gene", "id": query}]
                                                for query in body["queries"]]}).encode()
            return FakeResponse(response)

        client = GenomeCoordsClient("http://mock.local", FixtureCodec(), retries=1,
                                    sleep=delays.append, random_uniform=lambda low, high: 0,
                                    opener=opener)
        intervals = [ApiInterval("i1", "chr1", 1, 1, "GRCh38"),
                     ApiInterval("i2", "chr1", 2, 4, "GRCh38")]
        result = client.coordinates_batch(intervals)
        self.assertEqual(len(requests), 2)
        self.assertEqual([item[0]["id"] for item in result], ["i1", "i2"])
        self.assertEqual(delays, [0.0])


if __name__ == "__main__":
    unittest.main()
