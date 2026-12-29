from dataclasses import dataclass


@dataclass(frozen=True)
class ApiInterval:
    interval_id: str
    contig: str
    start: int
    end: int
    assembly: str


def bed_to_api_interval(interval, assembly):
    """Convert BED 0-based half-open coordinates to API 1-based inclusive."""
    if interval.start0 < 0 or interval.end0 <= interval.start0:
        raise ValueError("Invalid BED interval coordinates")
    return ApiInterval(
        interval_id=interval.interval_id,
        contig=interval.contig,
        start=interval.start0 + 1,
        end=interval.end0,
        assembly=assembly,
    )
