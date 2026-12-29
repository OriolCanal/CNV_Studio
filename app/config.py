import os
from pathlib import Path

try:
    import yaml
except ImportError as exc:  # Keep the app importable until the pinned dependency is installed.
    yaml = None
    YAML_IMPORT_ERROR = exc
else:
    YAML_IMPORT_ERROR = None


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_settings():
    configured_path = os.getenv("APP_CONFIG_FILE", "config.yaml")
    config_path = Path(configured_path).expanduser()
    if not config_path.is_absolute():
        config_path = PROJECT_ROOT / config_path
    if not config_path.exists():
        return {}, config_path
    if yaml is None:
        raise RuntimeError(
            "PyYAML is required to read config.yaml; install project dependencies with "
            "python -m pip install -r requirements.txt"
        ) from YAML_IMPORT_ERROR
    try:
        with config_path.open(encoding="utf-8") as handle:
            settings = yaml.safe_load(handle) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in application config {config_path}: {exc}") from exc
    if not isinstance(settings, dict):
        raise ValueError(f"Application config must contain a YAML mapping: {config_path}")
    return settings, config_path


SETTINGS, CONFIG_PATH = load_settings()


def _section(name):
    value = SETTINGS.get(name, {})
    return value if isinstance(value, dict) else {}


def _env_or(section, key, env_name, default):
    return os.getenv(env_name, _section(section).get(key, default))


def _as_bool(value):
    return value if isinstance(value, bool) else str(value).strip().lower() in {"1", "true", "yes", "on"}


application = _section("application")
storage = _section("storage")
api = _section("genome_coords_api")
workflow = _section("workflow")
containers = _section("containers")
reference_assets = SETTINGS.get("reference_assets", {})
if not isinstance(reference_assets, dict):
    reference_assets = {}


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "development-only-change-me")
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "sqlite:///cnv-dev.sqlite")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    MAX_ACTIVE_WORKFLOWS = int(_env_or("application", "max_active_workflows", "MAX_ACTIVE_WORKFLOWS", 1))
    RUNNER_POLL_SECONDS = float(_env_or("application", "runner_poll_seconds", "RUNNER_POLL_SECONDS", 3))
    DATA_ROOT = Path(_env_or("storage", "data_root", "DATA_ROOT", "instance/data")).expanduser().resolve()
    STAGING_ROOT = Path(storage.get("staging_root", "instance/staging")).expanduser().resolve()
    NEXTFLOW_WORK_ROOT = Path(storage.get("nextflow_work_root", "instance/nextflow-work")).expanduser().resolve()
    REGISTERED_FILE_ROOTS = [Path(path).expanduser().resolve() for path in storage.get("registered_file_roots", [])]
    MAX_CONTENT_LENGTH = int(_env_or("application", "max_bed_upload_bytes", "MAX_BED_UPLOAD_BYTES", 256 * 1024 * 1024))
    GENOME_COORDS_API_BASE_URL = str(_env_or("genome_coords_api", "base_url", "GENOME_COORDS_API_BASE_URL", "")).strip()
    GENOME_COORDS_API_ENABLED = _as_bool(_env_or("genome_coords_api", "enabled", "GENOME_COORDS_API_ENABLED", False))
    GENOME_COORDS_API_CONTRACT_VERSION = str(_env_or("genome_coords_api", "contract_version", "GENOME_COORDS_API_CONTRACT_VERSION", ""))
    GENOME_COORDS_CHUNK_SIZE = int(_env_or("genome_coords_api", "chunk_size", "GENOME_COORDS_CHUNK_SIZE", 500))
    GENOME_COORDS_CONCURRENCY = int(_env_or("genome_coords_api", "concurrency", "GENOME_COORDS_CONCURRENCY", 2))
    GENOME_COORDS_TIMEOUT_SECONDS = float(_env_or("genome_coords_api", "timeout_seconds", "GENOME_COORDS_TIMEOUT_SECONDS", 30))
    GENOME_COORDS_RETRIES = int(_env_or("genome_coords_api", "retries", "GENOME_COORDS_RETRIES", 4))
    GENOME_COORDS_MAX_RESPONSE_BYTES = int(_env_or("genome_coords_api", "max_response_bytes", "GENOME_COORDS_MAX_RESPONSE_BYTES", 16 * 1024 * 1024))
    GENOME_COORDS_CODEC_FACTORY = str(_env_or("genome_coords_api", "codec_factory", "GENOME_COORDS_CODEC_FACTORY", ""))
    REFERENCE_ASSETS = {
        assembly: {
            "fasta": os.getenv(f"{assembly.upper()}_REFERENCE_FASTA", values.get("fasta", "")),
            "fai": os.getenv(f"{assembly.upper()}_REFERENCE_FAI", values.get("fai", "")),
            "dict": os.getenv(f"{assembly.upper()}_SEQUENCE_DICTIONARY", values.get("dict", "")),
        }
        for assembly, values in reference_assets.items()
        if isinstance(values, dict)
    }
    ANNOTATION_TRACKS = {
        assembly: {
            "mappability_track": os.getenv(
                f"{assembly.upper()}_MAPPABILITY_TRACK", values.get("mappability_track", "")
            ),
            "mappability_read_length": values.get("mappability_read_length"),
            "segmental_duplication_track": os.getenv(
                f"{assembly.upper()}_SEGMENTAL_DUPLICATION_TRACK", values.get("segmental_duplication_track", "")
            ),
        }
        for assembly, values in reference_assets.items()
        if isinstance(values, dict)
    }
    NEXTFLOW_EXECUTABLE = str(workflow.get("executable", "nextflow"))
    NEXTFLOW_PIPELINE_ROOT = Path(workflow.get("pipeline_root", "workflows")).expanduser().resolve()
    NEXTFLOW_EXECUTOR = str(workflow.get("executor", "local"))
    NEXTFLOW_EXECUTOR_QUEUE_SIZE = workflow.get("queue_size")
    NEXTFLOW_PROCESS_MAX_FORKS = workflow.get("max_forks")
    LOCAL_RESOURCE_CEILINGS = workflow.get("resource_ceilings", {})
    CONTAINER_RUNTIME = str(containers.get("runtime", ""))
    GATK_VERSION = str(containers.get("gatk_version", ""))
    GATK_CONTAINER_IMAGE = str(containers.get("gatk_image", ""))
    PICARD_CONTAINER_IMAGE = str(containers.get("picard_image", ""))
    APPTAINER_BINDPATH = str(containers.get("apptainer_bindpath", ""))

    @classmethod
    def validate(cls):
        if cls.MAX_ACTIVE_WORKFLOWS < 1:
            raise ValueError("MAX_ACTIVE_WORKFLOWS must be at least 1")
        if cls.RUNNER_POLL_SECONDS <= 0:
            raise ValueError("RUNNER_POLL_SECONDS must be positive")
        if min(cls.GENOME_COORDS_CHUNK_SIZE, cls.GENOME_COORDS_CONCURRENCY) < 1:
            raise ValueError("GenomeCoordsAPI chunk size and concurrency must be positive")
        if cls.GENOME_COORDS_TIMEOUT_SECONDS <= 0 or cls.GENOME_COORDS_RETRIES < 0:
            raise ValueError("GenomeCoordsAPI timeout must be positive and retries non-negative")
