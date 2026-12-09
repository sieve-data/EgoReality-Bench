"""Run direct generation for configurations over a reference pipeline run's clips.

Each configuration is its own experiment, laid out like a pipeline experiment:

    experiments/<experiment_id>/config.json
    experiments/<experiment_id>/manifest.json
    experiments/<experiment_id>/runs/<run_id>/clips/<asset_id>:<start>:<end>/result.json
    experiments/<experiment_id>/runs/<run_id>/clips/<...>/calls/<session>-<NNN>.json
    experiments/<experiment_id>/runs/<run_id>/summary.json
    evidence/<preparation id>/manifest.json, frames/<NNNN>.jpg

Trials of a configuration are runs of the same experiment. Writes are
create-only; a clip that already has a ``result.json`` is skipped, so a stopped
run resumes where it left off.
"""

import asyncio
import json
import traceback
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

import structlog
from egoreality.taxonomy.results import ClipResult

from egoreality.generation.clients import (
    Credentials,
    load_credentials,
    GenerationTap,
    make_client,
)
from egoreality.generation.config import (
    GENERATOR_VERSION,
    DirectConfig,
)
from egoreality.generation.evidence import (
    Evidence,
    ReferenceClip,
    ReferenceRun,
    clip_evidence,
    load_cohort,
    load_reference_run,
)
from egoreality.generation.generate import (
    Attempt,
    DirectGenerator,
)
from egoreality.generation.oracle import (
    Reference,
    given_records,
    load_references,
    result_note,
)
from egoreality.generation.prompting import (
    oracle_text_digest,
    prompt_text_digest,
)
from egoreality.generation.results import (
    FRESH_START_NOTE,
    build_result,
    run_summary,
)
from egoreality.generation.storage import ObjectConflict, Store

logger = structlog.get_logger(__name__)

EVIDENCE_CONCURRENCY = 4


@dataclass(frozen=True)
class RunPlan:
    configs: tuple[DirectConfig, ...]
    reference_run: str
    destination: str
    experiment_suffix: str
    # Trials, run back to back for each clip, so a later trial reads the
    # frames the earlier one left in the provider's cache.
    run_ids: tuple[str, ...]
    clips: tuple[str, ...] = ()
    concurrency: int = 10
    # A ground-truth set's manifest naming the clips (any the reference run
    # lacks are prepared with its settings); None uses the reference run's clips.
    cohort_manifest: str | None = None
    # Reviewed annotation files (one clip each, stating its asset and clip)
    # for configurations with an oracle condition; every selected clip needs one.
    oracle_references: tuple[str, ...] = ()


async def write_experiment_config(
    store: Store, path: str, document: dict[str, object]
) -> None:
    """Write an experiment's config.json once. An existing one with the same
    ``config_hash`` is the same experiment: settings added later at their
    defaults, or server addresses, change the file's text but not what can
    change an answer. A different hash is a different experiment."""
    existing = await store.read_json(path)
    if existing is None:
        await store.write_json(path, document)
        return
    if (
        not isinstance(existing, dict)
        or existing.get("config_hash") != document["config_hash"]
    ):  # pyright: ignore[reportUnknownMemberType]
        raise ObjectConflict(path)


def experiment_id(config: DirectConfig, suffix: str) -> str:
    return f"ego-taxonomy-direct-{config.name}-{suffix}"


def _selected(run: ReferenceRun, wanted: Sequence[str]) -> list[ReferenceClip]:
    if not wanted:
        return list(run.clips)
    chosen = [
        c
        for c in run.clips
        if any(c.key == w or c.key.startswith(f"{w}:") for w in wanted)
    ]
    if len(chosen) != len(wanted):
        raise ValueError("some requested clips are not in the reference run")
    return chosen


async def _clip(
    config: DirectConfig,
    credentials: Credentials,
    evidence: Evidence,
    clip: ReferenceClip,
    store: Store,
    *,
    experiment: str,
    run_id: str,
    reference: Reference | None = None,
) -> ClipResult:
    """One clip of one run: generated, and generated again from scratch (up to
    ``config.fresh_starts`` times) while it ends partial. A discarded attempt
    keeps its calls and result under ``discarded/<run>/clips/<clip>/attempt-<n>/``;
    the last attempt is the clip's result, whatever its status."""
    prefix = f"experiments/{experiment}/runs/{run_id}/clips/{clip.key}"
    existing = await store.read_json(f"{prefix}/result.json")
    if existing is not None:
        return ClipResult.model_validate(existing)
    discarded = f"experiments/{experiment}/discarded/{run_id}/clips/{clip.key}"
    # Attempts an interrupted session already discarded count toward the limit.
    earlier = 0
    while await store.read(f"{discarded}/attempt-{earlier + 1}/result.json"):
        earlier += 1
    allowed = 1 + config.fresh_starts
    while True:
        number = earlier + 1
        result, calls = await _attempt(
            config,
            credentials,
            evidence,
            store,
            prefix,
            experiment,
            run_id,
            reference=reference,
        )
        if result.status == "complete" or number >= allowed:
            break
        await _discard(store, calls, result, f"{discarded}/attempt-{number}")
        logger.info(
            "ego_direct_fresh_start",
            config=config.name,
            clip=clip.key,
            discarded_attempt=number,
            cost_usd=result.usage.cost_usd,
        )
        earlier = number
    if earlier:
        result = result.model_copy(
            update={
                "notes": [
                    *result.notes,
                    f"{FRESH_START_NOTE} this is attempt {number} of {allowed};"
                    f" {earlier} partial attempt(s) are under discarded/{run_id}/",
                ]
            }
        )
    # result.json last: its presence means the clip is finished.
    await store.write_json(f"{prefix}/result.json", result.model_dump(mode="json"))
    logger.info(
        "ego_direct_clip_done",
        config=config.name,
        clip=clip.key,
        status=result.status,
        attempt=number,
        calls=result.usage.calls,
        cost_usd=result.usage.cost_usd,
    )
    return result


async def _attempt(
    config: DirectConfig,
    credentials: Credentials,
    evidence: Evidence,
    store: Store,
    prefix: str,
    experiment: str,
    run_id: str,
    *,
    reference: Reference | None = None,
) -> tuple[ClipResult, list[str]]:
    """One generation of a clip from scratch: its result (not yet written) and
    the paths of the call records it saved. An oracle configuration gives the
    reference's records for its condition's fields."""
    oracle = config.oracle
    if (oracle is None) != (reference is None):
        raise ValueError("an oracle configuration needs a reference, and only it")
    given = (
        given_records(reference.annotation, oracle.fields)
        if oracle is not None and reference is not None
        else None
    )
    # OpenRouter keeps a record of every generation, so a request the generator
    # stops can be priced from it; other routes fall back to an estimate.
    tap = (
        GenerationTap(credentials.keys["openrouter"])
        if config.route == "openrouter"
        else None
    )
    client = make_client(config, credentials, tap=tap)
    # Call records are named by this attempt's start, so a resumed clip or a
    # fresh start writes beside earlier records instead of over them.
    session = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    calls: list[str] = []

    async def save(attempts: Sequence[Attempt]) -> None:
        for attempt in attempts:
            path = f"{prefix}/calls/{session}-{attempt.index:03d}.json"
            await store.write_json(path, attempt.as_json())
            calls.append(path)

    try:
        generation = await DirectGenerator(
            config,
            client,
            evidence.frames,
            evidence.interval,
            on_attempts=save,
            stopped_usage=tap.stopped_usage if tap is not None else None,
            given=given,
        ).run()
    finally:
        await client.close()
    if not any(a.raw_text for a in generation.attempts):
        # No request was ever answered (for example, every one was refused).
        # Writing a failed result would stop a rerun from trying again.
        raise RuntimeError("no request for this clip was answered")
    result = build_result(
        experiment_id=experiment,
        run_id=run_id,
        config=config,
        source=evidence.source,
        duration_s=evidence.duration_s,
        evidence_id=evidence.frame_set_sha256,
        generation=generation,
    )
    if oracle is not None and reference is not None:
        note = result_note(oracle.condition, oracle.fields, reference.source)
        result = result.model_copy(update={"notes": [*result.notes, note]})
    return result, calls


async def _discard(
    store: Store, calls: Sequence[str], result: ClipResult, target: str
) -> None:
    """Move an attempt's call records under ``target`` and keep its result there;
    the result goes last, so its presence means the attempt was discarded."""
    for path in calls:
        data = await store.read(path)
        if data is not None:
            name = path.rsplit("/", 1)[1]
            await store.write(f"{target}/calls/{name}", data, "application/json")
        await store.delete(path)
    await store.write_json(f"{target}/result.json", result.model_dump(mode="json"))


async def discarded_attempts(
    store: Store, experiment: str, run_id: str, clip_key: str
) -> list[ClipResult]:
    """A clip's discarded attempts in this run, oldest first."""
    root = f"experiments/{experiment}/discarded/{run_id}/clips/{clip_key}"
    out: list[ClipResult] = []
    while (
        found := await store.read_json(f"{root}/attempt-{len(out) + 1}/result.json")
    ) is not None:
        out.append(ClipResult.model_validate(found))
    return out


async def _config(
    config: DirectConfig,
    reference: ReferenceRun,
    clips: list[ReferenceClip],
    evidence: dict[str, Evidence],
    credentials: Credentials,
    store: Store,
    plan: RunPlan,
    oracle_references: dict[str, Reference],
) -> list[dict[str, object]]:
    experiment = experiment_id(config, plan.experiment_suffix)
    base = f"experiments/{experiment}"
    await write_experiment_config(
        store,
        f"{base}/config.json",
        {
            "experiment_id": experiment,
            "config_hash": config.config_hash(),
            "config": json.loads(config.model_dump_json()),
            "direct_prompt": prompt_text_digest(),
            "generator": GENERATOR_VERSION,
            "reference_run": reference.uri,
            "reference_config_hash": reference.config_hash,
            **(
                {"cohort_manifest": plan.cohort_manifest}
                if plan.cohort_manifest
                else {}
            ),
            **(
                {
                    "oracle_prompt": oracle_text_digest(),
                    "oracle_references": sorted(
                        {oracle_references[c.key].source for c in clips}
                    ),
                }
                if config.oracle is not None
                else {}
            ),
        },
    )
    await store.write_json(
        f"{base}/manifest.json",
        {
            "clips": [c.source.model_dump(mode="json") for c in reference.clips],
            "expected_count": len(reference.clips),
        },
    )
    gate = asyncio.Semaphore(plan.concurrency)

    errors: dict[str, list[str]] = {run_id: [] for run_id in plan.run_ids}

    async def one(clip: ReferenceClip) -> list[tuple[str, str, ClipResult]]:
        async with gate:
            done: list[tuple[str, str, ClipResult]] = []
            for run_id in plan.run_ids:
                try:
                    result = await _clip(
                        config,
                        credentials,
                        evidence[clip.key],
                        clip,
                        store,
                        experiment=experiment,
                        run_id=run_id,
                        reference=(
                            oracle_references[clip.key]
                            if config.oracle is not None
                            else None
                        ),
                    )
                except Exception:
                    # One clip's failure must not stop the others. It has no
                    # result.json, so running the command again retries it.
                    logger.error(
                        "ego_direct_clip_failed",
                        config=config.name,
                        clip=clip.key,
                        run_id=run_id,
                        error=traceback.format_exc(),
                    )
                    errors[run_id].append(clip.key)
                    continue
                done.append((run_id, clip.key, result))
            return done

    finished = [r for rs in await asyncio.gather(*(one(c) for c in clips)) for r in rs]
    summaries: list[dict[str, object]] = []
    for run_id in plan.run_ids:
        results = {key: result for rid, key, result in finished if rid == run_id}
        discards = {
            key: await discarded_attempts(store, experiment, run_id, key)
            for key in results
        }
        summary = {"run_id": run_id, **run_summary(results, config, discards)}
        if len(results) == len(reference.clips):
            await store.write_json(f"{base}/runs/{run_id}/summary.json", summary)
        else:
            summary["errored_clips"] = sorted(errors[run_id])
        summaries.append({"experiment_id": experiment, **summary})
    return summaries


async def run(plan: RunPlan, credentials: Credentials) -> list[dict[str, object]]:
    store = Store(plan.destination)
    reference = (
        await load_cohort(plan.reference_run, plan.cohort_manifest)
        if plan.cohort_manifest
        else await load_reference_run(plan.reference_run)
    )
    clips = _selected(reference, plan.clips)
    gate = asyncio.Semaphore(EVIDENCE_CONCURRENCY)

    async def frames(clip: ReferenceClip) -> tuple[str, Evidence]:
        async with gate:
            return clip.key, await clip_evidence(reference, clip, store)

    evidence = dict(await asyncio.gather(*(frames(c) for c in clips)))
    oracle_references: dict[str, Reference] = {}
    if any(c.oracle is not None for c in plan.configs):
        # Checked before any request, so a missing or invalid reference costs
        # nothing.
        unnamed = [k for k, e in evidence.items() if e.source.asset_id is None]
        if unnamed:
            raise ValueError(f"clips without an asset id cannot be matched: {unnamed}")
        oracle_references = await load_references(
            plan.oracle_references,
            {key: (str(e.source.asset_id), e.interval) for key, e in evidence.items()},
        )
    elif plan.oracle_references:
        raise ValueError("oracle references given, but no configuration uses them")
    outcomes = await asyncio.gather(
        *(
            _config(
                config,
                reference,
                clips,
                evidence,
                credentials,
                store,
                plan,
                oracle_references,
            )
            for config in plan.configs
        ),
        return_exceptions=True,
    )
    summaries: list[dict[str, object]] = []
    for config, outcome in zip(plan.configs, outcomes, strict=True):
        if isinstance(outcome, BaseException):
            # One configuration's failure must not stop the others.
            logger.error(
                "ego_direct_config_failed",
                config=config.name,
                error="".join(traceback.format_exception(outcome)),
            )
            summaries.append({"config": config.name, "error": repr(outcome)})
        else:
            summaries.extend(outcome)
    return summaries


async def run_cli(plan: RunPlan, *, vertex_project: str | None = None) -> int:
    credentials = await load_credentials(
        {c.route for c in plan.configs},
        vertex_project=vertex_project,
    )
    summaries = await run(plan, credentials)
    print(json.dumps(summaries, indent=2))  # noqa: T201 - the CLI's report
    return 0
