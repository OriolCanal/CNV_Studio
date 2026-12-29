# Local interval annotation workflow

Phase 4 runs GATK `AnnotateIntervals` through Nextflow's local executor. It
does not submit to SLURM. The administrator must choose and configure the local
GATK version/image, assembly reference FASTA, sequence dictionary, optional
assembly-compatible mappability and segmental-duplication BED tracks, and CPU,
memory, wall-time, queue-size and process-concurrency limits. No scientific
track values or resource ceilings are selected by this repository.

## Development-only mock run

This command uses only the clearly labeled fixture under `workflows/tests` and
does not invoke GATK or produce real scientific annotations:

```bash
NXF_OFFLINE=true nextflow run workflows/interval_design.nf \
  -profile mock \
  --mock_annotation_tsv workflows/tests/mock_gatk_annotated.tsv \
  --outdir /tmp/cnv-interval-annotation-mock \
  -work-dir /tmp/cnv-interval-annotation-work
```

It publishes `annotated_intervals.tsv`, `gatk.log`, `gatk-version.txt`,
`workflow-manifest.json`, `nextflow.trace`, `nextflow-report.html` and
`nextflow-timeline.html` under the selected output directory.

## Real local run

First export the database connection and Flask app using the README setup. For
the selected design version, export an interval list and stable-ID mapping:

```bash
flask prepare-gatk-input DESIGN_VERSION_ID --outdir /local/path/design-input
```

Review that the interval list uses the expected sequence dictionary and that
the reference and any tracks match the design assembly. Then set every
resource limit explicitly. Values below are placeholders; replace them with
administrator-approved local values:

```bash
nextflow run workflows/interval_design.nf \
  -profile apptainer \
  --interval_list /local/path/design-input/intervals.interval_list \
  --reference /local/path/reference.fa \
  --gatk_image /local/path/gatk-image.sif \
  --cpus REPLACE_WITH_LOCAL_CPU_LIMIT \
  --memory REPLACE_WITH_LOCAL_MEMORY_LIMIT \
  --time REPLACE_WITH_LOCAL_WALL_TIME_LIMIT \
  --max_forks REPLACE_WITH_LOCAL_PROCESS_LIMIT \
  --queue_size REPLACE_WITH_LOCAL_QUEUE_LIMIT \
  --outdir /local/path/design-output \
  -work-dir /local/path/nextflow-work
```

Choose `-profile docker` only when Docker is installed and available to the
local account. Ensure the selected runtime can read the local reference and
track paths; configure its local bind mounts as required. `-profile local`
does not activate a container runtime and is appropriate only if the matching
GATK executable is intentionally installed on the host. Do not run real mode
until the GATK version and image digest are recorded and the selected
`AnnotateIntervals` options have been checked against that version.

Optional tracks can be passed as `--mappability_track /path/to/track.bed.gz`
and `--segmental_duplication_track /path/to/track.bed`. The mappability track
must be appropriate for the assembly and read length. If using a mappability
track, also supply its read length when importing provenance. Omitting either
track leaves its values null and marked unavailable.

After the workflow exits successfully, import and reconcile the output against
the exact interval list generated for the design version:

```bash
flask import-gatk-annotation DESIGN_VERSION_ID \
  /local/path/design-input/intervals.interval_list \
  /local/path/design-output/annotated_intervals.tsv \
  --gatk-version 'REPLACE_WITH_RECORDED_GATK_VERSION' \
  --nextflow-version 'REPLACE_WITH_RECORDED_NEXTFLOW_VERSION' \
  --manifest /local/path/design-output/workflow-manifest.json
```

Add `--mappability-track PATH --mappability-read-length N` and/or
`--segmental-duplication-track PATH` only when those exact tracks were passed
to GATK. The importer validates every output row against the design's
coordinates, stores checksums and provenance, and fails on unexpected,
duplicate or missing rows.

GenomeCoordsAPI annotations are merged only after their run is complete. If a
completed API run exists, supply it; otherwise omit the option and the merged
TSV explicitly reports API annotation as `not_run`:

```bash
flask merge-interval-annotations GATK_RUN_ID \
  --api-run-id API_RUN_ID \
  --output /local/path/design-output/merged-interval-annotations.tsv
```

The workflow and database commands run outside Flask HTTP request handlers.
GATK workflow usage follows the official
[AnnotateIntervals documentation](https://gatk.broadinstitute.org/hc/en-us/articles/30332028207515-AnnotateIntervals).
