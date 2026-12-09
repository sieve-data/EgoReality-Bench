"""What one clip's evaluation carries from step to step.

Matching runs parent by parent (entities, actions, task nodes, criteria). Each
step saves its result here; the scoring of child fields only reads it.
"""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field

from egoreality.taxonomy import models as m

from egoreality.evaluator.judge import Judge
from egoreality.evaluator.stats import Json
from egoreality.evaluator.temporal import Span


def as_json(value: object) -> Json:
    """A JSON-shaped value typed as ``Json`` (cards are built as plain objects)."""
    return json.loads(json.dumps(value))


@dataclass(frozen=True)
class Group:
    """Reference and predicted records that correspond, as one group."""

    gid: str
    references: tuple[str, ...]
    predictions: tuple[str, ...]

    @property
    def shape(self) -> str:
        r = "1" if len(self.references) == 1 else "n"
        p = "1" if len(self.predictions) == 1 else "n"
        return f"{r}:{p}".replace("n:n", "n:m")


@dataclass
class Grouping:
    """Groups of one parent field, with each record's group and the records it
    was linked to directly (its partners on the other side)."""

    groups: list[Group] = field(default_factory=list[Group])
    by_reference: dict[str, str] = field(default_factory=dict[str, str])
    by_prediction: dict[str, str] = field(default_factory=dict[str, str])
    reference_partners: dict[str, set[str]] = field(default_factory=dict[str, set[str]])
    prediction_partners: dict[str, set[str]] = field(
        default_factory=dict[str, set[str]]
    )

    def add(self, group: Group) -> None:
        self.groups.append(group)
        for r in group.references:
            self.by_reference[r] = group.gid
        for p in group.predictions:
            self.by_prediction[p] = group.gid

    def link(self, reference: str, prediction: str) -> None:
        self.reference_partners.setdefault(reference, set()).add(prediction)
        self.prediction_partners.setdefault(prediction, set()).add(reference)

    def get(self, gid: str) -> Group:
        return next(g for g in self.groups if g.gid == gid)

    def to_json(self) -> Json:
        return [
            {
                "group": g.gid,
                "shape": g.shape,
                "references": list(g.references),
                "predictions": list(g.predictions),
            }
            for g in self.groups
        ]


def join_links(
    gid_prefix: str,
    links: Iterable[tuple[str, str]],
    order: dict[str, float],
) -> Grouping:
    """Join pairwise links into groups (connected components). Groups are
    numbered by their earliest record (``order`` maps an id to its start)."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for r, p in links:
        parent[find(f"R|{r}")] = find(f"P|{p}")
    members: dict[str, list[str]] = {}
    for node in list(parent):
        members.setdefault(find(node), []).append(node)
    found: list[tuple[list[str], list[str]]] = []
    for nodes in members.values():
        refs = sorted(n[2:] for n in nodes if n.startswith("R|"))
        preds = sorted(n[2:] for n in nodes if n.startswith("P|"))
        if refs and preds:
            found.append((refs, preds))
    found.sort(key=lambda g: (min(order.get(x, 0.0) for x in g[0] + g[1]), g[0][0]))
    grouping = Grouping()
    for index, (refs, preds) in enumerate(found, 1):
        grouping.add(Group(f"{gid_prefix}{index}", tuple(refs), tuple(preds)))
    for r, p in links:
        grouping.link(r, p)
    return grouping


@dataclass
class EntityPair:
    reference: str
    prediction: str
    matching_pass: int
    verdict: str
    deciding_clue: str
    reason: str


@dataclass
class Clip:
    clip_id: str
    span: Span
    reference: m.Annotation
    prediction: m.Annotation
    judge: Judge
    # Reference entity id -> its pair (one to one).
    entities: dict[str, EntityPair] = field(default_factory=dict[str, EntityPair])
    actions: Grouping = field(default_factory=Grouping)
    task_nodes: Grouping = field(default_factory=Grouping)
    # Task-node group -> paired criteria, as (node id, criterion key) on each side.
    criteria: dict[str, list[tuple[tuple[str, str], tuple[str, str]]]] = field(
        default_factory=dict[str, list[tuple[tuple[str, str], tuple[str, str]]]]
    )
    # Matching diagnostics for the clip report.
    notes: dict[str, Json] = field(default_factory=dict[str, Json])

    @property
    def entity_map(self) -> dict[str, str]:
        return {r: p.prediction for r, p in self.entities.items()}

    @property
    def entity_inverse(self) -> dict[str, str]:
        return {p.prediction: r for r, p in self.entities.items()}

    def mapped(self, prediction_entity: str) -> str:
        """A predicted entity in reference ids; an unmatched one gets a token
        no reference id equals."""
        return self.entity_inverse.get(
            prediction_entity, f"unmatched:{prediction_entity}"
        )
