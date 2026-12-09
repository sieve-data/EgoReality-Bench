"""Dependency order for assembling coherent schema-test fixtures."""

from egoreality.taxonomy.fields import Layout, calls, call_inputs


def call_layers(layout: Layout = "grouped") -> list[tuple[str, ...]]:
    """Calls grouped into layers whose inputs are complete before they run."""
    by_name = {call.name: call for call in calls(layout)}
    pending = dict(by_name)
    produced: set[str] = set()
    result: list[tuple[str, ...]] = []
    while pending:
        ready = tuple(
            name for name, call in pending.items() if set(call_inputs(call)) <= produced
        )
        if not ready:
            raise ValueError("call inputs form a cycle")
        result.append(ready)
        for name in ready:
            produced.update(pending.pop(name).outputs)
    return result
