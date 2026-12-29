# CNV Model Management Web Application
## Codex implementation specification and phased delivery plan

**Document purpose:** This is the implementation brief for Codex. It describes the target architecture, scientific workflows, data model, user experience, scalability requirements, and an incremental development plan. Implement one phase at a time; do not attempt to build the entire platform in a single change.

**Initial technology stack**

- Backend: Python, Flask, Flask-Jinja2, SQLAlchemy, Alembic.
- Frontend: Jinja templates, HTML/CSS, vanilla JavaScript or small focused JS modules. Use a reusable charting library rather than building chart primitives from scratch.
- Database: PostgreSQL for application metadata and searchable interval annotations.
- Workflow engine: Nextflow.
- HPC scheduler: SLURM through Nextflow's SLURM executor.
- Scientific tools: GATK, Picard and command-line utilities, deployed through pinned containers (Docker where available; Apptainer/Singularity on HPC where required). Do not require a Conda environment as the application runtime.
- Large scientific artifacts: filesystem/shared HPC storage initially; retain native HDF5 outputs and use chunked, columnar or array-based derived stores where needed.

---

# 1. Product vision and scope

Build a web application that manages genomic interval designs, annotates and inspects their intervals, ingests BAM/CRAM batches, performs sample-level sequencing QC, lets users build reusable sample groups, and creates CNV models using pluggable caller implementations.

The first supported caller will be **GATK-gCNV**. The design must permit future callers (for example, another read-depth caller) without rewriting the project, interval, sample, group, workflow, or results-management layers.

The application must be designed for both small targeted panels and exome designs containing at least **300,000 intervals**. A 300,000-interval design must be fully analysable and queryable, but the browser must never be required to render all records as individual DOM elements or receive the entire coverage matrix in one response.

## 1.1 Main user journey

1. A user creates a project and uploads a BED file.
2. The user specifies the reference assembly (`GRCh37` or `GRCh38`) and the required reference assets.
3. The application validates and versions the BED, assigning a stable identifier to every interval.
4. A Nextflow workflow is queued. It:
   - converts and validates the interval representation for downstream tools;
   - annotates each interval using GenomeCoordsAPI;
   - runs GATK `AnnotateIntervals` for GC content and, when supplied, mappability and segmental-duplication content;
   - validates and merges the resulting annotations into a versioned interval design.
5. The user inspects the design through summary plots, genomic-position plots, filters, and an interval table.
6. The user uploads one or more BAM/CRAM batches, or registers BAM/CRAM files already present in an approved HPC storage location.
7. A Nextflow workflow validates each file, calculates QC metrics, and runs GATK `CollectReadCounts` for the design. It then calculates sample correlations, PCA, and an NGS-derived sex-chromosome/karyotype estimate where the design contains sufficient information.
8. The user creates multiple named sample groups. A sample may belong to more than one group unless the user explicitly configures a restriction.
9. The user selects a group and creates one or more CNV models with a caller and a saved caller configuration.
10. A Nextflow workflow creates the model on SLURM. The user inspects the model, per-sample calls, interval-level data, segments, and QC outputs.

## 1.2 Core entities and concepts

- **Project:** workspace that owns interval designs, samples, groups, models and workflow runs.
- **Interval design:** immutable, versioned representation of a BED target set, reference assembly, and all interval annotations.
- **Interval:** one stable row from the original BED, identified independently of its gene/transcript annotations.
- **Interval annotation:** one or more feature matches returned by GenomeCoordsAPI, plus GATK interval annotations.
- **Sample:** biological/sample identifier and associated sequencing files and metadata.
- **Batch:** one ingestion event containing one or more BAM/CRAM files.
- **Coverage artifact:** `CollectReadCounts` output and derived coverage data for a sample against a specific interval-design version.
- **Sample group:** user-defined selection of samples. Groups can overlap.
- **CNV model:** immutable record of a caller, interval design, sample-group snapshot, parameters, versions, outputs and QC.
- **Workflow run:** durable record of a Nextflow invocation and its SLURM tasks.
- **Caller plugin:** an implementation of a stable interface for validating inputs, preparing parameters, launching a workflow and parsing results.

---

# 2. Architectural principles

## 2.1 Separate the web application from workflow execution

Flask must never execute a long-running bioinformatics workflow inside an HTTP request. A web request should validate the request, persist a job record and return immediately with a job identifier. A separate **workflow-runner/scheduler service** reads queued jobs from PostgreSQL, enforces global concurrency limits, launches Nextflow from an HPC login/control node, records the Nextflow session, and updates job status.

Nextflow submits individual tasks to SLURM using `process.executor = 'slurm'`. SLURM remains responsible for task scheduling, resource allocation, partitions, priorities and cluster-level limits.

The application-level queue and SLURM queue solve different problems:

- `max_active_workflows`: number of Nextflow workflow runs the web application may launch concurrently.
- `executor.queueSize`: number of Nextflow tasks that may be submitted to the executor/in flight for a workflow.
- `process.maxForks`: maximum concurrent tasks for a given Nextflow process (or process label).
- SLURM partition/QOS/account limits: final cluster-side resource and concurrency enforcement.

Expose these settings separately in the administration interface. Do not label all of them simply as “maximum jobs”.

## 2.2 Keep large scientific data out of ordinary request payloads

PostgreSQL stores metadata, job state, searchable annotations, configuration and artifact references. It must not be used as a simplistic store for every base-depth value or every cell of a large sample-by-interval matrix.

Retain original GATK HDF5 count files as immutable scientific artifacts. Add a `CoverageMatrixStore` abstraction that can read HDF5 and, where useful, materialize chunked derived matrices (for example, Zarr or chunked HDF5) for repeated visualization and PCA/correlation calculations. Store chart summaries/tiles in Parquet or another columnar format. The storage interface must allow the backing implementation to change without changing Flask routes or templates.

## 2.3 Version everything that affects scientific results

A workflow result must be reproducible. Store at least:

- original input filename, file size, checksum and upload/registration time;
- reference assembly and reference FASTA/index/dictionary identity;
- BED file checksum, normalized interval list checksum and interval-design version;
- GenomeCoordsAPI base URL, API schema/contract version if available, request settings and annotation timestamp;
- mappability and segmental-duplication track identity/checksum, including read length for mappability;
- GATK, Picard, Nextflow and container image versions/digests;
- workflow repository revision and pipeline version;
- selected sample IDs and a frozen group-membership snapshot;
- caller name/version, caller parameters and resource profile;
- output artifact paths/checksums and workflow logs.

Never silently change an existing design or model when an input file is replaced. Create a new version.

## 2.4 Stable interval identity and strict ordering

Every BED row must receive a stable `interval_id` within a design version. Keep:

- original BED row number;
- original chromosome string;
- original `start0` and `end0`;
- normalized chromosome/contig name;
- normalized coordinate representation;
- interval name and all extra BED columns;
- interval length and sort order.

Do not identify an interval by gene symbol or coordinates alone. Duplicate BED intervals may exist and must be detected and handled explicitly, not silently collapsed. Overlapping intervals must be preserved unless an explicit downstream transformation is recorded.

GATK count files and caller inputs must be checked against the exact interval list and ordering expected by the relevant workflow. A sample whose count file was produced against a different interval-design version must not be accepted into a model merely because the number of intervals is the same.

## 2.5 Coordinate conventions must be explicit

BED uses **0-based, half-open** coordinates (`[start0, end0)`). The GenomeCoordsAPI contract supplied for this project specifies 1-based coordinates. Assuming the API's `end` is inclusive, convert each BED interval as:

- API `start = BED start0 + 1`
- API `end = BED end0`

Example: BED `chr1 99 100` represents the single base at 1-based position 100 and must be queried as `start=100,end=100`.

Keep the original BED coordinates unchanged. Store the converted values separately or derive them in one shared coordinate utility. Add unit and integration tests for one-base intervals, boundaries, chromosome aliases, and assembly-specific reference checks. Confirm the API's inclusive-end behavior against its implementation/OpenAPI contract before production use; do not duplicate conversion logic throughout the codebase.

---

# 3. Recommended system architecture

## 3.1 Components

### A. Flask web application

Responsibilities:

- authentication and role-based authorization;
- project, design, sample, batch, group and model management;
- input validation and upload/registration endpoints;
- interval search and paginated data APIs;
- workflow submission, status display, log access and cancellation requests;
- charts, tables and results pages rendered through Jinja templates.

Recommended structure:

```text
app/
  __init__.py                 # application factory
  config.py
  extensions.py               # SQLAlchemy, migrations, login, etc.
  models/                     # SQLAlchemy models
  blueprints/
    auth/
    projects/
    interval_designs/
    samples/
    batches/
    groups/
    models/
    workflows/
    admin/
    api/
  services/
    bed_validation.py
    coordinate_conversion.py
    genome_coords_client.py
    artifact_store.py
    coverage_matrix_store.py
    workflow_submission.py
    caller_registry.py
    qc_metrics.py
  templates/
  static/
    css/
    js/
```

Use Flask application factory and Blueprints. Keep route functions thin; domain logic belongs in services. Use SQLAlchemy and Alembic migrations.

### B. PostgreSQL

Use PostgreSQL for relational data. Recommended indexes include:

- unique project/design/version constraints;
- `(design_id, interval_order)`;
- `(design_id, contig, start0)`;
- interval overlap index, e.g. a generated `int8range(start0, end0, '[)')` with GiST where range-based overlap queries are needed;
- `(project_id, sample_id)`, `(group_id, sample_id)` and workflow status/time indexes.

Start with a single PostgreSQL database. Avoid prematurely introducing a distributed database.

### C. Scientific artifact storage

Use a configured shared filesystem path visible to the Flask/runner services and HPC compute nodes, or an object-store-compatible abstraction if the deployment uses object storage.

Suggested layout:

```text
DATA_ROOT/
  projects/<project_uuid>/
    designs/<design_uuid>/v<version>/
      input/original.bed
      intervals/normalized.interval_list
      annotations/genome_coords/
      annotations/gatk_annotated_intervals.tsv
      annotations/merged_intervals.parquet
      reports/
    samples/<sample_uuid>/
      batches/<batch_uuid>/input/<sample>.bam
      batches/<batch_uuid>/input/<sample>.bai
      coverage/<design_uuid>/v<version>/collect_read_counts.hdf5
      qc/<batch_uuid>/
    groups/<group_uuid>/
    models/<model_uuid>/
      inputs/
      work/
      outputs/
      reports/
      logs/
```

The actual paths should be generated by the application, not supplied by an untrusted browser field. Support a configurable storage root and approved roots for registering existing HPC files.

### D. Workflow runner

A separate process/service polls PostgreSQL and claims queued work atomically (e.g. `SELECT ... FOR UPDATE SKIP LOCKED`). It must:

- respect `max_active_workflows`;
- create an immutable run directory and parameters JSON;
- launch `nextflow run` without shell-string interpolation;
- record Nextflow session ID, command metadata and log locations;
- capture stdout/stderr and periodically update status;
- recover stale runner leases after a restart;
- use Nextflow resume only when inputs, pipeline version and parameters are compatible;
- prevent two runners from claiming the same workflow.

A small PostgreSQL-backed queue is sufficient for the first version. Redis/Celery can be introduced later if independently queued, non-Nextflow work becomes substantial.

### E. Nextflow pipelines

Keep pipelines outside the Flask package, ideally in a versioned workflow directory or separate repository:

```text
workflows/
  interval_design.nf
  sample_batch_qc.nf
  gatk_gcnv_cohort.nf
  modules/
  subworkflows/
  conf/
```

Use Nextflow DSL2, typed/validated parameters where supported by the selected Nextflow version, process labels, containers, trace/report/timeline outputs and explicit output manifests.

---

# 4. Interval-design creation and annotation

## 4.1 BED upload and validation

The design creation form must request:

- design name and optional description;
- BED file;
- reference assembly (`GRCh37` or `GRCh38`);
- reference FASTA and its `.fai` and sequence dictionary;
- optional mappability track and its read length;
- optional segmental-duplication track;
- GenomeCoordsAPI base URL (default may be configured by the administrator; do not hardcode a deployment-specific localhost URL in source code);
- optional API request/chunk settings.

Validation requirements:

- accept BED3 and valid BED files with additional columns;
- reject malformed coordinates, negative starts, `end <= start`, invalid chromosome names, empty files and unsupported compression;
- detect exact duplicate intervals and overlaps; report counts and examples;
- check contig names and coordinate bounds against the selected reference sequence dictionary;
- record all warnings and validation results;
- normalize chromosome aliases consistently (`1` vs `chr1`, `MT` vs `chrM`) without losing the original name;
- produce a deterministic interval ordering and checksum;
- preserve extra BED columns for display and export.

Do not automatically merge intervals in the user-facing design. If GATK requires a specific interval-list representation or merging behavior, create a derived file and record the transformation.

## 4.2 GenomeCoordsAPI annotation

Use the API contract supplied in the project request:

- `GET /coordinates` for a single interval or diagnostic queries;
- `POST /coordinates/batch` for bulk annotation;
- each query supports the documented chromosome, start, end, range, assembly, feature type, transcript, gene and MANE filters;
- use the returned intersection type information;
- transcript/exon/CDS feature matches may include `mane_select` and `mane_plus_clinical` flags.

### Bulk execution requirements

A design may contain 300,000 intervals. Do not make 300,000 sequential HTTP requests. Implement a client that:

1. converts BED coordinates centrally;
2. submits bounded chunks to `/coordinates/batch`;
3. limits concurrent requests to a configurable value;
4. retries transient network errors, `429` and retryable `5xx` responses with exponential backoff and jitter;
5. respects `Retry-After` when supplied;
6. uses request timeouts and records failed chunks;
7. persists successful chunk results incrementally;
8. is resumable: successful chunks are not repeated after restart;
9. verifies that response items correspond to the submitted queries and retains input order;
10. reports progress (`completed intervals`, `failed intervals`, `total intervals`).

Chunk size, request concurrency, timeout and retry count must be settings, not hardcoded assumptions. The API may have request-body or response-size limits; discover and document them during integration testing.

### Transcript and exon selection policy

Do not throw away overlapping transcript/exon matches. Store all returned matches in a child annotation table so the user can inspect multiple transcripts and exons.

Create a transparent primary annotation policy for interval summaries:

1. Prefer a transcript with `mane_select = 1` when one overlaps the interval.
2. Otherwise prefer a transcript with `mane_plus_clinical = 1`.
3. If no MANE transcript overlaps, select a non-MANE transcript with an exon overlap when available.
4. If there are multiple candidates at the same priority, use a documented deterministic tie-break (for example, greatest overlap length, then transcript ID lexical order). Do not call the fallback transcript “canonical” unless the API explicitly provides that annotation.
5. If the interval overlaps a gene but no transcript/exon, retain the gene overlap and mark transcript/exon annotation as unavailable.
6. If no gene/transcript feature overlaps, mark it as intergenic/no feature rather than inventing a gene.

The interface must distinguish `MANE Select`, `MANE Plus Clinical`, `non-MANE fallback`, `gene-only overlap`, and `no annotation`. Preserve `intersection_type` for every match.

For initial bulk annotation, request all relevant feature types without an API-side MANE restriction so that both MANE and non-MANE candidates are available. The API's `mane=both` option may be used for focused queries, but it should not prevent the application from retrieving non-MANE fallback candidates in the main all-transcript annotation pass. Include gene, transcript, exon, CDS and relevant UTR/codon feature types according to the final API schema.

Store raw API responses or a lossless normalized representation for auditability. Make the API base URL configurable, and use only genomic interval data in these requests; never send BAM contents, sample identifiers or patient metadata to GenomeCoordsAPI.

## 4.3 GATK AnnotateIntervals

Run GATK `AnnotateIntervals` as a Nextflow process using:

- the selected reference FASTA;
- a GATK-compatible interval-list file derived from the validated BED;
- `--interval-merging-rule OVERLAPPING_ONLY`;
- optional `--mappability-track` when a compatible Umap single-read mappability BED is configured;
- optional `--segmental-duplication-track` when a compatible segmental-duplication BED is configured.

Important scientific requirement: GATK can calculate GC content from the reference, but mappability and segmental-duplication annotation require the corresponding external BED tracks. Mappability tracks must be appropriate for the read length and assembly. If a track is not configured, store the value as `NULL`/`not_available`; do not fill it with a fake score.

The pipeline must parse GATK's TSV output and reconcile it to stable interval IDs. Never assume row order without validating coordinates and counts. Check that the input and output interval sets match and report missing/duplicate rows.

## 4.4 Final annotated design

Only mark the design `READY` when all mandatory annotation tasks have completed, or when the user explicitly accepts a documented partial state. Store annotation provenance, warnings and per-source status. Allow export of:

- original BED;
- normalized BED;
- GATK interval list;
- GenomeCoordsAPI annotation TSV/JSON;
- GATK annotated-intervals TSV;
- merged annotated interval table (TSV/Parquet).

---

# 5. Interval exploration and visualization at exome scale

## 5.1 Performance rule

**Never send the complete 300,000-row interval dataset to the browser by default. Never create one DOM row or SVG node per interval for an overview plot.**

Use server-side filtering, pagination, aggregation and downsampling. All endpoints must support a specific design version and return only the fields needed by the requested visualization.

## 5.2 Required views

### A. Design overview

Display:

- total intervals and total unique target bases;
- interval length distribution;
- intervals per chromosome;
- GC-content distribution;
- mappability distribution (when available);
- segmental-duplication distribution (when available);
- percentages/counts of MANE Select, MANE Plus Clinical, non-MANE fallback, gene-only and unannotated intervals;
- annotation completeness and warning summary.

### B. Genomic-position plots

For each selected chromosome, support plots of:

- GC content vs genomic position;
- mappability vs genomic position;
- segmental-duplication score/fraction vs genomic position;
- optional interval length or gene/exon annotation track.

Use a chromosome overview with server-side aggregation or pixel-aware downsampling. When the user zooms into a region, query the underlying full-resolution intervals for only that region.

### C. Distribution and relationship plots

Include:

- histograms/density plots for GC, mappability and segmental duplication;
- GC vs mappability scatter plot;
- mappability vs segmental-duplication scatter plot;
- optional GC vs interval length plot;
- configurable filters and linked selections.

### D. Interval table

The table must support:

- server-side pagination;
- chromosome, coordinate, gene, transcript, exon, MANE class, GC, mappability, segmental duplication and interval-length columns;
- sorting and filters;
- text search by gene/transcript/interval name;
- download of current filtered result;
- interval detail panel showing all transcript/exon matches and annotation provenance.

Use cursor/keyset pagination for large result sets where possible. Do not paginate by loading all rows and slicing them in JavaScript.

### E. Interval filters

At minimum:

- chromosome;
- gene/transcript/exon;
- MANE class;
- GC range;
- mappability range;
- segmental duplication range;
- interval length;
- annotation status.

Provide a clear indication when a metric is unavailable because its source track was not supplied.

## 5.3 Visualization implementation

Use Plotly.js `scattergl` or an equivalent Canvas/WebGL implementation for point plots, but pair it with server-side aggregation/downsampling. Choose one chart library and build reusable chart components. Avoid mixing multiple overlapping chart stacks.

Recommended API patterns:

```text
GET /api/designs/<design_id>/summary
GET /api/designs/<design_id>/intervals?contig=chr1&start=...&end=...&limit=...
GET /api/designs/<design_id>/intervals?filters=...&cursor=...
GET /api/designs/<design_id>/tracks/<metric>?contig=chr1&start=...&end=...&resolution=...
GET /api/designs/<design_id>/distributions/<metric>
GET /api/designs/<design_id>/intervals/<interval_id>
```

The track endpoint should choose a level of detail based on genomic span and requested resolution. Return aggregated bins for broad views and full-resolution interval points for detailed regions. Include the number of underlying intervals per aggregate bin and the aggregation method (mean/median/min/max or fraction) in the response.

Add a synthetic 300,000-interval performance fixture. Define and test response-size and latency budgets in the deployment configuration rather than claiming that a particular speed is guaranteed on all hardware.

---

# 6. BAM/CRAM ingestion and sample QC

## 6.1 Upload and registration

Support two ingestion modes:

1. **Browser upload:** resumable/chunked upload to staging storage, suitable for file sizes supported by the deployment. Validate and assemble chunks server-side.
2. **Register an existing HPC file:** user selects or enters a path under administrator-approved roots. Reject arbitrary filesystem paths and path traversal. The application must not expose arbitrary filesystem browsing.

For BAM/CRAM, support and validate the corresponding BAI/CSI/CRAI index. Run a quick integrity check (e.g. `samtools quickcheck`), inspect headers and read groups, extract sample/library/platform metadata when available, and validate the reference sequence dictionary/contig naming against the selected design. Detect duplicate sample IDs and duplicate file checksums.

A batch may contain one or many files. Record batch-level progress and allow failed samples to be retried without reprocessing successful samples.

## 6.2 Read-count generation

For each BAM/CRAM and selected interval-design version, run GATK `CollectReadCounts` once and retain the HDF5 output. Use the exact interval list and `--interval-merging-rule OVERLAPPING_ONLY` as required by the pipeline configuration. Before accepting the result, validate sample identity, interval count, interval order/coordinates, and reference compatibility.

A new interval-design version requires new read-count files. Do not reuse counts from an incompatible design version.

## 6.3 Required sample metrics

Calculate and persist the following metrics per sample, per design version and per batch/run:

| Metric | Definition / implementation requirement |
|---|---|
| `% bases <30X` | `100 × (1 - PCT_TARGET_BASES_30X)`, using the unique target territory and a documented read/base-quality filtering policy. |
| `% bases <100X` | `100 × (1 - PCT_TARGET_BASES_100X)`, using the same denominator and filters. |
| Mean target coverage | Mean depth over the target territory under the recorded filters. |
| Fold-80 base penalty | Standard target uniformity metric; report its exact tool/output field and denominator. Lower values are generally better; do not silently substitute a custom formula. |
| Sample correlation | Pairwise correlation of normalized autosomal interval counts; exclude chromosome X and Y and intervals failing the configured QC mask. |
| PCA | PCA of normalized autosomal interval counts, with sample-level points, PC variance explained and an interpretable outlier flag. |
| NGS-derived sex-chromosome estimate | Evidence-based estimate such as `XX-like`, `XY-like`, `atypical/uncertain` or `not informative`, with confidence and rationale. Do not treat this as definitive biological sex. |

Prefer a validated target-coverage tool such as Picard/GATK `CollectHsMetrics` for the standard target percentage, mean target coverage and Fold-80 metrics, configured against the same target design. If an alternative implementation is used, validate it against Picard on reference fixtures and document any differences. Ensure overlapping target intervals do not inflate the denominator: metrics should use the unique target territory or another explicitly documented convention.

Record the filters affecting the metrics (e.g. mapping quality, base quality, duplicates, secondary/supplementary alignments, read groups). Metrics from different filter definitions must not be compared as if identical.

## 6.4 Sample correlation

Recommended initial method:

1. read autosomal interval counts only;
2. apply the configured interval mask (for example, exclude intervals removed by `FilterIntervals` or with unusable annotations);
3. normalize library-size/sample-wide differences using a documented method;
4. apply `log2(normalized_count + pseudocount)`;
5. calculate pairwise Pearson correlation by default, with Spearman as an optional sensitivity view;
6. store the method, interval mask, software version and input set.

Display a correlation heatmap and a sample-pair table. For very large batches, allow selecting a subset of samples and avoid rendering an enormous matrix without aggregation or pagination.

## 6.5 PCA and outlier inspection

Use autosomal interval counts only for the default PCA. Apply normalization, log transform, removal of invalid/low-information intervals and a documented feature selection/variance filter. Use a scalable decomposition (e.g. randomized SVD) and record all parameters and selected interval count.

Display PC1 vs PC2 and allow other PC combinations. Show variance explained and sample labels. An outlier rule must be configurable and explainable (e.g. robust distance or median/MAD threshold); flag samples for review but **never automatically delete them from a sample group**.

## 6.6 Sex-chromosome / karyotype inference

The estimate must be explicitly labelled as NGS-derived sex-chromosome/karyotype inference, not a definitive statement of biological sex.

- Use normalized chromosome X and Y read-depth/contig-ploidy evidence relative to autosomes.
- Prefer GATK `DetermineGermlineContigPloidy` output when it is run with a suitable, compatible cohort model and valid priors.
- For a preliminary per-batch QC estimate, a transparent coverage-ratio approach may be used, but its thresholds must be calibrated for the library/capture protocol and stored with the result.
- Return `not_informative` if the BED has insufficient X/Y coverage, especially no informative Y targets, or if the result is low confidence.
- Record X/Y coverage evidence, ploidy/GQ when available, confidence, the method and caveats.
- Do not force a binary classification when evidence supports atypical ploidy, aneuploidy or an uncertain result.

GATK's ploidy model assumes integer germline ploidy states and is not designed to resolve all mosaic or somatic states. Surface low-confidence or atypical results for manual review.

## 6.7 Batch dashboard

For every batch show:

- total uploaded/registered samples;
- validation, QC and count-generation state per sample;
- metric distributions and per-sample table;
- coverage vs Fold-80 scatter plot;
- `% bases <30X` and `% bases <100X` plots;
- correlation heatmap;
- PCA plot with outlier flags;
- sex-chromosome estimate and confidence;
- warnings, failure logs and retry controls.

The user must be able to compare batches generated with the same design and metric configuration, while clearly warning about differences in capture kit, sequencing platform or processing parameters.

---

# 7. Sample groups

Users must be able to create, rename, duplicate and delete sample groups. A sample may belong to multiple groups. Group membership must be editable until a model run snapshots the membership.

Group UI:

- search and filter samples;
- select/deselect samples in bulk;
- filter by batch, QC status, coverage metrics, PCA outlier flag, inferred karyotype and user metadata;
- show group size and a compatibility summary;
- show warnings for low sample count, mixed platform/library/capture kit, inconsistent reference, incomplete read counts or failed QC;
- permit user override with a required note where appropriate.

A model run must use an immutable snapshot of group membership and sample artifact versions. Changes to group membership later must not change an existing model.

GATK gCNV cohort modelling depends on a technically compatible cohort (especially library preparation and capture kit for WES). Display a warning when the group is heterogeneous. Do not silently combine incompatible designs or sequencing protocols.

---

# 8. Caller plug-in architecture

## 8.1 Do not couple the project to GATK-specific database fields

Create a caller registry and a stable interface. Example conceptual interface:

```python
class CNVCallerPlugin(Protocol):
    caller_id: str
    display_name: str
    caller_version: str

    def validate_inputs(self, context) -> ValidationReport: ...
    def build_parameters(self, context, user_config) -> dict: ...
    def build_workflow_request(self, context, parameters) -> WorkflowRequest: ...
    def parse_outputs(self, context, output_manifest) -> ParsedCNVResults: ...
    def get_supported_result_views(self) -> list[str]: ...
```

The application owns the generic project, design, sample, group, workflow and model lifecycle. A caller plugin owns tool-specific validation, parameter schema, pipeline selection, output parsing and caller-specific visualizations.

Store caller settings as validated JSON with a schema/version. Do not allow arbitrary user-entered shell commands or unrestricted Nextflow code in the web interface.

## 8.2 GATK gCNV as the first plugin

The GATK plugin should expose a cohort-model workflow. At minimum, the pipeline should implement and track the appropriate stages for the pinned GATK version:

1. verify that all sample count files use the exact same interval design and compatible reference;
2. run `FilterIntervals` with the cohort count files and the relevant annotated intervals/configuration;
3. run `DetermineGermlineContigPloidy` in COHORT mode with a validated contig-ploidy priors table and the appropriate interval set;
4. run `GermlineCNVCaller` in COHORT mode with the selected count files, filtered intervals and contig-ploidy calls;
5. run `PostprocessGermlineCNVCalls` where required to produce interval/segment VCFs and denoised copy-ratio outputs;
6. collect logs, manifests, versions, metrics and a structured output summary.

The exact arguments and dependency ordering must be verified against the pinned GATK version and official GATK workflow documentation before implementation. Do not invent command-line flags. Keep the pipeline parameters explicit and versioned.

GATK output contains both cohort model parameters and sample-specific calls. Store them as separate artifact classes. Model creation is not complete merely because the command exited with code zero: validate expected output directories/files, sample count, interval count and parseability.

### GATK configuration surface

Expose a curated, validated configuration for:

- GATK container image/version;
- reference assets and assembly;
- contig ploidy priors file/version;
- interval filtering thresholds/settings;
- GermlineCNVCaller inference parameters;
- output prefix;
- CPUs, memory and walltime profiles per process label;
- SLURM partition/account/QOS where permitted;
- maximum concurrent processes for relevant stages.

Provide sensible administrator-defined defaults. Keep advanced parameters available but explain their scientific implications and persist them in the model record.

GATK gCNV models require sequencing-compatible cohorts. Provide an advisory minimum sample count but make it configurable and evidence-based; do not hard-code a universal minimum as a scientific guarantee. Current GATK documentation contains guidance in the tens-to-hundreds range depending on context and has evolved over time.

---

# 9. Model inspection and result visualization

After a model is created, provide a model dashboard and result explorer.

## 9.1 Model overview

Show:

- model ID/name, caller and version;
- interval-design version and reference assembly;
- sample-group snapshot and cohort size;
- model creation time, workflow status and run configuration;
- sample compatibility/QC warnings;
- number of intervals retained/filtered;
- ploidy inference summary;
- model files and artifact manifest;
- links to logs, Nextflow report, timeline and trace.

## 9.2 Per-sample result views

Show at least:

- sample-level CNV call summary;
- interval-level copy-number calls and available posterior/confidence metrics;
- segmented CNV calls;
- denoised copy-ratio/coverage plots where available;
- chromosome-level view and region/gene search;
- sample-specific QC measures such as unexplained variance and contig-ploidy confidence, when emitted by the selected GATK version;
- download of the original VCFs and relevant tabular outputs.

## 9.3 Cohort result views

Show:

- CNV counts per sample;
- distribution of event sizes and copy-number states;
- recurrent CNV regions across cohort;
- per-sample and per-interval quality summaries;
- model/group comparison in future phases.

All result pages must make clear which values are caller-native outputs and which are derived by the application. Do not relabel posterior probabilities or quality fields with non-equivalent terms.

## 9.4 Large result datasets

CNV interval outputs may also be large. Parse them into indexed result tables or columnar artifacts and expose region/sample-filtered endpoints. Do not send all samples × all intervals to the browser. Use server-side filters, genomic region queries and aggregation.

---

# 10. SLURM, Nextflow and resource configuration

## 10.1 User/admin controls

Provide an administrator settings page with:

- maximum active Nextflow workflows;
- default SLURM partition/queue;
- permitted partitions and accounts/QOS values;
- default CPUs, RAM and walltime by workflow type;
- CPU/RAM/time maximums and minimums;
- default `executor.queueSize`;
- default `process.maxForks` by process label;
- optional per-workflow resource overrides;
- storage root and Nextflow work directory;
- container runtime/profile and container image registry/path;
- scheduler poll interval and stale-job timeout.

A normal analyst may select from approved resource profiles and, if allowed, customize CPU/RAM within administrator-defined ceilings. Never allow a user to bypass the cluster policy.

## 10.2 Resource profiles

Use Nextflow labels for task classes, for example:

```groovy
process {
  executor = 'slurm'

  withLabel: small {
    cpus = params.small_cpus
    memory = params.small_memory
    time = params.small_time
  }

  withLabel: medium {
    cpus = params.medium_cpus
    memory = params.medium_memory
    time = params.medium_time
  }

  withLabel: high_memory {
    cpus = params.high_memory_cpus
    memory = params.high_memory_memory
    time = params.high_memory_time
  }
}

executor {
  queueSize = params.executor_queue_size
}
```

This is an illustrative pattern, not a complete ready-to-run configuration. Validate syntax and settings against the Nextflow version deployed on the cluster. `queue` is used by Nextflow to select a SLURM partition in the supported executor configuration. Where the cluster requires memory-per-CPU allocation, expose and configure the corresponding Nextflow executor setting.

Use retry/reschedule strategies only for appropriate failure classes (for example, transient node failures or exit codes configured by the administrator). Do not automatically retry deterministic scientific input errors indefinitely.

## 10.3 Job state and observability

Persist a state machine such as:

`QUEUED -> PREPARING -> RUNNING -> FINALIZING -> SUCCEEDED`

with terminal alternatives `FAILED`, `CANCELLED` and `PARTIAL` where appropriate.

Record:

- job type, project, design, batch/group/model;
- user who submitted it;
- Nextflow session ID and launch command metadata;
- Nextflow work directory and run directory;
- SLURM job IDs where available;
- start/end times, requested resources and exit status;
- stdout/stderr and process logs;
- Nextflow trace, report, timeline and DAG;
- error summary and retry lineage.

The UI must distinguish the application queue state from the SLURM state. A workflow waiting for a SLURM allocation is still a running Nextflow workflow, not necessarily a failure.

Cancellation must be implemented for the pinned Nextflow/SLURM setup and integration-tested. Do not simply kill the Flask request or mark a database row cancelled while SLURM tasks continue running.

---

# 11. Suggested database model

This is a logical schema, not a mandate to use exactly these table names.

| Entity | Important fields / relationships |
|---|---|
| `User` | identity, role, active state, audit metadata |
| `Project` | name, description, owner, created_at |
| `ReferenceBuild` | assembly, FASTA URI, FAI/dict URIs, checksums, contig metadata |
| `IntervalDesign` | project_id, name, version, assembly, original BED URI/checksum, normalized interval URI/checksum, status |
| `Interval` | design_id, interval_id, original row, contig, start0, end0, length, name, extra BED fields, interval_order |
| `IntervalFeatureMatch` | interval_id, feature type, gene/transcript/exon IDs, MANE flags, intersection_type, overlap length, raw/normalized payload |
| `IntervalGatkAnnotation` | interval_id, GC content, mappability, segmental duplication, availability flags, source/version |
| `AnnotationRun` | design_id, source, status, API/track/tool version, chunk progress, warnings, timestamps |
| `Sample` | project_id, external sample ID, metadata, optional declared sex/karyotype where authorized, status |
| `SampleBatch` | project_id, label, upload source, submitted_by, status |
| `SequencingFile` | sample_id, batch_id, BAM/CRAM URI, index URI, checksums, header metadata, validation state |
| `CoverageArtifact` | sample_id, design_id/version, HDF5 URI, checksum, tool/container version, interval hash |
| `SampleQC` | sample_id, design_id/version, metric JSON/columns, method/provenance, batch/run IDs |
| `SampleGroup` | project_id, name, description, owner, created_at |
| `SampleGroupMember` | group_id, sample_id, added_at, optional notes |
| `CNVModel` | project_id, design_id/version, caller_id/version, group_id, frozen sample snapshot, parameters, state, outputs manifest |
| `WorkflowRun` | type, status, owner, parameters URI/JSON, Nextflow session, SLURM metadata, logs, resources, timestamps |
| `WorkflowArtifact` | workflow_id, artifact type, URI, checksum, size, metadata |
| `CallerConfiguration` | caller_id, schema version, validated JSON, created_by |
| `AuditEvent` | user, action, entity, timestamp, details |

Use foreign keys and cascading rules deliberately. Models, designs and artifacts referenced by a completed model should not be destructively deleted. Prefer soft deletion/archiving and explicit retention policies.

---

# 12. API design conventions

Use REST-like internal endpoints and JSON responses for asynchronous operations. Provide consistent error formats and pagination metadata.

Suggested routes (names can be adjusted to match the codebase):

```text
POST   /projects
GET    /projects/<project_id>

POST   /projects/<project_id>/designs
GET    /designs/<design_id>
GET    /api/designs/<design_id>/summary
GET    /api/designs/<design_id>/intervals
GET    /api/designs/<design_id>/intervals/<interval_id>
POST   /api/designs/<design_id>/annotation-jobs

POST   /projects/<project_id>/batches
POST   /batches/<batch_id>/files
POST   /batches/<batch_id>/register-existing
GET    /batches/<batch_id>
GET    /api/batches/<batch_id>/qc

POST   /projects/<project_id>/groups
POST   /groups/<group_id>/members
DELETE /groups/<group_id>/members/<sample_id>

POST   /groups/<group_id>/models
GET    /models/<model_id>
GET    /api/models/<model_id>/summary
GET    /api/models/<model_id>/samples/<sample_id>/calls
GET    /api/models/<model_id>/regions

GET    /workflows/<workflow_id>
POST   /workflows/<workflow_id>/cancel
POST   /workflows/<workflow_id>/retry
GET    /workflows/<workflow_id>/logs
```

An asynchronous POST should return `202 Accepted` and a workflow/job identifier. The frontend polls a status endpoint or uses server-sent events if the deployment justifies it. Do not require WebSockets for the first release.

Validate ownership/permissions on every route. Never accept a raw filesystem path for an artifact-download endpoint; resolve artifact IDs through authorized database records.

---

# 13. Security, privacy and operational safeguards

Genomic files and sample metadata are highly sensitive. Implement at minimum:

- authenticated users and role-based access (`admin`, `analyst`, `viewer`);
- project-level authorization on every read/write endpoint;
- HTTPS in production and protected internal service communication;
- encrypted storage and backups where supported by the environment;
- audit log for file access, exports, group membership changes, model submissions and deletions;
- configurable data retention and secure deletion/archival policies;
- no BAM/CRAM or patient/sample identifiers sent to external annotation APIs;
- upload size/type validation and checksum verification;
- path traversal protection and allowlisted roots for HPC registration;
- command execution using argument arrays or safe workflow parameter files, never string concatenation with user input;
- strict allowlists for SLURM partitions, accounts, container images and resource ceilings;
- secrets supplied through environment/secret management, never committed to Git;
- restricted log access because logs may include sensitive file paths or metadata.

The app should be deployable within the institution's trusted network. External GenomeCoordsAPI access must be configurable and may be disabled or redirected to an internal instance.

---

# 14. Phased implementation plan for Codex

Implement the following phases sequentially. At the end of each phase, run tests, report what changed, and stop. Do not silently start the next phase. Keep the application runnable after every phase.

## Phase 0 — Repository inspection and technical design

**Goal:** understand the existing repository before creating code.

Tasks:
- inspect the repository structure, existing conventions, dependencies and deployment files;
- identify the target Python, Flask, PostgreSQL, Nextflow, GATK and SLURM versions;
- write/refresh `README.md`, architecture notes and a configuration example;
- create a short architecture decision record for storage, interval identity, coordinate conversion and the workflow-runner design;
- define an implementation plan with the intended modules and tests.

Acceptance criteria:
- no major application feature is implemented yet;
- assumptions and unavailable HPC resources are listed;
- local development can start with documented mock configurations;
- no secrets or cluster-specific credentials are committed.

## Phase 1 — Flask foundation, database and job skeleton

**Goal:** runnable application foundation and persistent workflow queue.

Tasks:
- create Flask application factory, Blueprints, configuration and error handling;
- configure SQLAlchemy, PostgreSQL and Alembic;
- implement User, Project, WorkflowRun and WorkflowArtifact base models;
- add authentication/authorization skeleton;
- implement the workflow-runner process with atomic queue claiming and concurrency limit;
- add a mock workflow runner for local development and tests;
- implement a basic dashboard and workflow status page.

Acceptance criteria:
- migrations create a clean database;
- a user can create a project;
- a mock job can be queued, claimed, completed and displayed;
- two runner processes cannot claim the same job;
- `max_active_workflows` is enforced;
- web requests never execute a long workflow synchronously.

## Phase 2 — BED upload, validation and interval-design versioning

**Goal:** ingest BED files robustly and create stable interval records.

Tasks:
- implement BED upload and validation;
- support GRCh37/GRCh38 reference metadata;
- validate contig names and bounds against a reference dictionary;
- assign stable interval IDs and preserve original rows/columns/order;
- detect duplicate/overlapping intervals;
- persist designs and intervals with indexes;
- create deterministic normalized BED/interval-list artifacts and checksums.

Acceptance criteria:
- BED3 and BED files with additional columns are supported;
- invalid coordinates and incompatible contigs are reported clearly;
- duplicate intervals are not silently dropped;
- coordinate conversions pass one-base and boundary tests;
- a 300,000-interval synthetic BED can be imported without loading the complete file into browser memory;
- design version and checksum are reproducible.

## Phase 3 — GenomeCoordsAPI annotation service

**Goal:** annotate every interval with gene/transcript/exon/MANE features.

Tasks:
- implement a typed API client for `/coordinates/batch` and diagnostic `/coordinates` requests;
- implement bounded chunking, concurrency, retries, timeouts and resumable chunk state;
- store all overlapping feature matches and intersection types;
- implement the primary transcript policy and non-MANE fallback;
- add API health check and annotation completeness report;
- keep endpoint URL configurable.

Acceptance criteria:
- tests verify BED-to-API coordinate conversion;
- tests verify response-order mapping, retry/resume and partial failures;
- a small fixture is compared against known expected gene/transcript/exon annotations;
- a 300,000-interval fixture is processed in bounded chunks;
- no MANE match is falsely reported when only a non-MANE transcript overlaps;
- all raw/normalized annotations have provenance.

## Phase 4 — GATK interval annotation workflow

**Goal:** run GATK `AnnotateIntervals` through Nextflow/SLURM and merge annotations.

Tasks:
- create the Nextflow DSL2 interval-design pipeline;
- convert the BED to the required GATK interval representation;
- run `AnnotateIntervals` with assembly-matched FASTA and optional tracks;
- parse GATK TSV output and reconcile it with stable interval IDs;
- merge GATK and GenomeCoordsAPI annotations;
- generate design reports and export files;
- add local container/mock profile for CI and SLURM profile for cluster execution.

Acceptance criteria:
- a miniature fixture pipeline runs in local/test mode;
- the SLURM profile submits tasks through Nextflow;
- GC is present for every interval where the reference is valid;
- mappability/segmental duplication are marked unavailable when their tracks are not configured;
- output row/coordinate reconciliation is verified;
- logs, trace, timeline and output manifest are saved.

## Phase 5 — Interval explorer and exome-scale performance

**Goal:** usable interval plots and tables for designs with 300,000 intervals.

Tasks:
- implement summary/distribution endpoints;
- implement chromosome/region track endpoint with aggregation and downsampling;
- implement interval table with server-side filtering/pagination;
- implement interval detail panel with all transcript/exon matches;
- add GC, mappability, segmental-duplication plots and their distributions;
- add loading states, missing-track explanations and data export.

Acceptance criteria:
- no endpoint returns all interval records by default;
- overview plots use aggregated/downsampled data;
- zooming into a region retrieves full-resolution interval points for that region;
- table sorting/filtering is server-side;
- 300,000-interval performance tests meet configured response-size/latency budgets;
- chart values reconcile with the underlying annotated data.

## Phase 6 — BAM/CRAM batch ingestion and per-sample QC

**Goal:** register batches, validate files and calculate coverage/read-count artifacts.

Tasks:
- implement resumable upload and approved-path registration;
- validate BAM/CRAM, index, headers, read groups and reference compatibility;
- implement Nextflow sample-batch QC pipeline;
- generate GATK `CollectReadCounts` HDF5 files;
- calculate mean target coverage, `<30X`, `<100X` and Fold-80 using a validated target-coverage implementation;
- persist QC metrics and artifact provenance;
- support partial batch failures and retry of failed samples.

Acceptance criteria:
- batches with multiple samples are supported;
- each sample has an independent validation/QC state;
- count files are tied to the exact interval-design hash/version;
- metric denominators, filters and formulas are documented and testable;
- failed samples can be retried without repeating successful work;
- files are not loaded into PostgreSQL or returned in HTTP responses.

## Phase 7 — Correlation, PCA and sex-chromosome inference

**Goal:** provide cohort-level sample QC and outlier inspection.

Tasks:
- implement normalized autosomal count matrix access;
- calculate pairwise sample correlations excluding chrX/chrY;
- calculate scalable PCA and variance explained;
- implement configurable outlier flags without automatic sample removal;
- implement NGS-derived sex-chromosome/karyotype estimate with confidence and `not_informative` state;
- implement heatmap, PCA and sample QC dashboard.

Acceptance criteria:
- normalization, interval mask and PCA parameters are recorded;
- tests use synthetic samples with known correlation/PCA structure;
- X/Y are excluded from default correlation/PCA;
- samples with insufficient sex-chromosome targets are marked `not_informative`;
- outlier flags are review-only;
- large batches do not require the browser to receive the full matrix.

## Phase 8 — Sample groups and immutable model inputs

**Goal:** let users create multiple sample cohorts safely.

Tasks:
- implement group CRUD and membership management;
- support overlapping groups;
- show QC and sequencing-compatibility summaries;
- create immutable group snapshots for model runs;
- validate that all selected samples share the design version and compatible count artifacts.

Acceptance criteria:
- a sample can belong to multiple groups;
- changing a group does not mutate an existing model's input snapshot;
- incompatible count artifacts are blocked;
- low sample count and mixed sequencing protocols generate visible warnings;
- a group can be duplicated and edited without changing its source.

## Phase 9 — Caller registry and GATK-gCNV model creation

**Goal:** integrate the first real CNV caller.

Tasks:
- implement caller plugin interface and registry;
- implement GATK-gCNV parameter schema and validation;
- build Nextflow cohort workflow with `FilterIntervals`, `DetermineGermlineContigPloidy`, `GermlineCNVCaller` and postprocessing according to the pinned GATK version;
- expose approved CPUs/RAM/time/partition settings;
- run through the workflow queue and SLURM;
- persist model output manifest, parameters and frozen group snapshot.

Acceptance criteria:
- a valid sample group can create a GATK cohort model;
- model run uses exact count/design hashes;
- all commands, versions and parameters are recorded;
- Nextflow trace/report/timeline and SLURM metadata are accessible;
- successful exit is followed by output validation;
- a second dummy caller plugin can be registered in tests without schema changes to generic project/group/model entities.

## Phase 10 — Model result inspection

**Goal:** make GATK output scientifically inspectable.

Tasks:
- parse caller outputs through the GATK plugin;
- implement model overview and per-sample views;
- display interval and segment calls, copy-ratio data, posterior/confidence fields and ploidy/QC metrics where available;
- implement region/gene search and server-side result filtering;
- support export of VCF/TSV and model artifacts.

Acceptance criteria:
- interval and segment calls are distinguishable;
- caller-native and application-derived metrics are labelled separately;
- sample/region queries do not download all model results;
- parsed tables reconcile with original caller outputs;
- model parameters and input snapshot can be inspected later.

## Phase 11 — Hardening, deployment and operational validation

**Goal:** production readiness for an institutional HPC environment.

Tasks:
- complete authorization, audit, retention and backup policies;
- add resource ceilings, approved SLURM settings and administrator interface;
- test restart/recovery of runner and Nextflow processes;
- test cancellation and retry behavior;
- configure container runtime for HPC (Apptainer/Singularity where required);
- add monitoring, structured logs and health checks;
- document installation, migrations, backup/restore and HPC configuration.

Acceptance criteria:
- application can recover workflow state after service restart;
- no duplicate workflow submissions occur after retry/recovery;
- job cancellation stops underlying tasks;
- resource limits are enforced server-side;
- an administrator can configure CPU, RAM, walltime, queue size, process concurrency and active workflow count independently;
- deployment and operator documentation is complete.

---

# 15. Testing strategy

## 15.1 Unit tests

- BED parsing, duplicate detection, coordinate conversion and chromosome aliases;
- stable interval IDs and checksums;
- API response normalization, transcript prioritization and MANE fallback;
- annotation merge and missing-value handling;
- coverage metric formulas and denominator logic;
- normalization, correlation, PCA and outlier thresholds;
- caller parameter schema validation;
- workflow state transitions and concurrency locks.

## 15.2 Integration tests

- GenomeCoordsAPI mock server with success, timeout, 429, 5xx, malformed response and partial chunk failure;
- miniature reference FASTA/BED with GATK `AnnotateIntervals`;
- miniature BAM/CRAM fixture with count generation and coverage metrics;
- local Nextflow execution using a test profile;
- SLURM smoke test on a non-production test partition;
- GATK gCNV workflow against a small curated fixture, if the cluster and fixture permit it.

## 15.3 Performance tests

Create synthetic BED and coverage fixtures with:

- 1,000 intervals;
- 50,000 intervals;
- 300,000 intervals;
- optional 300,000 intervals × 100 or more samples for derived-matrix tests.

Measure ingestion time, annotation chunk throughput, database query time, API response bytes, chart point count, table pagination, matrix extraction and PCA runtime/memory. Store benchmark results with software/hardware configuration. Do not claim performance based solely on a small panel fixture.

## 15.4 Scientific validation

- compare GATK `AnnotateIntervals` outputs with expected reference-derived values;
- reconcile API annotations with known genes/transcripts/exons and coordinate boundary fixtures;
- verify `CollectReadCounts` interval order and counts against a miniature manual fixture;
- compare target coverage metrics against Picard/GATK output;
- verify sample correlation/PCA with controlled synthetic samples;
- verify ploidy inference caveats and `not_informative` behavior;
- compare parsed CNV intervals/segments with original VCFs.

---

# 16. Codex operating instructions

Codex should treat this document as the product and implementation contract.

1. **Inspect first.** Before editing, inspect the existing repository and identify what already exists. Reuse suitable code; do not overwrite or replace working code without justification.
2. **Implement only the requested phase.** Start with Phase 0 unless the user explicitly identifies a later phase and its dependencies are satisfied.
3. **Plan before coding.** List files/modules to add or change, database migrations, dependencies, tests and acceptance criteria for the selected phase.
4. **Keep the application runnable.** Do not leave broken imports, placeholder routes or failing migrations between phases.
5. **Use real interfaces, not fake science.** Mock external services only in tests/local development. Do not fabricate GC, mappability, segmental duplication, gene/transcript annotation, coverage, ploidy or CNV calls.
6. **Keep the scientific assumptions explicit.** Coordinate conventions, coverage filters, denominators, normalization, PCA interval selection, sample compatibility and model parameters must be documented and tested.
7. **Never hardcode deployment-specific paths or URLs.** Use configuration/environment variables and admin-managed settings.
8. **Do not run HPC commands from HTTP requests.** Submit through the persistent workflow queue and runner.
9. **Test the scale target.** Include a 300,000-interval synthetic test before claiming the interval explorer is exome-ready.
10. **Report completion.** At the end of the phase, provide: files changed, migrations, configuration required, tests run and results, known limitations, and the next phase that is ready to implement. Stop there.

## Initial prompt to give Codex

> Read `CNV_Modeling_WebApp_Codex_Spec.md` completely. Inspect the current repository and report its existing architecture, reusable components, and missing pieces. Do not implement the entire application yet. Start with Phase 0 only: repository inspection, architecture decisions, documented configuration assumptions, and an incremental implementation plan. Do not make assumptions about HPC paths, SLURM partitions, reference files, GenomeCoordsAPI availability or container locations; make them configurable and list what must be supplied by the administrator. After Phase 0, summarize findings and stop.

---

# 17. External technical references

The GenomeCoordsAPI endpoint and response contract in this document are based on the endpoint description supplied with the project request. Codex must inspect the repository's current implementation/OpenAPI schema before writing the production client, particularly to verify coordinate end semantics, response keys, maximum batch size, filtering behavior and error responses.

Relevant upstream documentation:

1. GenomeCoordsAPI repository: https://github.com/GENCARDIO/GenomeCoordsAPI/tree/main/GenomeCoordsAPI
2. GATK `AnnotateIntervals`: https://gatk.broadinstitute.org/hc/en-us/articles/30332028207515-AnnotateIntervals
3. GATK `CollectReadCounts`: https://gatk.broadinstitute.org/hc/en-us/articles/27007894698267-CollectReadCounts
4. GATK `DetermineGermlineContigPloidy`: https://gatk.broadinstitute.org/hc/en-us/articles/4418054229403-DetermineGermlineContigPloidy
5. GATK `GermlineCNVCaller`: https://gatk.broadinstitute.org/hc/en-us/articles/13832709695259-GermlineCNVCaller
6. GATK current germline CNV tutorial: https://gatk.broadinstitute.org/hc/en-us/articles/360035531152--How-to-Call-rare-germline-copy-number-variants
7. GATK `PostprocessGermlineCNVCalls`: https://gatk.broadinstitute.org/hc/en-us/articles/54698739237019-PostprocessGermlineCNVCalls
8. Nextflow SLURM executor: https://docs.seqera.io/nextflow/reference/executor/slurm
9. Picard metric definitions: https://broadinstitute.github.io/picard/picard-metric-definitions.html

---

# 18. Key decisions to preserve throughout implementation

- A design version is immutable and identified by checksums.
- BED coordinates remain 0-based half-open internally; conversion to API/GATK formats happens in tested adapters.
- GenomeCoordsAPI annotation is bulk, chunked, resumable and retains all transcript matches.
- MANE is preferred, but non-MANE fallback is retained and labelled explicitly.
- GATK mappability and segmental-duplication values require compatible external tracks; missing tracks remain missing.
- HDF5 count files and caller outputs are scientific artifacts, not rows in a generic application table.
- Interval charts and result browsers use region queries, pagination, aggregation and downsampling.
- Sample groups can overlap; model inputs are frozen snapshots.
- The first caller is GATK gCNV, but all generic entities and lifecycle APIs are caller-independent.
- The application workflow queue, Nextflow task concurrency and SLURM scheduler limits are separate controls.
- CPUs, RAM, walltime, queue size, process concurrency and maximum active workflows are administrator-controlled and recorded per run.
- A successful workflow must pass artifact validation before the application marks a design or model as ready.
