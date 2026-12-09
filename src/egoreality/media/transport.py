"""Local/GCS media access with decode work isolated in bounded spawn processes."""

import asyncio
import hashlib
import multiprocessing
import os
import time
from contextlib import contextmanager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import av


def redact_url_query_credentials(uri: str) -> str:
    parsed = urlsplit(uri)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


@dataclass(frozen=True)
class PyAVInput:
    uri: str
    generation: int | None = None


def _blob(uri: str):
    from google.cloud import storage

    bucket, _, key = uri.removeprefix("gs://").partition("/")
    return storage.Client().bucket(bucket).blob(key)


async def build_pyav_input_async(*, uri: str) -> PyAVInput:
    if uri.startswith("gs://"):
        blob = _blob(uri)
        await asyncio.to_thread(blob.reload)
        return PyAVInput(uri, int(blob.generation))
    if "://" in uri and not uri.startswith("file://"):
        raise ValueError("media sources must be local files or gs:// objects")
    return PyAVInput(uri.removeprefix("file://"))


@contextmanager
def open_input_container(spec: PyAVInput, *, io_timeout_s: float):
    if spec.uri.startswith("gs://"):
        blob = _blob(spec.uri)
        blob = blob.bucket.blob(blob.name, generation=spec.generation)
        with blob.open(
            "rb", chunk_size=8 * 1024 * 1024, timeout=io_timeout_s
        ) as reader:
            with av.open(reader) as container:
                yield container
    else:
        with av.open(spec.uri) as container:
            yield container


def _worker(connection, function, args, kwargs) -> None:
    try:
        connection.send((True, function(*args, **kwargs)))
    except Exception as exc:
        connection.send((False, exc))
    finally:
        connection.close()


async def run_sync(function, *args, timeout_s: float, **kwargs):
    """Kill the worker on deadline or cancellation, including a blocked decoder."""
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_worker, args=(sender, function, args, kwargs))
    process.start()
    sender.close()
    try:
        async with asyncio.timeout(timeout_s):
            while not receiver.poll():
                if not process.is_alive():
                    raise RuntimeError("media worker exited without a result")
                await asyncio.sleep(0.02)
            success, result = await asyncio.to_thread(receiver.recv)
        if not success:
            raise result
        return result
    finally:
        if process.is_alive():
            process.terminate()
        await asyncio.to_thread(process.join, 2)
        if process.is_alive():
            process.kill()
            await asyncio.to_thread(process.join)
        receiver.close()


@dataclass
class VideoAsset:
    asset_uri: str
    width_px: int
    height_px: int
    total_duration_s: float
    pts_origin_s: float
    audio_codec: str = ""


class _Limiter:
    @asynccontextmanager
    async def limit(self, count: int):
        yield


@dataclass
class ConcurrencyBundle:
    threads: int
    limiter: _Limiter


def setup_concurrency(
    *, kind: str, threads_env: str, tune_policy: str
) -> ConcurrencyBundle:
    return ConcurrencyBundle(max(1, int(os.environ.get(threads_env, "4"))), _Limiter())


class _StorageClient:
    async def get_object_metadata(self, bucket: str, key: str) -> dict:
        def read():
            if bucket:
                blob = _blob(f"gs://{bucket}/{key}")
                blob.reload()
                return {"size": blob.size, "etag": blob.etag}
            path = Path(key)
            with path.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            return {"size": path.stat().st_size, "etag": digest}

        return await asyncio.to_thread(read)


class StorageAuthResolver:
    def get_storage_client_from_uri(self, uri: str):
        if uri.startswith("gs://"):
            bucket, _, key = uri.removeprefix("gs://").partition("/")
            return _StorageClient(), bucket, key
        if "://" in uri and not uri.startswith("file://"):
            raise ValueError("media sources must be local files or gs:// objects")
        return _StorageClient(), "", uri.removeprefix("file://")


def _probe(spec: PyAVInput) -> tuple[int, int, float, float]:
    with open_input_container(spec, io_timeout_s=30) as container:
        if not container.streams.video:
            raise ValueError("no video stream")
        stream = container.streams.video[0]
        origin = float((stream.start_time or 0) * stream.time_base)
        duration = (
            float(stream.duration * stream.time_base)
            if stream.duration is not None
            else float(container.duration or 0) / av.time_base
        )
        if duration <= 0:
            raise ValueError("cannot establish source duration")
        return stream.width, stream.height, duration, origin


async def probe(uri: str) -> tuple[int, int, float, float]:
    spec = await build_pyav_input_async(uri=uri)
    return await run_sync(_probe, spec, timeout_s=120)
