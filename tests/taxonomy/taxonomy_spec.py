"""Read the checked-in snapshot of the taxonomy spec for contract tests.

The snapshot contains field tables, dependencies and examples extracted from
the source specification. Tests compare the code against this contract.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

SNAPSHOT = Path(__file__).parent / "taxonomy_spec_snapshot.md"
_CODE = re.compile(r"<code>([^<]+)</code>")
_SECTION = re.compile(r"^## \d+\. (\S+)$")


@dataclass
class SpecField:
    name: str
    required_line: str = ""
    context_line: str = ""
    # Subfield path -> the allowed values its table row lists.
    values: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # The same rows' values over the whole cell, for rows grouped by sentence.
    cell_values: dict[str, tuple[str, ...]] = field(default_factory=dict)
    examples: list[dict[str, object]] = field(default_factory=list)


def codes(text: str) -> tuple[str, ...]:
    return tuple(_CODE.findall(text))


def _first_clause(text: str) -> str:
    """The cell or sentence up to its first clause break."""
    return re.split(r"; |\. ", text, maxsplit=1)[0]


def load() -> dict[str, SpecField]:
    fields: dict[str, SpecField] = {}
    current: SpecField | None = None
    in_json = False
    block: list[str] = []
    for line in SNAPSHOT.read_text().splitlines():
        if match := _SECTION.match(line):
            current = SpecField(match.group(1).replace("\\_", "_"))
            fields[current.name] = current
            continue
        if current is None:
            continue
        if line.strip() == "```json":
            in_json, block = True, []
            continue
        if in_json:
            if line.strip() == "```":
                in_json = False
                data = json.loads("\n".join(block))
                current.examples += [
                    r for r in data[current.name] if isinstance(r, dict)
                ]
            else:
                block.append(line)
            continue
        plain = re.sub(r"<(?!/?code)[^>]+>", "", line)
        if plain.startswith("Upstream — required:"):
            current.required_line = plain
        elif plain.startswith("Upstream — grounding/context:"):
            current.context_line = plain
        elif line.startswith("| <code>"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            subfield = re.sub(r"<[^>]+>", "", cells[0])
            allowed = codes(_first_clause(cells[-1]))
            if len(allowed) >= 2:
                current.values[subfield] = allowed
                current.cell_values[subfield] = codes(cells[-1])
    return fields


def required(spec: SpecField, names: tuple[str, ...]) -> set[str]:
    """Fields named in the required line, before its first clause break."""
    text = _first_clause(spec.required_line.removeprefix("Upstream — required:"))
    return {c for c in codes(text) if c in names}


_EXCLUDED = re.compile(r"(?:do not supply|No) <code>([^<]+)</code>")


def context(spec: SpecField, names: tuple[str, ...]) -> set[str]:
    """Fields the grounding line offers, without the ones it rules out."""
    return {c for c in codes(spec.context_line) if c in names} - excluded(spec)


def excluded(spec: SpecField) -> set[str]:
    """Fields the grounding line says must not be supplied."""
    return set(_EXCLUDED.findall(spec.context_line))
