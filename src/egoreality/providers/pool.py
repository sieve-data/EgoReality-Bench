"""A Vertex client using the caller's explicit project or application defaults."""

import os
from dataclasses import dataclass
from google import genai


@dataclass(frozen=True)
class ClientMeta:
    project: str | None
    location: str | None


class ClientPool:
    def __init__(self, *, mode: str = "vertex", project: str | None = None):
        if mode != "vertex":
            raise ValueError("only Vertex is supported")
        project = project or os.environ.get("GOOGLE_CLOUD_PROJECT")
        location = os.environ.get("GOOGLE_CLOUD_LOCATION", "global")
        self.meta = ClientMeta(project, location)
        self.client = genai.Client(vertexai=True, project=project, location=location)

    async def get_client(self) -> tuple[genai.Client, ClientMeta]:
        return self.client, self.meta

    async def record_status(self, meta: ClientMeta, status: int | None) -> None:
        # Provider retry/backoff is implemented by the caller; no cross-project pool.
        pass

    async def close(self) -> None:
        await self.client.aio.aclose()
        self.client.close()
