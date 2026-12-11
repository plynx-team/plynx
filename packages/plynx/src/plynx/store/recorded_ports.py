"""Project run-owned execution manifests and content-addressed artifacts for history."""

from __future__ import annotations

import re
from pathlib import Path

from plynx_sdk.protocol import InputsManifest, ResultManifest

from plynx.api_models import NodeStatus, RecordedPort, RunState
from plynx.cas.blob_store import BlobStore


def recorded_ports(run: RunState, run_dir: Path, blobs: BlobStore) -> list[RecordedPort]:
    result = []
    featured: dict[str, list[str]] = {}
    if run.workflow_snapshot:
        for stage in run.workflow_snapshot.stages.values():
            for declaration in stage.outputs:
                node_id, separator, port = declaration.ref.removeprefix("$").partition(".")
                if separator:
                    featured.setdefault(node_id, []).append(port)

    for nid, node in run.nodes.items():
        inputs = {}
        outputs = {}
        node_dir = run_dir / "nodes" / nid
        inputs_known = outputs_known = False
        try:
            inputs = InputsManifest.from_json((node_dir / "inputs.json").read_bytes()).inputs
            inputs_known = True
        except (OSError, ValueError):
            pass
        try:
            outputs = ResultManifest.from_json((node_dir / "result.json").read_bytes()).outputs
            outputs_known = True
        except (OSError, ValueError):
            pass

        for key, value in run.run_inputs.items():
            prefix = nid + "."
            if key.startswith(prefix) and key[len(prefix) :] not in inputs:
                port = key[len(prefix) :]
                entry = RecordedPort(
                    node_id=nid, port=port, direction="input", status="submitted", value=value
                )
                if node.status != NodeStatus.PENDING and (node.attempt or node.cache_hit):
                    if inputs_known and value is None and run.input_sources.get(key) == "default":
                        entry.status = "consumed"
                        entry.value = {"kind": "scalar", "value": None}
                    elif not inputs_known:
                        entry.status = "unavailable"
                result.append(entry)
        for port in featured.get(nid, []):
            if port not in outputs:
                result.append(
                    RecordedPort(
                        node_id=nid,
                        port=port,
                        direction="output",
                        status="unavailable"
                        if not outputs_known and node.status == NodeStatus.SUCCESS
                        else "never_produced",
                    )
                )

        for direction, ports in (("input", inputs), ("output", outputs)):
            for name, item in ports.items():
                value = item.to_dict()
                entry = RecordedPort(
                    node_id=nid,
                    port=name,
                    direction="input" if direction == "input" else "output",
                    status="consumed" if direction == "input" else "produced",
                    value=value,
                )
                hashes = []
                if value["kind"] == "file":
                    hashes = [value["sha256"]]
                elif value["kind"] == "directory":
                    if value.get("entries") is None:
                        entry.status = "unavailable"
                    hashes = [f["sha256"] for f in value.get("entries", [])]
                if any(not re.fullmatch("[0-9a-f]{64}", sha) for sha in hashes):
                    entry.status = "unavailable"
                elif any(not blobs.exists(sha) for sha in hashes):
                    entry.status = "cleaned_up"
                result.append(entry)
    return result
