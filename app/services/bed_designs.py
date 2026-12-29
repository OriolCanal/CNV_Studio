import hashlib
import heapq
import re
from collections import defaultdict
from pathlib import Path
from uuid import uuid4

from app.extensions import db
from app.models import Interval, IntervalDesign, IntervalDesignVersion

INTEGER = re.compile(r"^[0-9]+$")
CHROM_PREFIX = re.compile(r"^chr", re.IGNORECASE)


class BedValidationError(ValueError):
    def __init__(self, message, report=None):
        super().__init__(message)
        self.report = report or {}


def sha256_file(path, chunk_size=1024 * 1024):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def load_reference_assets(paths):
    missing = [key for key in ("fasta", "fai", "dict") if not paths.get(key)]
    if missing:
        raise BedValidationError("Reference assets are not configured: " + ", ".join(missing))
    resolved = {key: Path(value).expanduser().resolve() for key, value in paths.items()}
    for key, path in resolved.items():
        if not path.is_file():
            raise BedValidationError(f"Configured reference {key} file is not readable: {path}")
    fai = {}
    with resolved["fai"].open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            fields = line.rstrip("\n").split("\t")
            if len(fields) < 2 or not INTEGER.fullmatch(fields[1]):
                raise BedValidationError(f"Malformed FAI line {line_number}")
            fai[fields[0]] = int(fields[1])
    dictionary = {}
    with resolved["dict"].open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.startswith("@SQ\t"):
                continue
            fields = dict(part.split(":", 1) for part in line.rstrip("\n").split("\t")[1:] if ":" in part)
            if "SN" not in fields or "LN" not in fields or not INTEGER.fullmatch(fields["LN"]):
                raise BedValidationError(f"Malformed sequence dictionary @SQ line {line_number}")
            dictionary[fields["SN"]] = int(fields["LN"])
    if not dictionary:
        raise BedValidationError("Sequence dictionary has no @SQ records")
    if fai != dictionary:
        raise BedValidationError("FAI and sequence dictionary contigs/lengths do not match")
    return resolved, dictionary


def normalize_contig(name, dictionary):
    if name in dictionary:
        return name
    no_prefix = CHROM_PREFIX.sub("", name, count=1)
    candidates = [no_prefix, "chr" + no_prefix]
    mitochondrial = no_prefix.upper() in {"M", "MT"}
    if mitochondrial:
        candidates.extend(["M", "MT", "chrM", "chrMT"])
    for candidate in candidates:
        if candidate in dictionary:
            return candidate
    return None


def parse_bed(path, dictionary):
    rows = []
    duplicate_keys = set()
    duplicate_count = 0
    by_contig = defaultdict(list)
    with open(path, "rb") as raw:
        prefix = raw.read(8)
    if prefix.startswith((b"\x1f\x8b", b"BZh", b"PK\x03\x04", b"\xfd7zXZ\x00", b"\x28\xb5\x2f\xfd")):
        raise BedValidationError("Compressed BED input is not supported; upload an uncompressed BED")
    try:
        handle = open(path, encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise BedValidationError("BED must be UTF-8 text") from exc
    try:
      with handle:
        for source_row, line in enumerate(handle, 1):
            raw_line = line.rstrip("\r\n")
            if not raw_line or raw_line.startswith("#") or raw_line.startswith("track ") or raw_line.startswith("browser "):
                continue
            fields = raw_line.split("\t")
            if len(fields) < 3:
                raise BedValidationError(f"BED row {source_row}: expected at least 3 tab-separated columns")
            if not INTEGER.fullmatch(fields[1]) or not INTEGER.fullmatch(fields[2]):
                raise BedValidationError(f"BED row {source_row}: start and end must be non-negative integers")
            start0, end0 = int(fields[1]), int(fields[2])
            if end0 <= start0:
                raise BedValidationError(f"BED row {source_row}: end must be greater than start")
            contig = normalize_contig(fields[0], dictionary)
            if contig is None:
                raise BedValidationError(f"BED row {source_row}: contig {fields[0]!r} is absent from the reference dictionary")
            if len(fields[0]) > 128:
                raise BedValidationError(f"BED row {source_row}: contig name exceeds 128 characters")
            if len(fields) > 3 and len(fields[3]) > 512:
                raise BedValidationError(f"BED row {source_row}: interval name exceeds 512 characters")
            if end0 > dictionary[contig]:
                raise BedValidationError(f"BED row {source_row}: end {end0} exceeds {contig} length {dictionary[contig]}")
            row = {
                "interval_id": f"row-{source_row:09d}", "source_row": source_row,
                "original_contig": fields[0], "contig": contig, "start0": start0,
                "end0": end0, "name": fields[3] if len(fields) > 3 else None,
                "extra_columns": fields[4:], "original_line": raw_line,
                "length": end0 - start0,
            }
            key = (contig, start0, end0)
            if key in duplicate_keys:
                duplicate_count += 1
            else:
                duplicate_keys.add(key)
            by_contig[contig].append(row)
            rows.append(row)
    except UnicodeDecodeError as exc:
        raise BedValidationError("BED must be UTF-8 text") from exc
    if not rows:
        raise BedValidationError("BED contains no intervals")

    overlap_count = 0
    overlap_examples = []
    for contig, intervals in by_contig.items():
        active = []
        for row in sorted(intervals, key=lambda item: (item["start0"], item["end0"], item["source_row"])):
            while active and active[0][0] <= row["start0"]:
                heapq.heappop(active)
            overlap_count += len(active)
            if active and len(overlap_examples) < 10:
                overlap_examples.append({"contig": contig, "source_row": row["source_row"], "overlaps_active_count": len(active)})
            heapq.heappush(active, (row["end0"], row["source_row"]))
    contig_order = {name: index for index, name in enumerate(dictionary)}
    rows.sort(key=lambda item: (contig_order[item["contig"]], item["start0"], item["end0"], item["source_row"]))
    for interval_order, row in enumerate(rows, 1):
        row["interval_order"] = interval_order
    report = {
        "interval_count": len(rows), "duplicate_count": duplicate_count,
        "overlap_count": overlap_count, "overlap_examples": overlap_examples,
        "warnings": ([f"Found {duplicate_count} exact duplicate interval rows."] if duplicate_count else []) +
                    ([f"Found {overlap_count} overlapping interval pairs; overlaps were preserved."] if overlap_count else []),
    }
    return rows, report


def create_design_version(*, project_id, user_id, name, description, assembly,
                          upload_path, source_filename, reference_paths, data_root):
    if assembly not in {"GRCh37", "GRCh38"}:
        raise BedValidationError("Assembly must be GRCh37 or GRCh38")
    resolved_assets, dictionary = load_reference_assets(reference_paths)
    rows, report = parse_bed(upload_path, dictionary)
    bed_hash = sha256_file(upload_path)
    asset_metadata = {
        key: {"path": str(path), "sha256": sha256_file(path)}
        for key, path in resolved_assets.items()
    }
    design = IntervalDesign.query.filter_by(project_id=project_id, name=name).one_or_none()
    if design is None:
        design = IntervalDesign(project_id=project_id, name=name, description=description, created_by_id=user_id)
        db.session.add(design)
        db.session.flush()
    version_number = (db.session.query(db.func.max(IntervalDesignVersion.version))
                      .filter_by(design_id=design.id).scalar() or 0) + 1
    version_id = str(uuid4())
    target_dir = Path(data_root) / "projects" / project_id / "designs" / design.id / f"v{version_number}"
    target_dir.mkdir(parents=True, exist_ok=False)
    original_path = target_dir / "original.bed"
    normalized_path = target_dir / "normalized.bed"
    with open(upload_path, "rb") as source, original_path.open("wb") as destination:
        while chunk := source.read(1024 * 1024):
            destination.write(chunk)
    with normalized_path.open("w", encoding="utf-8", newline="\n") as output:
        for row in rows:
            columns = [row["contig"], str(row["start0"]), str(row["end0"])]
            if row["name"] is not None or row["extra_columns"]:
                columns.append(row["name"] or ".")
                columns.extend(row["extra_columns"])
            output.write("\t".join(columns) + "\n")
    normalized_hash = sha256_file(normalized_path)
    version = IntervalDesignVersion(
        id=version_id, design_id=design.id, version=version_number, assembly=assembly,
        source_filename=Path(source_filename).name, original_bed_uri=str(original_path),
        normalized_bed_uri=str(normalized_path), bed_sha256=bed_hash,
        normalized_sha256=normalized_hash, reference_assets=asset_metadata,
        interval_count=len(rows), duplicate_count=report["duplicate_count"],
        overlap_count=report["overlap_count"], validation_report=report,
    )
    db.session.add(version)
    db.session.flush()
    for start in range(0, len(rows), 1000):
        db.session.bulk_insert_mappings(Interval, [
            {"id": str(uuid4()), "design_version_id": version_id, **row}
            for row in rows[start:start + 1000]
        ])
    db.session.commit()
    return design, version, report
