"""Seed an existing run from ordinary result manifests for the browser suite."""

import base64
import shutil
import sys
from pathlib import Path

from plynx.api_models import NodeStatus, RunStatus
from plynx.cas import BlobStore
from plynx.store import RunStore
from plynx_sdk.protocol import DirectoryEntry, ResultDirectoryValue, ResultFileValue, ResultManifest

WORKFLOW = b"""version: 1
name: preview_fixture
stages:
  report:
    title: Report
    outputs:
      - ref: $bundle.bundle
        label: Artifacts
      - ref: $cloud.file
        label: Point cloud
      - ref: $roll.file
        label: Piano roll
      - ref: $oversized.file
        label: Large report
nodes:
  bundle:
    op: standard_io/files:BundleDirectory
    stage: report
  cloud: {op: "standard_io/demo:WriteText", stage: report}
  roll: {op: "standard_io/demo:WriteText", stage: report}
  boundary: {op: "standard_io/demo:WriteText", stage: report}
  oversized: {op: "standard_io/demo:WriteText", stage: report}
  svg: {op: "standard_io/demo:WriteText", stage: report}
  pdf: {op: "standard_io/demo:WriteText", stage: report}
"""
FIXTURES = Path(__file__).parent
HTML_LIMIT = 2_097_152
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l2QAAAAASUVORK5CYII="
)
WEBM = base64.b64decode(
    "GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAAHqEU2bdLpNu4tTq4QVSalmU6yB"
    "oU27i1OrhBZUrmtTrIHGTbuMU6uEElTDZ1OsggEiTbuMU6uEHFO7a1OsggHU7AEAAAAAAABZAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAVSalmoCrXsYMPQkBNgIRMYXZmV0GETGF2ZkSJiECPQAAAAAAAFlSua9euAQAAAAAAAE7XgQFz"
    "xYgAAAAAAAAAAZyBACK1nIN1bmSIgQCGhVZfVlA4g4EBI+ODhB3NZQDgkLCBELqBEJqBAlWwhFW5gQFV7oEA7AEA"
    "AAAAAAACAAASVMNn0HNzzWPAi2PFiAAAAAAAAAABZ8iYRaOHRU5DT0RFUkSHi0xhdmMgbGlidnB4Z8ihRaOIRFVS"
    "QVRJT05Eh5MwMDowMDowMS4wMDAwMDAwMDAAH0O2ddjngQCjvIEAAICwAgCdASoQABAAAEcIhYWIhYSIAgICdaoD"
    "+AIM/SgA/v9NEv/8WFfxYV/FhX/xYV/8/M7txfzmAKOVgQH0ALEBAAUQrAAYABhYL/QACAAAHFO7a5G7j7OBALeK"
    "94EB8YIBd/CBAw=="
)


def seed(store: RunStore) -> str:
    blobs = BlobStore.from_workspace(Path.cwd())

    def entry(path: str, data: bytes) -> DirectoryEntry:
        digest, size = blobs.put_bytes(data)
        return DirectoryEntry(path, digest, size)

    image_digest, image_size = blobs.put_bytes(PNG)
    cloud = (FIXTURES / "point-cloud.html").read_bytes()
    piano = (FIXTURES / "piano-roll.html").read_bytes()
    svg = (FIXTURES / "scripted.svg").read_bytes()
    boundary = cloud.ljust(HTML_LIMIT, b" ")
    oversized = boundary + b" "
    entries = [
        entry("train/metrics.csv", b"split,accuracy\ntrain,0.95\n"),
        entry("train/nested/score é #%25.csv", b"split,accuracy\nnested,0.96\n"),
        entry("test/metrics.csv", b"split,accuracy\ntest,0.92\n"),
        entry("test/shape.json", b'{"kind":"scalar","value":"literal"}'),
        entry("test/manifest.json", b'{"kind":"directory","tree_sha256":"x","entries":[]}'),
        entry("reports/nested/piano é #%25.htm", piano),
        entry("reports/nested/piano-notes.md", b"# Piano notes"),
        entry("reports/diagram.svg", svg),
        entry("reports/nested/large é #%25.htm", oversized),
        entry("video.webm", WEBM),
        entry("train/slow.csv", b"split,accuracy\nslow,0.1\n"),
        DirectoryEntry("train/stale.csv", "f" * 64, 20),
        DirectoryEntry("huge.bin", "e" * 64, 200 * 1024 * 1024 + 1),
        *(
            DirectoryEntry(f"train/images/image-{i:03}.png", image_digest, image_size)
            for i in range(1, 203)
        ),
        *(
            DirectoryEntry(
                f"archive/records/record-{i:05}-{'x' * 100}.txt", image_digest, image_size
            )
            for i in range(10000)
        ),
    ]
    files = {
        "cloud": ("point-cloud.html", "application/octet-stream", cloud),
        "roll": ("piano-roll", "text/html", piano),
        "boundary": ("boundary.html", "text/html", boundary),
        "oversized": ("oversized.htm", "text/html", oversized),
        "svg": ("scripted.svg", "image/svg+xml", svg),
        "pdf": ("report.pdf", "application/pdf", b"%PDF-1.7\n%%EOF\n"),
    }
    run_id = store.create_run(
        workflow_path="workflows/preview_fixture.yaml",
        workflow_bytes=WORKFLOW,
        node_ids=["bundle", *files],
    )
    result = ResultManifest(
        status="SUCCESS",
        cache_key="preview_fixture",
        cache_hit=False,
        started_at=1000.0,
        finished_at=1001.0,
        outputs={"bundle": ResultDirectoryValue("a" * 64, entries)},
    )
    results = {"bundle": result}
    for node, (name, media, data) in files.items():
        digest, size = blobs.put_bytes(data)
        results[node] = ResultManifest(
            status="SUCCESS",
            cache_key="preview_fixture",
            cache_hit=False,
            started_at=1000.0,
            finished_at=1001.0,
            outputs={"file": ResultFileValue(digest, size, media, name)},
        )
    for node, node_result in results.items():
        node_dir = store.node_dir(run_id, node)
        node_dir.mkdir(parents=True, exist_ok=True)
        (node_dir / "result.json").write_text(node_result.to_json(), encoding="utf-8")
        store.update_node_status(run_id, node, NodeStatus.SUCCESS)
    store.update_run_status(run_id, RunStatus.SUCCESS)
    return run_id


if __name__ == "__main__":
    store = RunStore(Path.cwd())
    if len(sys.argv) > 1:
        store.delete_run(sys.argv[1])
        shutil.rmtree(store.run_dir(sys.argv[1]))
    else:
        print(seed(store))
