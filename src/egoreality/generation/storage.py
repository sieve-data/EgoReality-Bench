"""Create-only object storage under a local directory or a ``gs://`` prefix.

Experiments follow the pipeline's rule: a written object is never replaced. A
write of identical bytes is a no-op, so an interrupted run can be resumed; a
write of different bytes is refused.
"""

import asyncio
import json
from pathlib import Path

from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import storage


class ObjectConflict(Exception):
    """A different object already exists at a create-only path."""

    def __init__(self, uri: str) -> None:
        super().__init__("a different object already exists at a create-only path")
        self.uri = uri


class Store:
    def __init__(self, root: str) -> None:
        self.root = root.rstrip("/")
        self._gcs: storage.Client | None = None

    @property
    def remote(self) -> bool:
        return self.root.startswith("gs://")

    def uri(self, path: str) -> str:
        return f"{self.root}/{path.lstrip('/')}"

    def _blob(self, path: str) -> storage.Blob:
        if self._gcs is None:
            self._gcs = storage.Client()
        bucket, _, prefix = self.uri(path).removeprefix("gs://").partition("/")
        return self._gcs.bucket(bucket).blob(prefix)

    async def read(self, path: str) -> bytes | None:
        if not self.remote:
            target = Path(self.uri(path))
            return await asyncio.to_thread(
                lambda: target.read_bytes() if target.exists() else None
            )

        def download() -> bytes | None:
            try:
                return self._blob(path).download_as_bytes()
            except NotFound:
                return None

        return await asyncio.to_thread(download)

    async def read_json(self, path: str) -> object | None:
        data = await self.read(path)
        return None if data is None else json.loads(data)

    async def write(self, path: str, data: bytes, content_type: str) -> None:
        """Create ``path``; identical existing bytes are fine, different ones are not."""
        if self.remote:

            def upload() -> bool:
                try:
                    self._blob(path).upload_from_string(
                        data, content_type=content_type, if_generation_match=0
                    )
                    return True
                except PreconditionFailed:
                    return False

            created = await asyncio.to_thread(upload)
        else:
            target = Path(self.uri(path))

            def create() -> bool:
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with target.open("xb") as handle:
                        handle.write(data)
                    return True
                except FileExistsError:
                    return False

            created = await asyncio.to_thread(create)
        if not created and await self.read(path) != data:
            raise ObjectConflict(self.uri(path))

    async def delete(self, path: str) -> None:
        """Remove ``path``; a missing object is fine."""
        if self.remote:

            def remove() -> None:
                try:
                    self._blob(path).delete()
                except NotFound:
                    pass

            await asyncio.to_thread(remove)
            return
        target = Path(self.uri(path))
        await asyncio.to_thread(lambda: target.unlink(missing_ok=True))

    async def write_json(self, path: str, value: object) -> None:
        data = json.dumps(value, indent=2, sort_keys=True, default=str).encode()
        await self.write(path, data, "application/json")
