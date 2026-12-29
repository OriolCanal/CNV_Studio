# Initial Codex prompt — CNV Model Management Web Application

Read `CNV_Modeling_WebApp_Codex_Spec.md` completely and treat it as the product and implementation contract.

## First task: Phase 0 only

1. Inspect the current repository before editing anything.
2. Summarize the existing architecture, framework versions, reusable modules, tests, deployment setup and missing components.
3. Identify the configuration that must be supplied by the administrator: PostgreSQL connection, data/storage roots, reference FASTA/FAI/dictionary, GRCh37/GRCh38 assets, mappability and segmental-duplication tracks, GenomeCoordsAPI base URL, Nextflow installation, SLURM partitions/accounts/QOS, container runtime/images and resource ceilings.
4. Propose the application architecture and repository layout using the specification. Reuse existing code where appropriate.
5. Write short architecture decision records for:
   - BED 0-based half-open coordinates and conversion to the API's 1-based coordinates;
   - stable interval IDs, immutable design versions and checksums;
   - storage of GATK HDF5 counts and derived coverage matrices;
   - PostgreSQL-backed workflow queue and separate Nextflow/SLURM concurrency controls;
   - caller plug-in interface.
6. Update or create the README and development configuration example.
7. Add only the minimum tests needed to validate the Phase 0 scaffolding.

## Constraints

- Do not implement all application features in this task.
- Do not make assumptions about HPC paths, SLURM partitions, reference files, API availability, or container locations. Make them configurable and list what the administrator must provide.
- Do not invent scientific annotations or values. Mock external dependencies only in tests/local development.
- Do not run Nextflow or SLURM commands from Flask HTTP request handlers.
- Do not commit credentials, secrets, patient data or real BAM/CRAM files.
- Keep the project runnable and document all commands required to reproduce the development environment.

## Completion report

At the end of Phase 0, report:

- repository findings;
- architecture and key decisions;
- files created/changed;
- dependencies/configuration introduced;
- tests run and their results;
- assumptions and blockers requiring administrator input;
- the exact scope of Phase 1.

Then stop. Do not start Phase 1 until explicitly instructed.
