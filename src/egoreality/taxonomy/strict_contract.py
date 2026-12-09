"""Strict-output encoding for the taxonomy request contract.

OpenAI requires closed objects and every property to be required. Qwen gets the
same closed schema in its prompt.
"""

from pydantic import JsonValue


def close_schema(node: dict[str, JsonValue]) -> None:
    ordering = node.pop("propertyOrdering", None)
    properties = node.get("properties")
    if isinstance(ordering, list) and isinstance(properties, dict):
        # OpenAI uses property insertion order instead of Gemini's keyword.
        node["properties"] = {
            name: properties[name]
            for name in ordering
            if isinstance(name, str) and name in properties
        } | properties
    node.pop("default", None)
    if "$ref" in node and len(node) > 1:
        # OpenAI rejects annotated references even though JSON Schema permits
        # them. Keep the guidance beside a single-branch union, not beside $ref.
        ref = node.pop("$ref")
        if node.keys() - {"description", "title"}:
            raise ValueError("unsupported constraints beside a strict schema reference")
        node["anyOf"] = [{"$ref": ref}]
    if node.get("type") == "object":
        # Every record has fixed keys; a free-form map has no strict encoding.
        if isinstance(node.get("additionalProperties"), dict):
            raise ValueError("strict schemas need fixed object properties")
        properties = node.get("properties", {})
        if not isinstance(properties, dict):
            raise ValueError("schema properties must be an object")
        node["additionalProperties"] = False
        node["required"] = list(properties)
    for key in ("$defs", "properties"):
        children = node.get(key)
        if isinstance(children, dict):
            for child in children.values():
                if isinstance(child, dict):
                    close_schema(child)
    child = node.get("items")
    if isinstance(child, dict):
        close_schema(child)
    for key in ("anyOf", "oneOf", "prefixItems"):
        children = node.get(key)
        if isinstance(children, list):
            for child in children:
                if isinstance(child, dict):
                    close_schema(child)
