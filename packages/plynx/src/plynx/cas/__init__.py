"""CAS (Content-Addressed Storage) package."""

from plynx.cas.blob_store import (
    BlobStore,
    hash_bytes,
    hash_file,
    link_or_copy,
    make_readonly,
    make_writable,
)
from plynx.cas.budget import (
    BudgetResult,
    enforce_cache_budget,
    load_cache_max_size,
    parse_size_bytes,
)
from plynx.cas.cache_key import (
    canonical_json,
    compute_cache_key,
    compute_cache_key_raw,
    compute_inputs_hash,
    compute_items_hash,
    compute_params_hash,
    items_hash_parts,
)
from plynx.cas.clean import CleanResult, clean
from plynx.cas.ingest import (
    compute_tree_hash,
    ingest_directory,
    ingest_file,
    ingest_outputs,
    materialize_directory,
    write_result_manifest,
)
from plynx.cas.items import delete_abandoned_items, delete_finished_items
from plynx.cas.materialize import (
    materialize_input_directory,
    materialize_input_file,
    materialize_inputs,
    resolve_own_agent_config,
    safe_rmtree,
)

__all__ = [
    "BlobStore",
    "BudgetResult",
    "CleanResult",
    "canonical_json",
    "clean",
    "compute_cache_key",
    "compute_cache_key_raw",
    "compute_inputs_hash",
    "compute_items_hash",
    "compute_params_hash",
    "compute_tree_hash",
    "delete_abandoned_items",
    "delete_finished_items",
    "enforce_cache_budget",
    "hash_bytes",
    "hash_file",
    "ingest_directory",
    "ingest_file",
    "ingest_outputs",
    "items_hash_parts",
    "link_or_copy",
    "load_cache_max_size",
    "make_readonly",
    "make_writable",
    "materialize_directory",
    "materialize_input_directory",
    "materialize_input_file",
    "materialize_inputs",
    "parse_size_bytes",
    "resolve_own_agent_config",
    "safe_rmtree",
    "write_result_manifest",
]
