from dataclasses import dataclass


@dataclass(frozen=True)
class PrimaryAnnotation:
    label: str
    match: dict | None


def _truth(value):
    return value is True or value == 1 or (isinstance(value, str) and value.lower() in {"true", "1", "yes"})


def select_primary_annotation(matches):
    """Select a transparent summary annotation while retaining all input matches."""
    transcripts = [match for match in matches if str(match.get("feature_type", "")).lower() in {"transcript", "exon", "cds", "utr", "five_prime_utr", "three_prime_utr", "start_codon", "stop_codon"}]
    mane_select = [match for match in transcripts if _truth(match.get("mane_select"))]
    mane_clinical = [match for match in transcripts if _truth(match.get("mane_plus_clinical"))]
    exonic = [match for match in transcripts if str(match.get("feature_type", "")).lower() == "exon" or "exon" in str(match.get("intersection_type", "")).lower()]

    def tie_key(match):
        try:
            overlap = int(match.get("overlap_length") or 0)
        except (TypeError, ValueError):
            overlap = 0
        return (-overlap, str(match.get("transcript_id") or ""), str(match.get("exon_id") or ""))

    if mane_select:
        return PrimaryAnnotation("MANE Select", sorted(mane_select, key=tie_key)[0])
    if mane_clinical:
        return PrimaryAnnotation("MANE Plus Clinical", sorted(mane_clinical, key=tie_key)[0])
    if exonic:
        return PrimaryAnnotation("non-MANE fallback", sorted(exonic, key=tie_key)[0])
    genes = [match for match in matches if str(match.get("feature_type", "")).lower() == "gene" or match.get("gene_id")]
    if genes:
        return PrimaryAnnotation("gene-only overlap", sorted(genes, key=tie_key)[0])
    return PrimaryAnnotation("no annotation", None)
