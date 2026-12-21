import os

from loguru import logger
from functools import lru_cache

from pydantic import BaseModel

from monarch_py.implementations.solr.solr_implementation import SolrImplementation
from monarch_py.implementations.spacy.spacy_implementation import SpacyImplementation
from monarch_py.service.semsim_service import SemsimianService


def _log_level_env(name: str, default: str) -> str:
    """Parse a log-level env var, falling back to `default` on an unknown name.

    Same reasoning as `_int_env`: loguru raises on an unrecognised level, and at import
    time that takes down every worker. A typo here should degrade, not crash.
    """
    level = os.getenv(name, default).strip().upper()
    if level not in logger._core.levels:  # noqa: SLF001 - loguru exposes no public list
        logger.warning(f"Unknown {name}={level!r}; falling back to {default}")
        return default
    return level


def _int_env(name: str, default: int) -> int:
    """Parse an int env var, falling back to `default` on missing/non-integer values.
    Avoids crashing the whole API worker at import time if e.g. DUCKSIM_THREADS is set
    to a non-integer."""
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


class Settings(BaseModel):
    solr_host: str = os.getenv("SOLR_HOST") if os.getenv("SOLR_HOST") else "127.0.0.1"
    solr_port: str = os.getenv("SOLR_PORT") if os.getenv("SOLR_PORT") else 8983
    solr_url: str = os.getenv("SOLR_URL") if os.getenv("SOLR_URL") else f"http://{solr_host}:{solr_port}/solr"

    semsim_server_host: str = os.getenv("SEMSIM_SERVER_HOST", "127.0.0.1")
    semsim_server_port: str = os.getenv("SEMSIM_SERVER_PORT", 9999)

    # similarity backend: "semsimian" (legacy HTTP semsimian-server, default) or "ducksim"
    # (in-process DuckDB over monarch-kg.duckdb). Opt in with SEMSIM_BACKEND=ducksim, or per-request
    # via the hidden ?engine=ducksim API param.
    monarch_kg_duckdb_path: str = os.getenv("MONARCH_KG_DUCKDB_PATH", "/data/monarch-kg.duckdb")
    semsim_backend: str = os.getenv("SEMSIM_BACKEND", "semsimian")
    # per-worker DuckDB caps (tunable for memory-constrained hosts: workers x limit must fit RAM)
    ducksim_memory_limit: str = os.getenv("DUCKSIM_MEMORY_LIMIT", "2GB")
    ducksim_threads: int = _int_env("DUCKSIM_THREADS", 2)

    # INFO rather than loguru's DEBUG default, which logs a line per Solr query and
    # rotates production logs away in hours. Set MONARCH_LOG_LEVEL=DEBUG to get it back.
    log_level: str = _log_level_env("MONARCH_LOG_LEVEL", "INFO")

    monarch_kg_version: str = os.getenv("MONARCH_KG_VERSION", "unknown")
    monarch_api_version: str = os.getenv("MONARCH_API_VERSION", "unknown")
    monarch_kg_source: str = os.getenv("MONARCH_KG_SOURCE", "unknown")

    # Read the build receipt from `data.m.o/monarch-kg-dev/` instead of
    # `monarch-kg/` when the env var is truthy. Useful while the new-shape
    # metadata.yaml has only landed on dev. Run as e.g.:
    #   MONARCH_KG_USE_DEV=1 make dev-api
    monarch_kg_use_dev: bool = os.getenv("MONARCH_KG_USE_DEV", "").lower() in (
        "1",
        "true",
        "yes",
    )

    # Base for the dismech pathograph artifact (index.json, by_gene.json,
    # MONDO_<id>.json). Defaults to the published GitHub Pages location; point
    # at a local directory while developing against an un-pushed dismech export:
    #   DISMECH_PATHOGRAPHS_URL=/path/to/dismech/pathographs make dev-api
    dismech_pathographs_url: str = os.getenv(
        "DISMECH_PATHOGRAPHS_URL", "https://dismech.monarchinitiative.org/pathographs"
    )

    # Base for dismech's human-facing disorder pages, used to deep-link each
    # contributing disorder back to its dismech page (pages/disorders/<slug>.html).
    dismech_site_url: str = os.getenv("DISMECH_SITE_URL", "https://dismech.monarchinitiative.org")

    # Experimental: dismech.duckdb, built from a pinned dismech release by scripts/dismech_db.py.
    # When set, pathographs are read from it instead of fetched from dismech_pathographs_url, and
    # the /dismech endpoints (phenotype profiles, treatments, mechanisms) are served. Unset = off.
    dismech_duckdb_path: str = os.getenv("DISMECH_DUCKDB_PATH", "")
    # Per-worker buffer pool for dismech.duckdb, separate from ducksim's: every gunicorn worker
    # opens its own connection, so workers x (ducksim + dismech) limits must fit the api VM.
    dismech_memory_limit: str = os.getenv("DISMECH_MEMORY_LIMIT", "512MB")


settings = Settings()


@lru_cache(maxsize=1)
def solr():
    return SolrImplementation(settings.solr_url)


@lru_cache(maxsize=1)
def ducksim():
    """In-process DuckDB similarity engine over the read-only monarch-kg.duckdb artifact."""
    from monarch_py.service.ducksim import Ducksim
    from monarch_py.service.ducksim_service import DucksimService

    engine = Ducksim.from_duckdb(
        settings.monarch_kg_duckdb_path,
        memory_limit=settings.ducksim_memory_limit,
        threads=settings.ducksim_threads,
    )
    # No entity store needed: the DuckDB backend hydrates result entities from the KG `nodes` table.
    return DucksimService(engine=engine)


@lru_cache(maxsize=1)
def dismech_store():
    """Experimental dismech integrations, read from dismech.duckdb; None when it isn't configured."""
    if not settings.dismech_duckdb_path:
        return None
    from monarch_py.service.dismech_store import DismechStore

    return DismechStore.open(
        settings.dismech_duckdb_path, memory_limit=settings.dismech_memory_limit, threads=settings.ducksim_threads
    )


@lru_cache(maxsize=1)
def semsimian_http():
    """Legacy similarity backend: HTTP calls to semsimian-server."""
    return SemsimianService(
        semsim_server_host=settings.semsim_server_host,
        semsim_server_port=settings.semsim_server_port,
        entity_implementation=solr(),
    )


def resolve_engine(engine: str = None) -> str:
    """The backend name a request resolves to: "ducksim" or "semsimian". A per-request `engine`
    overrides the SEMSIM_BACKEND default (the hidden ?engine= API param, for A/B comparison)."""
    chosen = (engine or settings.semsim_backend or "semsimian").lower()
    return "ducksim" if chosen == "ducksim" else "semsimian"


def semsim_service(engine: str = None):
    """Resolve the similarity backend service for `engine` (see `resolve_engine`)."""
    return ducksim() if resolve_engine(engine) == "ducksim" else semsimian_http()


def semsimian():
    """Default-backend resolver kept for existing callers (CLI, etc.)."""
    return semsim_service()


@lru_cache(maxsize=1)
def spacyner():
    spacy_implementation = SpacyImplementation()
    spacy_implementation.init_spacy(grounding_implementation=solr())
    return spacy_implementation
