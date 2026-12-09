"""How often two judge caches give the same answer to the same judgment.

The judge samples (``judge.GeminiJudge``), so a fresh judge can answer a
judgment differently. Scoring one run twice, the second time with an empty
``--judge-cache``, asks every judgment again under the same cache keys; this
compares the two caches key by key. Reasons are ignored: two answers agree when
everything but their reasons is equal.
"""

from collections import Counter
from collections.abc import Mapping

from egoreality.evaluator.stats import Json


def without_reasons(value: Json) -> Json:
    """``value`` with every ``reason`` and ``*_reason`` key removed, at any depth."""
    if isinstance(value, dict):
        return {
            k: without_reasons(v)
            for k, v in value.items()
            if k != "reason" and not k.endswith("_reason")
        }
    if isinstance(value, list):
        return [without_reasons(v) for v in value]
    return value


def _answered(entry: Json) -> tuple[str, Json] | None:
    if isinstance(entry, dict) and entry.get("status") == "ok":
        return str(entry.get("task") or ""), entry.get("output")
    return None


def compare_caches(
    first: Mapping[str, Json], second: Mapping[str, Json]
) -> dict[str, Json]:
    """Per task: judgments both caches answered, how many agree and the rate,
    plus judgments only one cache answered."""
    both, agree, only_first, only_second = (
        Counter[str](),
        Counter[str](),
        Counter[str](),
        Counter[str](),
    )
    for key, entry in first.items():
        mine = _answered(entry)
        if mine is None:
            continue
        theirs = _answered(second.get(key))
        if theirs is None:
            only_first[mine[0]] += 1
            continue
        both[mine[0]] += 1
        if without_reasons(mine[1]) == without_reasons(theirs[1]):
            agree[mine[0]] += 1
    for key, entry in second.items():
        theirs = _answered(entry)
        if theirs is not None and _answered(first.get(key)) is None:
            only_second[theirs[0]] += 1
    tasks = sorted(set(both) | set(only_first) | set(only_second))
    by_task: dict[str, Json] = {
        task: {
            "compared": both[task],
            "agree": agree[task],
            "agreement": agree[task] / both[task] if both[task] else None,
            "only_first": only_first[task],
            "only_second": only_second[task],
        }
        for task in tasks
    }
    total = sum(both.values())
    return {
        "compared": total,
        "agree": sum(agree.values()),
        "agreement": sum(agree.values()) / total if total else None,
        "by_task": by_task,
    }
