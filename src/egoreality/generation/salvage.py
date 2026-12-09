"""Read the complete fields of an answer, even one cut off part way.

A model that runs out of output budget stops mid-JSON. Every field written
before the cut is still whole, so the generator keeps those and asks only for
the rest.
"""

import json
from collections.abc import Collection

from pydantic import JsonValue

_DECODER = json.JSONDecoder()
_WHITESPACE = " \t\n\r"


def _skip(text: str, index: int) -> int:
    while index < len(text) and text[index] in _WHITESPACE:
        index += 1
    return index


def complete_fields(text: str, names: Collection[str]) -> dict[str, list[JsonValue]]:
    """Each named field whose list value parses completely, in answer order.

    Reading stops at the first value that does not parse, since nothing after a
    cut is whole. Keys not in ``names`` and values that are not lists are
    skipped; text before the first ``{`` (such as a code fence) is ignored.
    """
    found: dict[str, list[JsonValue]] = {}
    index = text.find("{")
    if index < 0:
        return found
    index += 1
    while True:
        index = _skip(text, index)
        if index >= len(text) or text[index] == "}":
            return found
        try:
            key, index = _DECODER.raw_decode(text, index)
        except json.JSONDecodeError:
            return found
        index = _skip(text, index)
        if not isinstance(key, str) or index >= len(text) or text[index] != ":":
            return found
        try:
            value, index = _DECODER.raw_decode(text, _skip(text, index + 1))
        except json.JSONDecodeError:
            return found
        if key in names and isinstance(value, list):
            found[key] = value  # pyright: ignore[reportUnknownVariableType]
        index = _skip(text, index)
        if index < len(text) and text[index] == ",":
            index += 1
