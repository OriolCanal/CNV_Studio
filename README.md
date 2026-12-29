# CNV Model Management Web Application

Phase 1–4 foundation for a **single local machine**. The Flask application,
PostgreSQL database, data/artifact storage, workflow runner and future compute
will all run on the same host. No remote database, HPC filesystem, SLURM cluster
or remote compute node is part of this deployment model. This provides a
Flask application factory, SQLAlchemy models, migrations, project/workflow
pages, a separate mock runner, BED validation and immutable interval design
versions; resumable GenomeCoordsAPI annotation; GATK interval-list export,
Nextflow `AnnotateIntervals` workflow, TSV reconciliation and annotation merge.
Where this local deployment choice differs from the original
spec's HPC deployment assumptions, this README and local architecture note are
the implementation guidance for this project.

## Setup

Use Python 3.11 or newer and a virtual environment. Install PostgreSQL on the
same machine and create a local development database and role using your
operating system's PostgreSQL administration tools. Do not expose PostgreSQL to
the network. Then:

```bash
python3 -m venv .venv
. .venv/bin/activate
cp config.yaml.example config.yaml
cp .env.example .env
# Edit config.yaml for paths on this machine and .env for local credentials.
python -m pip install -r requirements.txt
set -a
source .env
set +a
export FLASK_APP='app:create_app()'
flask db upgrade
flask create-user --role admin
flask run --host 127.0.0.1
```

The initial migration is checked into `migrations/versions`. `config.yaml`
contains local storage roots, GRCh37/GRCh38 reference assets, optional tracks,
GenomeCoordsAPI and local workflow/runtime settings. Edit it to use paths that
exist on this machine. For each assembly, `fasta`, `fai` and `dict` must refer
to matching files whose contig names and lengths agree. The file is ignored by
Git. `.env` contains only the database URL and Flask secret; Flask reads YAML
directly, while the shell must source `.env` before startup. `APP_CONFIG_FILE`
can select another YAML file, and supported environment variables override
their corresponding YAML settings.

If the public package index is not reachable, use the institution-approved
mirror or a reviewed local wheelhouse. Do not disable TLS checks or use
`--trusted-host`:

```bash
python -m pip install --index-url "$PIP_INDEX_URL" -r requirements.txt
# Or, with an approved wheelhouse containing these exact packages and dependencies:
python -m pip install --no-index --find-links /path/to/approved-wheelhouse -r requirements.txt
python -m pip check
```

Pinned direct dependencies: Flask 3.1.1, Flask-SQLAlchemy 3.1.1,
Flask-Migrate 4.1.0, Flask-Login 0.6.3, Flask-WTF 1.2.2,
psycopg[binary] 3.2.9 and PyYAML 6.0.5. pip resolves their transitive
dependencies from the approved index.

The runner is independent of Flask requests and runs on the same machine as the
web application and database:

```bash
export FLASK_APP='app:create_app()'
flask runner --once --mock
```

The Phase 1 mock runner marks queued records complete; it does not produce
scientific outputs or launch Nextflow. Phase 4's separate mock Nextflow profile
is test-only and labels its synthetic fixture as mock. See
[`workflows/README.md`](workflows/README.md) for the real local GATK workflow,
operator-supplied paths and resource limits, import and merge commands. No
SLURM integration is planned for this local deployment.

## Migrations and tests

```bash
python -m pip check
python -m unittest discover -s tests -v
flask db migrate -m "describe schema change"  # after model changes
flask db upgrade
```

Accounts are created interactively with `flask create-user`; roles are `admin`
and `analyst`. Login/logout use server-side Flask sessions and CSRF-protected
forms. Users see only projects they own; admins can see all projects. The
local PostgreSQL runner serializes cap checks and uses `FOR UPDATE SKIP LOCKED`
for claims. SQLite is only for basic unit tests and is not used to claim
PostgreSQL concurrency behavior.

Run PostgreSQL queue concurrency tests against a disposable local PostgreSQL
database configured with `PG_TEST_DATABASE_URL`. The test module explicitly
reports a skip when that variable is absent; SQLite is never substituted for
those tests. A SQLite-only unit-test URL should be `sqlite:///cnv-dev.sqlite`
(Flask-SQLAlchemy stores it in the Flask instance directory).

## Local runtime configuration

Set database credentials in `.env`, and storage, reference, tool and container
paths in `config.yaml`. See `.env.example` and `config.yaml.example`.
GenomeCoordsAPI is called only by the explicit
annotation runner; Phase 1/2 code does not call it. Later Nextflow
pipelines must use the local executor and locally available tools/images. Keep
the machine's data directory access-controlled and backed up according to local
policy. Do not use this deployment for clinical data until the remaining
security and operational controls are validated.

GenomeCoordsAPI v0.1.0 is configured at the user-provided local URL in
`config.yaml.example`. The concrete codec was checked against its OpenAPI document and
a two-query synthetic batch response. Keep the URL and enable flag
environment-configurable; the application sends only chromosome/coordinate,
assembly and feature filters.

Phase 3 settings are in `config.yaml`. Queueing annotation creates durable
run/chunk records; execute/resume it outside the web request with
`flask annotation-run <annotation-run-id>`. API batch-size and response limits
must be established against the actual local service before choosing settings.

Phase 4 persists GATK interval annotation provenance and reconciles output by
coordinates against stable interval IDs. It exports a merged TSV and keeps
unconfigured mappability/segmental-duplication values unavailable. GATK,
reference assets, compatible tracks, container image and local CPU/memory/time
limits must be configured by the administrator; this repository does not
select them. Follow the workflow guide before running real annotation.
