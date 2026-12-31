from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from rcc_graph.storage.objects import LocalStore, PreconditionFailed, S3Store, open_store
from rcc_graph.storage.revisions import Inputs, LeaseHeld, RevisionStore
from rcc_graph.storage.snapshots import InvalidGraph, dump_snapshot, graph_version, load_snapshot, validate_graph
from tests.conftest import build_synthetic


@pytest.fixture(params=["local", "s3"])
def store(request, tmp_path: Path):
    if request.param == "local":
        yield LocalStore(tmp_path / "objects")
        return
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")
    with moto.mock_aws():
        client = boto3.client("s3", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
        client.create_bucket(Bucket="rcc-test")
        yield S3Store("rcc-test", "graph", client=client)


def test_round_trip_and_listing(store):
    assert store.get("a/missing") is None
    etag = store.put("a/one", b"1")
    assert store.get("a/one") == (b"1", etag)
    store.put("a/two", b"2")
    store.put("b/three", b"3")
    assert store.list("a/") == ["a/one", "a/two"]
    store.delete("a/one")
    store.delete("a/one")
    assert store.list("") == ["a/two", "b/three"]


def test_conditional_writes(store):
    first = store.put("pointer", b"1", if_absent=True)
    with pytest.raises(PreconditionFailed):
        store.put("pointer", b"2", if_absent=True)
    second = store.put("pointer", b"2", if_match=first)
    with pytest.raises(PreconditionFailed):
        store.put("pointer", b"3", if_match=first)
    assert store.get("pointer") == (b"2", second)
    with pytest.raises(PreconditionFailed):
        store.put("gone", b"x", if_match=first)


def test_only_one_concurrent_writer_wins(tmp_path: Path):
    store = LocalStore(tmp_path)
    etag = store.put("pointer", b"start")
    wins: list[int] = []

    def attempt(number: int) -> None:
        try:
            store.put("pointer", str(number).encode(), if_match=etag)
            wins.append(number)
        except PreconditionFailed:
            pass

    threads = [threading.Thread(target=attempt, args=(n,)) for n in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(wins) == 1
    assert store.get("pointer").body == str(wins[0]).encode()


def test_local_store_rejects_keys_outside_its_root(tmp_path: Path):
    with pytest.raises(ValueError, match="escapes"):
        LocalStore(tmp_path / "root").put("../outside", b"x")


def test_open_store_rejects_unknown_schemes():
    with pytest.raises(ValueError, match="Unsupported"):
        open_store("ftp://x")


# --- publisher lease ---


def test_lease_excludes_other_runs_and_is_released(store):
    revisions = RevisionStore(store)
    with revisions.publish_lease("run-1"), pytest.raises(LeaseHeld, match="run-1"), revisions.publish_lease("run-2"):
        pass
    with revisions.publish_lease("run-2"):
        pass


def test_a_retry_of_the_same_run_takes_its_lease_back(store):
    revisions = RevisionStore(store)
    revisions._acquire("run-1", 600, time.time)  # the first attempt crashed without releasing
    with revisions.publish_lease("run-1"):
        pass


def test_an_expired_lease_can_be_taken_over(store):
    revisions = RevisionStore(store)
    revisions._acquire("crashed", 60, lambda: time.time() - 120)
    with revisions.publish_lease("run-2"):
        pass


def test_a_long_publish_keeps_renewing_its_lease(store):
    revisions = RevisionStore(store)
    with revisions.publish_lease("run-1", ttl=0.8):
        time.sleep(1.6)
        with pytest.raises(LeaseHeld), revisions.publish_lease("run-2"):
            pass


# --- pointer and snapshots ---


def test_pointer_moves_only_from_the_state_that_was_read(store, synthetic_graph):
    revisions = RevisionStore(store)
    revisions.activate(synthetic_graph, "v1", Inputs(), "Entities", None)
    _, etag = revisions.active_with_etag()
    revisions.activate(synthetic_graph, "v2", Inputs(), "Entities", etag)
    with pytest.raises(PreconditionFailed):
        revisions.activate(synthetic_graph, "v3", Inputs(), "Entities", etag)
    pointer = revisions.active()
    assert pointer.version == "v2"
    assert [entry.version for entry in pointer.history] == ["v2", "v1"]


def test_snapshot_pruning_keeps_the_newest_revisions(store, synthetic_graph):
    revisions = RevisionStore(store)
    for version in ("v1", "v2", "v3"):
        revisions.save_revision(version, synthetic_graph)
        _, etag = revisions.active_with_etag()
        revisions.activate(synthetic_graph, version, Inputs(), "Entities", etag)
    revisions.prune_snapshots(keep=2)
    assert store.list("revisions/") == ["revisions/v2/graph.zip", "revisions/v3/graph.zip"]


def test_snapshot_holds_no_customer_identifiers(synthetic_graph):
    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(dump_snapshot(synthetic_graph))) as archive:
        text = "".join(archive.read(name).decode() for name in archive.namelist())
    for secret in ("@example.com", "hunter2", "555-123-4567", "prod-db-main", "998877"):
        assert secret not in text


def test_version_ignores_build_order_but_not_content():
    one, two = build_synthetic(), build_synthetic()
    two.nodes = dict(reversed(two.nodes.items()))
    assert graph_version(one) == graph_version(two)
    next(iter(two.nodes.values()))["name"] = "changed"
    assert graph_version(one) != graph_version(two)


def test_validation_rejects_broken_graphs():
    graph = build_synthetic()
    next(n for n in graph.nodes.values() if n["kind"] == "MonthlyRevenue")["props"]["latestCents"] += 1
    with pytest.raises(InvalidGraph, match="Monthly totals"):
        validate_graph(graph)

    graph = build_synthetic()
    next(iter(graph.nodes.values()))["name"] = "someone@example.com"
    with pytest.raises(InvalidGraph, match="email"):
        validate_graph(graph)

    graph = build_synthetic()
    graph.resolved.append(graph.resolved[0])
    with pytest.raises(InvalidGraph, match="more than once"):
        validate_graph(graph)


def test_truncated_snapshot_is_rejected(synthetic_graph):
    import io
    import zipfile

    source = zipfile.ZipFile(io.BytesIO(dump_snapshot(synthetic_graph)))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as target:
        for name in source.namelist():
            body = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(body)
                manifest["nodes"] += 1
                body = json.dumps(manifest).encode()
            target.writestr(name, body)
    with pytest.raises(InvalidGraph, match="Incomplete"):
        load_snapshot(buffer.getvalue())
