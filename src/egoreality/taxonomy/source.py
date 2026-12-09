"""Pin and verify source metadata through the authenticated storage resolver."""

from egoreality.media.transport import StorageAuthResolver
from egoreality.taxonomy.results import Source


async def freeze(
    source: Source, resolver: StorageAuthResolver, max_bytes: int | None = None
) -> Source:
    """Pin object metadata before any model calls; an etag is not a content hash."""
    client, bucket, key = resolver.get_storage_client_from_uri(source.uri)
    metadata = await client.get_object_metadata(bucket, key)
    if (
        metadata["size"] <= 0
        or not metadata["etag"]
        or (max_bytes is not None and metadata["size"] > max_bytes)
    ):
        raise ValueError("source needs a nonempty version and must fit the byte budget")
    if source.size_bytes is not None and source.size_bytes != metadata["size"]:
        raise ValueError("manifest source size has changed")
    if source.etag is not None and source.etag.strip('"') != metadata["etag"].strip(
        '"'
    ):
        raise ValueError("manifest source etag has changed")
    return source.model_copy(
        update={"size_bytes": metadata["size"], "etag": metadata["etag"]}
    )
