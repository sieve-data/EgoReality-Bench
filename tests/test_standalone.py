"""Regression checks for standalone benchmark storage and media preparation."""

import asyncio
import json
from pathlib import Path

import av
import numpy as np
import pytest

from egoreality.generation.clients import load_credentials
from egoreality.generation.evidence import (
    ReferenceClip,
    ReferenceRun,
    clip_evidence,
    EvidenceMismatch,
    _frame_settings,
)
from egoreality.generation.storage import Store
from egoreality.evaluator.replay import ReplayJudge
from egoreality.media.transport import StorageAuthResolver, probe, run_sync
from egoreality.taxonomy.config import RunConfig
from egoreality.taxonomy.records import Interval
from egoreality.taxonomy.results import Source
from egoreality.taxonomy.source import freeze


async def test_credentials_use_only_requested_environment_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    monkeypatch.delenv("ALICLOUD_API_KEY", raising=False)
    creds = await load_credentials({"openai"}, vertex_project=None)
    assert creds.keys == {"openai": "fake-test-key"}
    with pytest.raises(ValueError, match="ALICLOUD_API_KEY"):
        await load_credentials({"alicloud"}, vertex_project=None)


async def test_local_video_preparation_and_frozen_evidence(tmp_path, monkeypatch):
    path = tmp_path / "video.mp4"
    with av.open(str(path), "w") as container:
        stream = container.add_stream("mpeg4", rate=10)
        stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"
        for i in range(20):
            frame = av.VideoFrame.from_ndarray(
                np.full((48, 64, 3), i * 10, dtype=np.uint8), format="rgb24"
            )
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    width, height, duration, origin = await probe(str(path))
    assert (width, height, duration) == (64, 48, 2.0)
    source = await freeze(
        Source(
            clip_id="test",
            uri=str(path),
            assigned_interval=Interval(start_s=0, end_s=2),
        ),
        StorageAuthResolver(),
    )
    config = RunConfig(run_id="test")
    from egoreality.generation.evidence import VideoProbe

    clip = ReferenceClip(
        "test", source, None, VideoProbe(width, height, duration, origin)
    )
    reference = ReferenceRun(
        "fixture/runs/test",
        "config-hash",
        config,
        (clip,),
        config.defaults.model_dump(mode="json"),
    )
    store = Store(str(tmp_path / "output"))
    first = await clip_evidence(reference, clip, store)
    assert [f.timestamp_s for f in first.frames.frames] == [0.0, 0.5, 1.0, 1.5]

    async def fail_rebuild(*args):
        raise AssertionError("frozen evidence must not be decoded again")

    monkeypatch.setattr("egoreality.generation.evidence._rebuild", fail_rebuild)
    second = await clip_evidence(reference, clip, store)
    assert second.frame_set_sha256 == first.frame_set_sha256
    frame_path = (
        tmp_path / "output" / "evidence" / first.preparation_id / "frames/0000.jpg"
    )
    frame_path.write_bytes(b"corrupt")
    with pytest.raises(EvidenceMismatch, match="missing or changed"):
        await clip_evidence(reference, clip, store)


def _blocked_worker():
    import time

    time.sleep(30)


async def test_decoder_deadline_terminates_worker():
    with pytest.raises(TimeoutError):
        await run_sync(_blocked_worker, timeout_s=0.1)


def test_frame_settings_ignore_annotation_metadata_without_mutating_source():
    settings = {
        "taxonomy": "source-taxonomy",
        "defaults": {"prompt_version": "source-prompt"},
    }
    lifted = _frame_settings(settings)
    assert "taxonomy" not in lifted
    assert "prompt_version" not in lifted["defaults"]
    assert settings["taxonomy"] == "source-taxonomy"


def test_gcs_reader_pins_object_generation(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from egoreality.media import transport

    captured = {}

    class Bucket:
        def blob(self, name, *, generation):
            captured["generation"] = generation
            captured["name"] = name
            return self

        @contextmanager
        def open(self, mode, **kwargs):
            yield "version-pinned-reader"

    @contextmanager
    def opened(reader):
        assert reader == "version-pinned-reader"
        yield "container"

    monkeypatch.setattr(
        transport,
        "_blob",
        lambda uri: SimpleNamespace(name="video.mp4", bucket=Bucket()),
    )
    monkeypatch.setattr(transport.av, "open", opened)
    with transport.open_input_container(
        transport.PyAVInput("gs://bucket/video.mp4", 123), io_timeout_s=30
    ) as container:
        assert container == "container"
    assert captured == {"name": "video.mp4", "generation": 123}


async def test_reference_loader_preserves_stored_identity_metadata(tmp_path):
    from egoreality.generation.evidence import load_reference_run

    defaults = {
        "fps": 3,
        "provider": "example-provider",
        "model": "example-model",
        "prompt_version": "saved-prompt",
    }
    store = Store(str(tmp_path))
    await store.write_json(
        "config.json",
        {
            "config_hash": "saved-hash",
            "settings": {
                "defaults": defaults,
                "destination_prefix": "/local/output",
                "repair": {
                    "call": {"fps": 4, "provider": "example-provider"},
                    "max_attempts": 2,
                },
                "overrides": {"actions": {"fps": 5, "temperature": 1}},
            },
        },
    )
    await store.write_json(
        "manifest.json", {"clips": [{"clip_id": "clip", "uri": "/local/video.mp4"}]}
    )
    await store.write_json("runs/test/clips/clip/prepared.json", {"duration_s": 2})
    reference = await load_reference_run(str(tmp_path / "runs/test"))
    assert reference.config_hash == "saved-hash"
    assert all(reference.render[k] == v for k, v in defaults.items())
    assert reference.run_config.defaults.fps == 3
    assert reference.run_config.for_call("actions").fps == 5
    assert reference.run_config.repair.call.fps == 4
    assert "provider" not in reference.run_config.defaults.model_dump()
