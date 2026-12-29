# Phase 0 architecture notes

## Deployment decision: single local machine

The application, PostgreSQL, artifact storage, workflow runner and all workflow
compute run on one local host. The application does not depend on HPC/shared
storage or SLURM. Later Nextflow workflows must use the local executor and
enforce operator-configured CPU, memory, process and active-workflow ceilings.
GenomeCoordsAPI, if used, must be locally reachable or explicitly configured;
Phase 1 does not call it. Host-specific absolute paths remain local environment
configuration, not repository defaults.

## Repository assessment

At inspection, the repository had only the untracked product specification and
starter prompt. It had no application code, dependency manifest, declared
framework/tool versions, tests, migrations, CI, container definition or
deployment configuration. Therefore there is no existing module to reuse and
no framework version can be reported as established. Pin versions during Phase
1 after checking the deployment's supported Python and PostgreSQL versions.

## Proposed repository layout

```text
app/
  __init__.py                 # Flask factory
  config.py
  extensions.py               # SQLAlchemy, migrations, auth
  models/
  blueprints/                 # auth, projects, designs, samples, groups,
                              # models, workflows, admin, API
  services/                   # domain logic, storage, caller registry
  templates/
  static/
runner/                       # independent PostgreSQL queue consumer
migrations/                   # Alembic revisions
workflows/                    # versioned Nextflow DSL2 pipelines/modules
tests/                        # unit, integration and performance tiers
docs/adr/                     # durable architecture decisions
```

Routes remain thin. Workflow dispatch belongs to the separate runner, which
uses atomic PostgreSQL claims and launches Nextflow with argument arrays or
parameter files. Nextflow's local executor manages tasks. Database
metadata and searchable interval annotations live in PostgreSQL; artifacts live
under configured storage roots, with artifact references/checksums recorded in
the database. Large interval and coverage datasets are paginated, aggregated,
or read through storage interfaces rather than sent wholesale to browsers.

## Configuration boundary

`config.yaml.example` is the template for local non-secret settings. `.env`
contains the PostgreSQL URL and Flask secret only. The operator must provide the
local database connection, writable local data/staging/work roots, assembly
reference assets and checksums, optional compatible annotation tracks/read
length, API contract and reachable URL, local Nextflow/pipeline install,
available container runtime/images and resource ceilings. No SLURM allowlists
are used. Empty optional track settings mean unavailable data, not a scientific
zero. The real `config.yaml` is ignored by Git.

## Architecture decision records

### ADR-001: BED and API coordinate conventions

**Decision:** Preserve BED coordinates as 0-based half-open `[start0, end0)`.
Convert centrally for the specified 1-based inclusive API: `start = start0 + 1`,
`end = end0`. Keep originals and test one-base and boundary cases.

**Reason:** This maps BED bases without off-by-one drift and avoids duplicate
conversion logic. Confirm the API's inclusive-end behavior from its deployed
schema/implementation before production annotation; the repository contains no
API implementation or OpenAPI document.

### ADR-002: Stable interval identity and immutable designs

**Decision:** Give each source BED row a stable ID within an immutable design
version; retain source row, coordinates, extra columns and deterministic order.
Record checksums for source BED, normalized interval representation, references,
tracks and derived outputs. A changed input creates a new design version.

**Reason:** Coordinates or gene labels alone can collide, and duplicate rows
must not be silently collapsed. Version plus checksums makes ordering and
workflow inputs auditable and reproducible.

### ADR-003: HDF5 counts and derived coverage

**Decision:** Keep each GATK `CollectReadCounts` HDF5 as an immutable scientific
artifact in configured storage. Expose a `CoverageMatrixStore` abstraction for
reading HDF5 and optionally materializing chunked HDF5/Zarr and columnar summary
artifacts such as Parquet. PostgreSQL stores provenance, checksums and URIs, not
the full matrix.

**Reason:** This retains native outputs while allowing scalable visualization
and analysis without tying routes to a specific derived format. Format and
chunking choices require measured workload and deployment storage evaluation.

### ADR-004: PostgreSQL queue and independent concurrency controls

**Decision:** Persist durable workflow state in local PostgreSQL. A separate
local runner claims work atomically (for example `FOR UPDATE SKIP LOCKED`),
enforces `max_active_workflows`, then launches Nextflow with its local executor.
Configure Nextflow executor `queueSize` and `process.maxForks` separately from
the application's active workflow cap and local machine resource ceilings.

**Reason:** HTTP requests return after persistence; they never run Nextflow.
The controls apply at different layers and must not be conflated. Add runner
leases/recovery and record session, logs and resource request. SLURM is outside
this local deployment architecture.

### ADR-005: Caller plugin contract

**Decision:** Keep project/design/sample/group/model lifecycle generic. A
`CNVCallerPlugin` identifies caller/version and provides input validation,
versioned parameter validation/building, workflow request construction, output
parsing and supported result views. Store validated configuration with schema
version; do not accept arbitrary shell commands or user-supplied Nextflow code.

**Reason:** GATK gCNV is the first caller, but caller-specific settings and
outputs must not become generic database fields. Verify exact GATK flags against
the pinned version when that plugin is implemented.

## Version and integration questions

Phase 1 pins the Python web/database dependencies in `requirements.txt`.
Nextflow, GATK, Picard and container versions remain unselected until those
local workflows are implemented. GenomeCoordsAPI OpenAPI v0.1.0 is available
from the configured local service and its batch request/response were probed.
The maximum batch/body limits still need measurement. No local reference
files, paths, tool installations, image locations or resource limits are
available in this repository. SLURM is not part of this deployment.

Phase 3 persists annotation run/chunk state and normalized feature matches.
The v0.1.0 batch body is `{ "queries": [...] }`; each query uses `chrom`,
1-based inclusive `start`/`end`, lowercase `assembly`, and an array of
`feature_types`. The response is an ordered array of `{ "query", "matches" }`.
The adapter verifies echoed contig/coordinates/assembly and preserves each full
match object. `mane_select`/`mane_plus_clinical` arrive as nullable integers and
are normalized to nullable booleans. The API does not provide overlap length;
its `left` and `right` values are percentage strings and remain in raw payloads
rather than being reinterpreted as lengths.

## Phase 4: local GATK interval annotation

`workflows/interval_design.nf` runs GATK `AnnotateIntervals` with Nextflow's
local executor and an explicitly configured local container profile. CPU,
memory, wall time, process concurrency and queue size are supplied by the
operator at launch; the workflow deliberately has no guessed resource values.
The only mock profile is for local development and consumes a clearly labeled
fixture. `app.services.gatk_intervals` writes the GATK interval list from the
recorded sequence dictionary, reconciles TSV coordinates to stable interval
IDs without relying on row order, persists tool and track checksums/provenance,
and exports a merged annotation TSV. Missing optional track values stay null
with a `not_available` status. The actual GATK image, reference assets,
optional assembly/read-length-compatible tracks and local resource ceilings
remain administrator-provided.
