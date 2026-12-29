import json
import random
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

from app.services.coordinates import ApiInterval

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
DEFAULT_FEATURE_TYPES = (
    "gene", "transcript", "exon", "CDS", "five_prime_UTR", "three_prime_UTR",
    "start_codon", "stop_codon",
)


class GenomeCoordsProtocolError(ValueError):
    pass


class GenomeCoordsApiV01Codec:
    """Codec for the local Genomics Annotation API OpenAPI version 0.1.0."""

    contract_version = "0.1.0"

    def _query(self, interval, feature_types):
        return {
            "chrom": interval.contig,
            "start": interval.start,
            "end": interval.end,
            "assembly": interval.assembly.lower(),
            "feature_types": list(feature_types),
        }

    def encode_batch(self, intervals: list[ApiInterval], *, feature_types, mane=None) -> bytes:
        queries = []
        for interval in intervals:
            query = self._query(interval, feature_types)
            # Keep this explicit: main annotation requests must include non-MANE
            # candidates for the documented fallback policy.
            if mane is not None:
                query["mane"] = mane
            queries.append(query)
        return json.dumps({"queries": queries}, separators=(",", ":")).encode()

    def decode_batch(self, payload: object, submitted: list[ApiInterval]) -> list[list[dict]]:
        if not isinstance(payload, list):
            raise GenomeCoordsProtocolError("API batch response must be a JSON array")
        if len(payload) != len(submitted):
            raise GenomeCoordsProtocolError(
                f"API returned {len(payload)} results for {len(submitted)} queries"
            )
        results = []
        for index, (item, interval) in enumerate(zip(payload, submitted, strict=True)):
            if not isinstance(item, dict) or not isinstance(item.get("query"), dict):
                raise GenomeCoordsProtocolError(f"Batch result {index} has no echoed query object")
            query = item["query"]
            if (query.get("chrom") != interval.contig or query.get("start") != interval.start
                    or query.get("end") != interval.end
                    or str(query.get("assembly", "")).lower() != interval.assembly.lower()):
                raise GenomeCoordsProtocolError(f"Batch result {index} does not correspond to submitted interval {interval.interval_id}")
            matches = item.get("matches")
            if not isinstance(matches, list):
                raise GenomeCoordsProtocolError(f"Batch result {index} has no matches array")
            normalized = []
            for match in matches:
                if not isinstance(match, dict):
                    raise GenomeCoordsProtocolError(f"Batch result {index} contains a non-object match")
                normalized.append({
                    **match,
                    "mane_select": self._nullable_flag(match.get("mane_select")),
                    "mane_plus_clinical": self._nullable_flag(match.get("mane_plus_clinical")),
                })
            results.append(normalized)
        return results

    @staticmethod
    def _nullable_flag(value):
        if value is None:
            return None
        if value in (0, False, "0", "false", "False"):
            return False
        if value in (1, True, "1", "true", "True"):
            return True
        raise GenomeCoordsProtocolError(f"Invalid MANE flag value: {value!r}")

    def encode_single(self, interval: ApiInterval):
        query = self._query(interval, DEFAULT_FEATURE_TYPES)
        query["feature_types"] = ",".join(DEFAULT_FEATURE_TYPES)
        return query

    def decode_single(self, payload: object):
        if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
            raise GenomeCoordsProtocolError("Single-coordinate response must be an array of match objects")
        return payload


def genome_coords_api_v01_codec():
    return GenomeCoordsApiV01Codec()


class GenomeCoordsCodec(Protocol):
    """Versioned adapter for the API's concrete request/response JSON schema."""

    contract_version: str

    def encode_batch(self, intervals: list[ApiInterval], *, feature_types, mane=None) -> bytes: ...
    def decode_batch(self, payload: object, submitted: list[ApiInterval]) -> list[list[dict]]: ...
    def encode_single(self, interval: ApiInterval) -> dict: ...
    def decode_single(self, payload: object) -> object: ...


def parse_retry_after(value, now=None):
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            return max(0.0, (date - (now or datetime.now(timezone.utc))).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


class GenomeCoordsClient:
    """Bounded HTTP transport with retry policy; codec owns API JSON details."""

    def __init__(self, base_url, codec, *, timeout=30, retries=4, backoff_base=0.5,
                 backoff_cap=30, max_response_bytes=16 * 1024 * 1024,
                 sleep=time.sleep, random_uniform=random.uniform, opener=urlopen,
                 feature_types=DEFAULT_FEATURE_TYPES):
        self.base_url = base_url.rstrip("/") + "/"
        self.codec = codec
        self.timeout = float(timeout)
        self.retries = int(retries)
        self.backoff_base = float(backoff_base)
        self.backoff_cap = float(backoff_cap)
        self.max_response_bytes = int(max_response_bytes)
        self.sleep = sleep
        self.random_uniform = random_uniform
        self.opener = opener
        self.feature_types = tuple(feature_types)

    def _request_json(self, path, *, method, body=None, query=None):
        url = urljoin(self.base_url, path.lstrip("/"))
        if query:
            url += "?" + urlencode(query)
        data = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = Request(url, data=data, headers=headers, method=method)
        for attempt in range(self.retries + 1):
            retry_after = None
            try:
                with self.opener(request, timeout=self.timeout) as response:
                    payload = response.read(self.max_response_bytes + 1)
                    if len(payload) > self.max_response_bytes:
                        raise GenomeCoordsProtocolError("GenomeCoordsAPI response exceeds configured size limit")
                    try:
                        return json.loads(payload)
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise GenomeCoordsProtocolError("GenomeCoordsAPI returned invalid JSON") from exc
            except HTTPError as exc:
                if exc.code not in RETRYABLE_STATUS or attempt >= self.retries:
                    raise
                retry_after = parse_retry_after(exc.headers.get("Retry-After"))
            except (TimeoutError, URLError, ConnectionError) as exc:
                if attempt >= self.retries:
                    raise
            delay = min(self.backoff_cap, self.backoff_base * (2 ** attempt))
            delay = retry_after if retry_after is not None else delay + self.random_uniform(0, delay * 0.25)
            self.sleep(delay)
        raise RuntimeError("unreachable retry loop")

    def coordinates(self, interval):
        query = self.codec.encode_single(interval)
        payload = self._request_json("coordinates", method="GET", query=query)
        return self.codec.decode_single(payload)

    def coordinates_batch(self, intervals):
        if not intervals:
            return []
        # No MANE-only restriction: retain non-MANE fallback matches.
        body = json.loads(self.codec.encode_batch(intervals, feature_types=self.feature_types, mane=None))
        payload = self._request_json("coordinates/batch", method="POST", body=body)
        decoded = self.codec.decode_batch(payload, intervals)
        if len(decoded) != len(intervals):
            raise GenomeCoordsProtocolError(
                f"Batch response item count {len(decoded)} does not match submitted query count {len(intervals)}"
            )
        return decoded
