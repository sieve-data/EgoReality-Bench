"""Read annotations from local files or Google Cloud Storage without a cache."""

from pathlib import Path


def is_remote(uri: str) -> bool:
    return uri.startswith("gs://")


def read_bytes(uri: str) -> bytes:
    if is_remote(uri):
        from google.cloud import storage
        from google.api_core.exceptions import NotFound

        bucket, _, key = uri.removeprefix("gs://").partition("/")
        try:
            return storage.Client().bucket(bucket).blob(key).download_as_bytes()
        except NotFound as exc:
            raise FileNotFoundError(uri) from exc
    return Path(uri.removeprefix("file://")).read_bytes()
