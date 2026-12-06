"""The ``core.connector-run`` job: one connector run from fetch to the final status.

Phase A (objects): fetch in batches of 200; each batch is one write transaction; objects are planned and
applied one by one (savepoint per object, one re-plan on a version or unique conflict), so later objects see
earlier results. Phase B (relations) resolves the reported relations after the last batch. Phase C (stale)
runs for complete, successful runs only. A dry run plans the same way against an in-memory overlay and writes
nothing but the run, its items and its log.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import clock, crypto, events, history
from assetra.core.assets import relations as relation_service
from assetra.core.assets import service as asset_service
from assetra.core.connectors import instances, kinds
from assetra.core.connectors.context import RunContext, RunLog
from assetra.core.connectors.engine.planner import LinkInfo, Normalised, Plan, Planner, Snap
from assetra.core.connectors.runs import ACTIVE, zero_counts
from assetra.core.connectors.sdk import (
    AssetRef,
    ConnectorKind,
    ExternalObject,
    ExternalRelation,
    MatchRef,
    ObjectRef,
    RunScope,
    ScopeFailed,
)
from assetra.core.errors import AssetraError, Conflict
from assetra.core.jobs.errors import JobError
from assetra.core.jobs.spec import JobRunInfo
from assetra.core.models import (
    Asset,
    ConnectorInstance,
    ConnectorLink,
    ConnectorProposal,
    ConnectorRun,
    ConnectorRunItem,
    ConnectorRunLog,
    Relation,
    RelationSource,
)
from assetra.core.rbac import AuthContext
from assetra.core.types.registry import get_registry

if TYPE_CHECKING:
    from assetra.core.jobs.context import JobContext
    from assetra.core.runtime import Runtime

log = logging.getLogger("assetra.connectors")

BATCH = 200
ITEMS_MAX = 2000
SCOPES_MAX = 200
CONTEXT_MAX = 4096
ERROR_MAX = 4000


class FetchFailed(Exception):
    pass


def trim_context(value: Mapping[str, Any]) -> dict[str, Any]:
    data = json.loads(json.dumps(dict(value or {}), default=str))
    if len(json.dumps(data)) > CONTEXT_MAX:
        return {"truncated": True}
    return data


def _errors_text(exc: AssetraError) -> str:
    parts = [f"{e.get('field')}: {e.get('message')}" for e in (exc.errors or []) if isinstance(e, dict)]
    return "; ".join(parts) if parts else str(exc)


def relation_json(rel: ExternalRelation) -> dict[str, Any]:
    t = rel.target
    if isinstance(t, ObjectRef):
        target: dict[str, Any] = {"ref": "object", "type_key": t.type_key, "external_id": t.external_id}
    elif isinstance(t, AssetRef):
        target = {"ref": "asset", "asset_id": t.asset_id}
    else:
        target = {"ref": "match", "type_key": t.type_key, "field": t.field, "value": t.value}
    return {"type_key": rel.type_key, "direction": rel.direction, "target": target}


def relation_from_json(data: Mapping[str, Any]) -> ExternalRelation:
    t = data.get("target") or {}
    ref = t.get("ref")
    target: ObjectRef | AssetRef | MatchRef
    if ref == "object":
        target = ObjectRef(str(t.get("type_key")), str(t.get("external_id")))
    elif ref == "asset":
        target = AssetRef(str(t.get("asset_id")))
    else:
        target = MatchRef(str(t.get("type_key")), str(t.get("field")), t.get("value"))
    return ExternalRelation(
        str(data.get("type_key")), target, "in" if data.get("direction") == "in" else "out"
    )


@dataclass
class Seen:
    type_key: str
    external_id: str
    scopes: set[str] = field(default_factory=set)
    relations: list[ExternalRelation] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)
    asset_id: str | None = None  # linked asset after phase A (None: failed, skipped or proposed)


class Recorder:
    """Run items, counts and log lines, flushed to the run after every batch."""

    def __init__(self, run_id: str, log_: RunLog) -> None:
        self.run_id = run_id
        self.log = log_
        self.counts = zero_counts()
        self.pending: list[dict[str, Any]] = []
        self.items_total = 0
        self.failed_scopes: list[dict[str, str]] = []

    def item(
        self,
        action: str,
        type_key: str,
        *,
        external_id: str | None = None,
        asset_id: str | None = None,
        name: str = "",
        changes: Mapping[str, Any] | None = None,
        relation: Mapping[str, Any] | None = None,
        message: str | None = None,
    ) -> None:
        self.items_total += 1
        if self.items_total > ITEMS_MAX:
            return
        self.pending.append(
            {
                "run_id": self.run_id,
                "seq": self.items_total,
                "action": action,
                "type_key": type_key,
                "external_id": external_id,
                "asset_id": asset_id if asset_id and not asset_id.startswith("dry:") else None,
                "name": (name or "")[:300],
                "changes": json.loads(json.dumps(dict(changes or {}), default=str)),
                "relation": json.loads(json.dumps(dict(relation), default=str)) if relation else None,
                "message": message[:4000] if message else None,
            }
        )

    def run_values(self) -> dict[str, Any]:
        counts = dict(self.counts)
        counts["warnings"] = self.log.warnings
        return {
            "counts": counts,
            "items_total": self.items_total,
            "items_truncated": self.items_total > ITEMS_MAX,
            "log_total": self.log.total,
            "log_truncated": self.log.truncated,
            "failed_scopes": list(self.failed_scopes),
        }

    async def flush(self, session: AsyncSession) -> None:
        if self.pending:
            await session.execute(insert(ConnectorRunItem), self.pending)
            self.pending = []
        lines = self.log.lines[self.log.flushed :]
        if lines:
            await session.execute(
                insert(ConnectorRunLog),
                [
                    {
                        "run_id": self.run_id,
                        "seq": ln.seq,
                        "at": ln.at,
                        "level": ln.level,
                        "message": ln.message,
                        "external_id": ln.external_id,
                    }
                    for ln in lines
                ],
            )
            self.log.flushed = len(self.log.lines)
        await session.execute(
            update(ConnectorRun)
            .where(ConnectorRun.id == self.run_id)
            .values(**self.run_values())
            .execution_options(synchronize_session=False)
        )


class Engine:
    def __init__(self, rt: Runtime, run_id: str, jctx: JobContext | None = None) -> None:
        self.rt = rt
        self.run_id = run_id
        self.jctx = jctx
        self.log = RunLog(now=clock.now)
        self.rec = Recorder(run_id, self.log)
        self.seen: dict[tuple[str, str], Seen] = {}
        self.touched: set[tuple[str, str]] = set()  # links seen in this run
        self.proposed: set[tuple[str, str]] = set()
        self.relation_seen: set[str] = set()
        self.bookkeeping: dict[str, dict[str, Any]] = {}
        self.limit_hit = False
        self._names: dict[str, str] = {}
        self._unstale: list[LinkInfo] = []

    # -- set-up ---------------------------------------------------------------------------

    def cancelled(self) -> bool:
        return self.jctx.cancelled() if self.jctx is not None else False

    async def _fail_early(self, s: AsyncSession, run: ConnectorRun, message: str) -> None:
        run.status = "failed"
        run.error = message[:ERROR_MAX]
        run.finished_at = clock.now()
        run.started_at = run.started_at or run.finished_at
        run.stale_phase = "skipped_failed"
        inst = await s.get(ConnectorInstance, run.instance_id)
        await self._history_finished(s, run, inst)
        await events.commit(s)

    async def execute(self) -> dict[str, Any]:
        rt = self.rt
        async with rt.db.writing() as s:
            run = await s.get(ConnectorRun, self.run_id)
            if run is None:
                return {"skipped": "connector run not found"}
            if run.status != "queued":
                return {"skipped": f"connector run is {run.status}"}
            inst = await s.get(ConnectorInstance, run.instance_id)
            if inst is None:
                await self._fail_early(s, run, "the connector instance no longer exists")
                raise JobError("the connector instance no longer exists", retry=False)
            kind = kinds.get_kind(rt.modules, inst.kind)
            problem: str | None = None
            config: BaseModel | None = None
            secrets: BaseModel | None = None
            if kind is None or not kinds.available(rt.modules, inst.kind):
                problem = f"connector kind {inst.kind!r} is not available"
            elif not inst.enabled and not run.dry_run:
                problem = "the connector is disabled"
            else:
                config, errors = instances.validate_config(kind, inst.config or {})
                if errors:
                    detail = "; ".join(f"{e['field']}: {e['message']}" for e in errors[:5])
                    problem = f"the stored configuration is invalid for kind version {kind.version}: {detail}"
                else:
                    try:
                        secrets = instances.secrets_model(kind, instances.load_secrets(rt, inst))
                    except crypto.DecryptionError:
                        problem = "stored secrets cannot be decrypted (key changed?)"
                    except ValidationError as exc:
                        problem = f"stored secrets are invalid: {exc.error_count()} error(s)"
            if problem is not None:
                await self._fail_early(s, run, problem)
                raise JobError(problem, retry=False)
            if not (kind is not None and config is not None):
                raise RuntimeError("internal invariant violated")
            await s.execute(delete(ConnectorRunItem).where(ConnectorRunItem.run_id == run.id))
            await s.execute(delete(ConnectorRunLog).where(ConnectorRunLog.run_id == run.id))
            run.status = "running"
            run.started_at = clock.now()
            run.finished_at = None
            run.error = None
            run.stale_phase = None
            run.counts = zero_counts()
            run.failed_scopes = []
            run.items_total = run.log_total = 0
            run.items_truncated = run.log_truncated = False
            run.kind_version = kind.version[:20]
            if self.jctx is not None:
                run.job_run_id = self.jctx.run_id
            self.inst = inst
            self.kind: ConnectorKind = kind
            self.dry_run = run.dry_run
            self.partial = run.partial
            self.scope = RunScope(
                asset_ids=list((run.scope or {}).get("asset_ids") or []) if run.partial else None
            )
            self.trigger = run.trigger
            await events.commit(s)
        self.actor = instances.system_actor(inst)
        self.source = f"connector:{inst.id}"
        self.context = {
            "connector_id": inst.id,
            "connector_name": inst.name,
            "connector_kind": inst.kind,
            "run_id": self.run_id,
        }
        if self.jctx is not None:
            self.context["job_run_id"] = self.jctx.run_id
        self.rctx = RunContext(
            rt=rt,
            instance_id=inst.id,
            instance_name=inst.name,
            run_id=self.run_id,
            dry_run=self.dry_run,
            now=clock.now(),
            policy=instances.policy_of(kind, config),
            log=self.log,
            cancelled=self.cancelled,
        )
        status = "succeeded"
        error: str | None = None
        stale_phase: str | None = None
        try:
            async with asyncio.timeout(inst.timeout_seconds):
                await self._load()
                await self.phase_objects(config, secrets)
                await self.phase_relations()
                stale_phase = await self.phase_stale()
        except TimeoutError:
            status, error = "failed", f"timed out after {inst.timeout_seconds}s"
        except FetchFailed as exc:
            status, error = "failed", str(exc)
        except asyncio.CancelledError:
            await self._interrupted()
            raise
        except Exception as exc:
            log.exception("connector run %s failed", self.run_id)
            status, error = "failed", f"{type(exc).__name__}: {exc}"
        finally:
            await self.rctx.aclose()
        if status == "failed":
            self.log.error(error or "failed")
            stale_phase = "skipped_failed"
        elif self.rec.counts["errors"] > 0:
            status = "completed_with_errors"
        await self._finalise(status, error, stale_phase)
        if status == "failed":
            raise JobError(error or "connector run failed", retry=False)
        return {"connector_run_id": self.run_id, "status": status, "counts": self.rec.run_values()["counts"]}

    async def _load(self) -> None:
        async with self.rt.db.sessionmaker() as s:
            reg = await get_registry(s)
            all_instances = {
                i: (bool(e), k)
                for i, e, k in (
                    await s.execute(
                        select(ConnectorInstance.id, ConnectorInstance.enabled, ConnectorInstance.kind)
                    )
                ).all()
            }
            self.planner = Planner(reg=reg, kind=self.kind, inst=self.inst, instances=all_instances)
            await self.planner.load_links(s)
            rejected = (
                await s.execute(
                    select(
                        ConnectorProposal.type_key,
                        ConnectorProposal.external_id,
                        ConnectorProposal.payload_hash,
                    ).where(
                        ConnectorProposal.instance_id == self.inst.id, ConnectorProposal.status == "rejected"
                    )
                )
            ).all()
            self.planner.rejected = {(t, e, h) for t, e, h in rejected}
        self.reg = reg

    # -- end of run -----------------------------------------------------------------------

    async def _history_finished(
        self, s: AsyncSession, run: ConnectorRun, inst: ConnectorInstance | None
    ) -> None:
        actor = instances.system_actor(inst) if inst is not None else AuthContext.system(source="connector")
        payload = {
            "connector_id": run.instance_id,
            "run_id": run.id,
            "status": run.status,
            "dry_run": run.dry_run,
            "partial": run.partial,
            "counts": dict(run.counts or {}),
        }
        await history.record(
            s,
            actor,
            entity_type="connector_run",
            entity_id=run.id,
            action="finished",
            diff={k: v for k, v in payload.items() if k != "run_id"},
            reason=run.error,
            context={
                "connector_id": run.instance_id,
                "connector_name": inst.name if inst is not None else None,
                "connector_kind": inst.kind if inst is not None else None,
                "run_id": run.id,
                "job_run_id": run.job_run_id,
            },
        )
        events.stage(
            s,
            events.DomainEvent(
                name="connector.run.finished", payload=payload, actor_id=None, source=actor.source
            ),
        )

    async def _finalise(self, status: str, error: str | None, stale_phase: str | None) -> None:
        async with self.rt.db.writing() as s:
            await self.rec.flush(s)
            run = await s.get(ConnectorRun, self.run_id)
            if not (run is not None):
                raise RuntimeError("internal invariant violated")
            await s.refresh(run)
            run.status = status
            run.error = error[:ERROR_MAX] if error else None
            run.finished_at = clock.now()
            run.stale_phase = stale_phase
            await self._history_finished(s, run, self.inst)
            await events.commit(s)

    async def _interrupted(self) -> None:
        """Cancelled on request: final status ``cancelled``. Shutdown or lost lease: back to ``queued``."""
        try:
            if self.cancelled():
                self.log.warning("cancelled on request")
                await self._finalise("cancelled", "cancelled on request", "skipped_failed")
                return
            async with self.rt.db.writing() as s:
                await s.execute(
                    update(ConnectorRun)
                    .where(ConnectorRun.id == self.run_id, ConnectorRun.status == "running")
                    .values(status="queued", started_at=None, counts=zero_counts())
                    .execution_options(synchronize_session=False)
                )
                await s.commit()
        except Exception:
            log.exception("connector run %s: could not record the interruption", self.run_id)

    # -- phase A --------------------------------------------------------------------------

    async def phase_objects(self, config: BaseModel, secrets: BaseModel | None) -> None:
        gen = self.kind.fetch(self.rctx, config, secrets, self.scope)
        batch: list[ExternalObject] = []
        distinct: set[tuple[str, str]] = set()
        failure: FetchFailed | None = None
        try:
            while True:
                try:
                    item = await anext(gen)
                except StopAsyncIteration:
                    break
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    # the objects received so far are still applied, then the run fails
                    failure = FetchFailed(f"fetch failed: {type(exc).__name__}: {exc}"[:ERROR_MAX])
                    failure.__cause__ = exc
                    break
                if isinstance(item, ScopeFailed):
                    self._scope_failed(item)
                    continue
                key = (item.type_key, item.external_id)
                if key not in distinct and len(distinct) >= self.kind.max_objects:
                    self.limit_hit = True
                    self.rec.counts["errors"] += 1
                    self.rec.counts["skipped"] += 1
                    self.log.error(
                        f"object limit of {self.kind.max_objects} reached; "
                        "the remaining objects were not processed"
                    )
                    break
                distinct.add(key)
                batch.append(item)
                if len(batch) >= BATCH:
                    await self._batch(batch)
                    batch = []
            if batch:
                await self._batch(batch)
            if failure is not None:
                raise failure
        finally:
            aclose = getattr(gen, "aclose", None)
            if aclose is not None:
                await aclose()

    def _scope_failed(self, item: ScopeFailed) -> None:
        self.rec.counts["errors"] += 1
        if len(self.rec.failed_scopes) < SCOPES_MAX:
            self.rec.failed_scopes.append({"key": item.key[:500], "message": item.message[:500]})
        self.log.warning(f"scope {item.key} failed: {item.message}")

    async def _batch(self, batch: Sequence[ExternalObject]) -> None:
        if self.dry_run:
            async with self.rt.db.sessionmaker() as s:
                for obj in batch:
                    await self._object(s, obj)
                    await asyncio.sleep(0)
                await self._flush_bookkeeping(s)
            async with self.rt.db.writing() as s:
                await self.rec.flush(s)
                await s.commit()
            return
        async with self.rt.db.writing() as s:
            for obj in batch:
                await self._object(s, obj)
                await asyncio.sleep(0)
            await self._flush_bookkeeping(s)
            await self.rec.flush(s)
            await events.commit(s)

    async def _object(self, s: AsyncSession, obj: ExternalObject) -> None:
        key = (obj.type_key, obj.external_id)
        norm = self.planner.normalise(obj)
        if isinstance(norm, str):
            self.rec.counts["errors"] += 1
            self.rec.item("error", obj.type_key, external_id=obj.external_id[:500], message=norm)
            self.log.error(norm, obj.external_id)
            return
        for w in norm.warnings:
            self.log.warning(w, obj.external_id)
        seen = self.seen.get(key)
        if seen is None:
            seen = Seen(obj.type_key, obj.external_id)
            self.seen[key] = seen
            self.rec.counts["seen"] += 1
        else:
            self.log.warning(
                "object reported twice; scopes and relations merged, the last values win", obj.external_id
            )
        if obj.scope:
            seen.scopes.add(obj.scope)
        seen.scopes.update(str(k)[:500] for k in obj.scopes if k)
        for rel in obj.relations:
            if rel not in seen.relations:
                seen.relations.append(rel)
        seen.context = trim_context(obj.context)
        plan = await self.planner.plan(s, norm)
        await self._apply(s, plan, seen, retry=not self.dry_run)

    def _count_plan(self, plan: Plan) -> None:
        self.rec.counts["fields_locked"] += plan.locked
        self.rec.counts["fields_conflicting"] += plan.conflicting

    def _error(self, plan: Plan, message: str) -> None:
        obj = plan.norm.obj
        self.rec.counts["errors"] += 1
        self.rec.item(
            "error",
            obj.type_key,
            external_id=obj.external_id,
            asset_id=plan.asset.id if plan.asset else None,
            name=plan.name,
            message=message,
        )
        self.log.error(message, obj.external_id)

    async def _apply(self, s: AsyncSession, plan: Plan, seen: Seen, *, retry: bool) -> None:
        obj = plan.norm.obj
        key = (obj.type_key, obj.external_id)
        if plan.action == "error":
            self._error(plan, plan.message or "error")
            return
        if plan.action == "skip":
            self.rec.counts["skipped"] += 1
            self.rec.item(
                "skip",
                obj.type_key,
                external_id=obj.external_id,
                asset_id=plan.link.asset_id if plan.link else None,
                name=plan.name,
                message=plan.message,
            )
            if plan.link is not None:
                self.touched.add(key)  # a deleted asset is not missing from the source
            return
        if plan.action == "ignored":
            self.log.debug(plan.message or "ignored", obj.external_id)
            return
        if plan.action in ("propose_create", "propose_link"):
            await self._propose(s, plan, seen)
            return
        if plan.action == "unchanged":
            if not (plan.asset is not None and plan.link is not None):
                raise RuntimeError("internal invariant violated")
            self._count_plan(plan)
            self.rec.counts["matched"] += 1
            self.rec.counts["unchanged"] += 1
            seen.asset_id = plan.asset.id
            self.touched.add(key)
            self._mark_seen(
                plan.link, plan.norm, seen, version=plan.asset.version, conflicting=plan.conflicting
            )
            return
        if self.dry_run:
            await self._apply_dry(s, plan, seen)
            return
        try:
            async with events.savepoint(s):
                if plan.action == "create":
                    await self._create(s, plan, seen)
                else:
                    await self._update(s, plan, seen)
        except (Conflict, IntegrityError) as exc:
            if retry:
                await self._refresh(s, plan)
                again = await self.planner.plan(s, plan.norm)
                await self._apply(s, again, seen, retry=False)
                return
            message = (
                _errors_text(exc) if isinstance(exc, AssetraError) else "conflict with a concurrent change"
            )
            self._error(plan, message)
        except AssetraError as exc:
            self._error(plan, _errors_text(exc))

    async def _refresh(self, s: AsyncSession, plan: Plan) -> None:
        if plan.action == "create":
            await self.planner.index(s, plan.norm.target, reload=True)
            await self.planner.load_links(s)
            return
        if plan.asset is not None:
            fresh, deleted = await self.planner.fetch_snap(s, plan.asset.id)
            for idx in self.planner.indexes.values():
                idx.remove(plan.asset.id)
            if fresh is not None and not deleted:
                self.planner.update_snap(fresh)

    def _opts(self) -> asset_service.WriteOptions:
        return asset_service.WriteOptions(source=self.source, run_id=self.run_id, context=dict(self.context))

    def _new_link(self, plan: Plan, seen: Seen, asset_id: str, version: int) -> ConnectorLink:
        now = clock.now()
        obj = plan.norm.obj
        return ConnectorLink(
            instance_id=self.inst.id,
            type_key=obj.type_key,
            external_id=obj.external_id,
            asset_id=asset_id,
            scope_keys=sorted(seen.scopes),
            context=seen.context,
            first_seen_at=now,
            last_seen_at=now,
            last_seen_run_id=self.run_id,
            missed_runs=0,
            stale=False,
            # with conflicting fields the next run must plan again (the incumbent may go away)
            payload_hash=None if plan.conflicting else plan.norm.payload_hash,
            asset_version=version,
        )

    async def _create(self, s: AsyncSession, plan: Plan, seen: Seen) -> None:
        row = await asset_service.create_asset(s, self.actor, plan.data, self._opts())
        link = self._new_link(plan, seen, row.id, row.version)
        s.add(link)
        await s.flush()
        snap = Snap.of(row)
        self.planner.update_snap(snap)
        self.planner.add_link(self._link_info(link))
        seen.asset_id = row.id
        self.touched.add((link.type_key, link.external_id))
        self._count_plan(plan)
        self.rec.counts["created"] += 1
        self.rec.item(
            "create",
            link.type_key,
            external_id=link.external_id,
            asset_id=row.id,
            name=row.name,
            changes=plan.changes,
        )

    async def _update(self, s: AsyncSession, plan: Plan, seen: Seen) -> None:
        if not (plan.asset is not None):
            raise RuntimeError("internal invariant violated")
        obj = plan.norm.obj
        version = plan.asset.version
        name = plan.asset.name
        if plan.data:
            row = await asset_service.patch_asset(
                s, self.actor, plan.asset.id, version, plan.data, self._opts()
            )
            version = row.version
            name = row.name
            self.planner.update_snap(Snap.of(row))
        if plan.action == "link":
            link = self._new_link(plan, seen, plan.asset.id, version)
            s.add(link)
            await s.flush()
            self.planner.add_link(self._link_info(link))
        else:
            if not (plan.link is not None):
                raise RuntimeError("internal invariant violated")
            self._mark_seen(plan.link, plan.norm, seen, version=version, conflicting=plan.conflicting)
        seen.asset_id = plan.asset.id
        self.touched.add((obj.type_key, obj.external_id))
        self._count_plan(plan)
        self.rec.counts["matched"] += 1
        self.rec.counts["updated" if plan.data else "unchanged"] += 1
        if plan.action == "link" or plan.data:
            self.rec.item(
                plan.action,
                obj.type_key,
                external_id=obj.external_id,
                asset_id=plan.asset.id,
                name=name,
                changes=plan.changes,
                message=f"matched on [{', '.join(plan.matched_by)}]" if plan.matched_by else None,
            )

    @staticmethod
    def _link_info(link: ConnectorLink) -> LinkInfo:
        return LinkInfo(
            link.id,
            link.type_key,
            link.external_id,
            link.asset_id,
            link.payload_hash,
            link.asset_version,
            link.stale,
            list(link.scope_keys or []),
            link.missed_runs,
            link.last_seen_run_id,
        )

    def _mark_seen(
        self, link: LinkInfo, norm: Normalised, seen: Seen, *, version: int | None, conflicting: int = 0
    ) -> None:
        """Bookkeeping of an existing link (written with the batch)."""
        if link.id is None:
            return
        values: dict[str, Any] = {
            "id": link.id,
            "last_seen_at": clock.now(),
            "last_seen_run_id": self.run_id,
            "missed_runs": 0,
            "scope_keys": sorted(seen.scopes),
            "context": seen.context,
        }
        if version is not None:
            digest = None if conflicting else norm.payload_hash
            values["payload_hash"] = digest
            values["asset_version"] = version
            link.payload_hash = digest
            link.asset_version = version
        if link.stale:
            values["stale"] = False
            values["stale_since"] = None
            self._unstale.append(link)
        link.last_seen_run_id = self.run_id
        link.missed_runs = 0
        link.scope_keys = sorted(seen.scopes)
        self.bookkeeping[link.id] = values

    async def _flush_bookkeeping(self, s: AsyncSession) -> None:
        if self.bookkeeping and self.dry_run:
            self.bookkeeping = {}
        if self.bookkeeping:
            # executemany needs the same keys in every row of one statement
            groups: dict[frozenset[str], list[dict[str, Any]]] = {}
            for r in self.bookkeeping.values():
                groups.setdefault(frozenset(r), []).append(r)
            for group in groups.values():
                await s.execute(update(ConnectorLink), group)
            self.bookkeeping = {}
        unstale, self._unstale = self._unstale, []
        for link in unstale:
            link.stale = False
            await self._unstale_history(s, link)

    async def _unstale_history(self, s: AsyncSession, link: LinkInfo) -> None:
        self.rec.counts["unstale"] += 1
        name = await self._name(s, link.asset_id)
        self.rec.item(
            "unstale", link.type_key, external_id=link.external_id, asset_id=link.asset_id, name=name
        )
        if self.dry_run:
            return
        await history.record(
            s,
            self.actor,
            entity_type="connector_link",
            entity_id=link.id,
            asset_id=link.asset_id,
            action="stale_cleared",
            diff={"connector_id": self.inst.id, "type_key": link.type_key, "external_id": link.external_id},
            context=dict(self.context),
        )
        others = await s.scalar(
            select(func.count())
            .select_from(ConnectorLink)
            .where(
                ConnectorLink.asset_id == link.asset_id,
                ConnectorLink.id != link.id,
                ConnectorLink.stale.is_(False),
            )
        )
        if not others:
            events.stage(
                s,
                events.DomainEvent(
                    name="asset.stale_changed",
                    payload={"asset_id": link.asset_id, "stale": False},
                    source=self.source,
                ),
            )

    async def _name(self, s: AsyncSession, asset_id: str | None) -> str:
        if not asset_id:
            return ""
        snap = self.planner.snap(asset_id)
        if snap is not None:
            return snap.name
        if asset_id not in self._names:
            self._names[asset_id] = (await s.scalar(select(Asset.name).where(Asset.id == asset_id))) or ""
        return self._names[asset_id]

    # -- dry run --------------------------------------------------------------------------

    async def _apply_dry(self, s: AsyncSession, plan: Plan, seen: Seen) -> None:
        obj = plan.norm.obj
        key = (obj.type_key, obj.external_id)
        try:
            if plan.action == "create":
                state = asset_service.AssetState(
                    name=str(plan.data.get("name") or ""),
                    status=str(plan.data.get("status") or ""),
                    owner_id=plan.data.get("owner_id"),
                    org_unit_id=plan.data.get("org_unit_id"),
                    location_id=plan.data.get("location_id"),
                    criticality=plan.data.get("criticality"),
                    attributes=dict(plan.data.get("attributes") or {}),
                    tags=[],
                )
                state = await asset_service._validate_state(s, self.reg, obj.type_key, state, None)
                await asset_service._check_unique(s, self.reg, obj.type_key, state, None)
                self._check_overlay_unique(obj.type_key, state.attributes, None)
                snap = Snap(
                    self.planner.new_placeholder(),
                    obj.type_key,
                    1,
                    state.name,
                    state.status,
                    state.owner_id,
                    state.org_unit_id,
                    state.location_id,
                    state.criticality,
                    dict(state.attributes),
                    placeholder=True,
                )
                self.planner.update_snap(snap)
                self.planner.add_link(
                    LinkInfo(
                        None, obj.type_key, obj.external_id, snap.id, None, None, False, [], 0, self.run_id
                    )
                )
                seen.asset_id = snap.id
                self._count_plan(plan)
                self.rec.counts["created"] += 1
                self.rec.item(
                    "create", obj.type_key, external_id=obj.external_id, name=snap.name, changes=plan.changes
                )
                return
            if not (plan.asset is not None):
                raise RuntimeError("internal invariant violated")
            snap = dataclasses.replace(plan.asset, attributes=dict(plan.asset.attributes))
            for k, v in plan.data.items():
                if k == "attributes":
                    for ak, av in v.items():
                        snap.set(ak, av)
                else:
                    snap.set(k, v)
            if plan.data and not snap.placeholder:
                state = asset_service.AssetState(
                    snap.name,
                    snap.status,
                    snap.owner_id,
                    snap.org_unit_id,
                    snap.location_id,
                    snap.criticality,
                    dict(snap.attributes),
                    [],
                )
                await asset_service._validate_state(s, self.reg, snap.type_key, state, snap.id)
                changed = [k[len("attributes.") :] for k in plan.changes if k.startswith("attributes.")]
                await asset_service._check_unique(s, self.reg, snap.type_key, state, snap.id, changed)
                self._check_overlay_unique(snap.type_key, snap.attributes, snap.id)
            if plan.data:
                snap.version += 1
                self.planner.update_snap(snap)
            if plan.action == "link":
                self.planner.add_link(
                    LinkInfo(
                        None, obj.type_key, obj.external_id, snap.id, None, None, False, [], 0, self.run_id
                    )
                )
            elif plan.link is not None:
                self._mark_seen(
                    plan.link, plan.norm, seen, version=snap.version, conflicting=plan.conflicting
                )
        except AssetraError as exc:
            self._error(plan, _errors_text(exc))
            return
        seen.asset_id = snap.id
        self.touched.add(key)
        self._count_plan(plan)
        self.rec.counts["matched"] += 1
        self.rec.counts["updated" if plan.data else "unchanged"] += 1
        if plan.action == "link" or plan.data:
            self.rec.item(
                plan.action,
                obj.type_key,
                external_id=obj.external_id,
                asset_id=snap.id,
                name=snap.name,
                changes=plan.changes,
                message=f"matched on [{', '.join(plan.matched_by)}]" if plan.matched_by else None,
            )

    def _check_overlay_unique(
        self, type_key: str, attributes: Mapping[str, Any], self_id: str | None
    ) -> None:
        """Two objects of one dry run claiming the same unique value (placeholders hold planned values)."""
        fields = self.reg.field_map(type_key)
        errors = []
        for name, value in attributes.items():
            f = fields.get(name)
            if f is None or not f.definition.unique or value in (None, ""):
                continue
            scope = self.reg.expand_types([f.inherited_from])
            for idx in self.planner.indexes.values():
                for snap in idx.assets.values():
                    if snap.placeholder and snap.id != self_id and snap.type_key in scope:
                        if snap.attributes.get(name) == value:
                            errors.append(
                                {
                                    "field": f"attributes.{name}",
                                    "message": "value is already used by another object",
                                }
                            )
        if errors:
            raise Conflict("unique field value already in use", errors=errors)

    # -- proposals ------------------------------------------------------------------------

    def proposal_payload(self, plan: Plan, seen: Seen) -> dict[str, Any]:
        norm = plan.norm
        return json.loads(
            json.dumps(
                {
                    "fields": norm.fields,
                    "match": norm.match,
                    "asset_id": norm.obj.asset_id,
                    "relations": [relation_json(r) for r in seen.relations],
                    "scope_keys": sorted(seen.scopes),
                    "context": seen.context,
                },
                default=str,
            )
        )

    async def _propose(self, s: AsyncSession, plan: Plan, seen: Seen) -> None:
        obj = plan.norm.obj
        kind = "create" if plan.action == "propose_create" else "link"
        target_id = plan.asset.id if plan.asset is not None and kind == "link" else None
        self.proposed.add((obj.type_key, obj.external_id))
        self._count_plan(plan)
        self.rec.counts["proposed"] += 1
        if kind == "link":
            self.rec.counts["matched"] += 1
        self.rec.item(
            plan.action,
            obj.type_key,
            external_id=obj.external_id,
            asset_id=target_id,
            name=plan.name,
            changes=plan.changes,
            message=f"matched on [{', '.join(plan.matched_by)}]" if plan.matched_by else None,
        )
        if self.dry_run:
            return
        now = clock.now()
        payload = self.proposal_payload(plan, seen)
        current = (
            await s.scalars(
                select(ConnectorProposal).where(
                    ConnectorProposal.instance_id == self.inst.id,
                    ConnectorProposal.type_key == obj.type_key,
                    ConnectorProposal.external_id == obj.external_id,
                    ConnectorProposal.status == "open",
                )
            )
        ).first()
        if current is not None and current.kind == kind and current.target_asset_id == target_id:
            current.payload = payload
            current.payload_hash = plan.norm.payload_hash
            current.name = plan.name
            current.matched_by = plan.matched_by
            current.last_run_id = self.run_id
            current.updated_at = now
            await s.flush()
            return
        if current is not None:
            current.status = "obsolete"
            current.updated_at = now
            await s.flush()
        s.add(
            ConnectorProposal(
                instance_id=self.inst.id,
                kind=kind,
                status="open",
                type_key=obj.type_key,
                external_id=obj.external_id,
                target_asset_id=target_id,
                name=plan.name,
                payload=payload,
                payload_hash=plan.norm.payload_hash,
                matched_by=plan.matched_by,
                first_run_id=self.run_id,
                last_run_id=self.run_id,
                created_at=now,
                updated_at=now,
            )
        )
        await s.flush()

    # -- phase B --------------------------------------------------------------------------

    async def _resolve_matches(self, s: AsyncSession) -> dict[tuple[str, str, str], str | None]:
        wanted: dict[tuple[str, str], set[str]] = {}
        for seen in self.seen.values():
            for rel in seen.relations:
                if isinstance(rel.target, MatchRef) and rel.target.value not in (None, ""):
                    wanted.setdefault((rel.target.type_key, rel.target.field), set()).add(
                        str(rel.target.value)
                    )
        out: dict[tuple[str, str, str], str | None] = {}
        for (type_key, fname), values in wanted.items():
            if type_key not in self.reg.types:
                continue
            types = self.reg.expand_types([type_key])
            col: Any = Asset.name if fname == "name" else Asset.attributes[fname].as_string()
            found: dict[str, set[str]] = {}
            ordered = sorted(values | {v.lower() for v in values})
            for i in range(0, len(ordered), 500):
                chunk = ordered[i : i + 500]
                for aid, val in (
                    await s.execute(
                        select(Asset.id, col).where(
                            Asset.type_key.in_(types), Asset.deleted_at.is_(None), col.in_(chunk)
                        )
                    )
                ).all():
                    found.setdefault(str(val).lower(), set()).add(aid)
            for idx in self.planner.indexes.values():  # dry-run placeholders
                for snap in idx.assets.values():
                    if snap.placeholder and snap.type_key in types:
                        val = snap.value(fname)
                        if isinstance(val, str) and val.lower() in {v.lower() for v in values}:
                            found.setdefault(val.lower(), set()).add(snap.id)
            for v in values:
                ids = found.get(v.lower(), set())
                out[(type_key, fname, v)] = next(iter(ids)) if len(ids) == 1 else None
                if len(ids) > 1:
                    self.log.debug(f"{fname} = {v} matches {len(ids)} assets of {type_key}; relation skipped")
        return out

    async def _resolve(
        self,
        s: AsyncSession,
        target: ObjectRef | AssetRef | MatchRef,
        matches: Mapping[tuple[str, str, str], str | None],
    ) -> str | None:
        if isinstance(target, ObjectRef):
            link = self.planner.links.get((target.type_key, target.external_id))
            return link.asset_id if link is not None else None
        if isinstance(target, AssetRef):
            if self.planner.snap(target.asset_id) is not None:
                return target.asset_id
            live = await s.scalar(
                select(Asset.id).where(Asset.id == target.asset_id, Asset.deleted_at.is_(None))
            )
            return live
        if target.value in (None, ""):
            return None
        return matches.get((target.type_key, target.field, str(target.value)))

    async def phase_relations(self) -> None:
        desired: dict[tuple[str, str, str], set[str]] = {}
        async with self.rt.db.sessionmaker() as s:
            matches = await self._resolve_matches(s)
            for seen in self.seen.values():
                if not seen.relations:
                    continue
                if seen.asset_id is None:
                    self.log.debug("relations not processed: the object has no asset", seen.external_id)
                    continue
                target = self.kind.target(seen.type_key)
                for rel in seen.relations:
                    if target is None or rel.type_key not in target.relations:
                        self.log.warning(
                            f"relation type {rel.type_key} is not allowed for this connector",
                            seen.external_id,
                        )
                        continue
                    other = await self._resolve(s, rel.target, matches)
                    if other is None:
                        self.log.debug(
                            f"relation {rel.type_key}: the other end was not found", seen.external_id
                        )
                        continue
                    if other == seen.asset_id:
                        continue
                    ends = (seen.asset_id, other) if rel.direction == "out" else (other, seen.asset_id)
                    desired.setdefault((rel.type_key, ends[0], ends[1]), set()).update(seen.scopes)
            existing = await self._existing_relations(s, desired)
            sources = {
                r.relation_id: r
                for r in (
                    await s.scalars(select(RelationSource).where(RelationSource.instance_id == self.inst.id))
                ).all()
            }
            self._relation_sources = {
                rid: (list(r.scope_keys or []), r.missed_runs) for rid, r in sources.items()
            }
        triples = sorted(desired)
        for i in range(0, len(triples), BATCH):
            chunk = triples[i : i + BATCH]
            if self.dry_run:
                async with self.rt.db.sessionmaker() as s:
                    for t in chunk:
                        rid = existing.get(t)
                        if rid is not None:
                            self.relation_seen.add(rid)
                        else:
                            await self._relation_item(s, "relation_create", t)
                            self.rec.counts["relations_created"] += 1
                async with self.rt.db.writing() as s:
                    await self.rec.flush(s)
                    await s.commit()
                continue
            async with self.rt.db.writing() as s:
                now = clock.now()
                updates: list[dict[str, Any]] = []
                for t in chunk:
                    scopes = sorted(desired[t])
                    rid = existing.get(t)
                    if rid is None:
                        rid = await self._create_relation(s, t)
                        if rid is None:
                            continue
                    self.relation_seen.add(rid)
                    if rid in sources:
                        updates.append(
                            {
                                "relation_id": rid,
                                "instance_id": self.inst.id,
                                "scope_keys": scopes,
                                "last_seen_at": now,
                                "last_seen_run_id": self.run_id,
                                "missed_runs": 0,
                            }
                        )
                    else:
                        s.add(
                            RelationSource(
                                relation_id=rid,
                                instance_id=self.inst.id,
                                scope_keys=scopes,
                                first_seen_at=now,
                                last_seen_at=now,
                                last_seen_run_id=self.run_id,
                                missed_runs=0,
                            )
                        )
                if updates:
                    await s.execute(update(RelationSource), updates)
                await s.flush()
                await self.rec.flush(s)
                await events.commit(s)

    async def _existing_relations(
        self, s: AsyncSession, desired: Mapping[tuple[str, str, str], Any]
    ) -> dict[tuple[str, str, str], str]:
        froms = sorted({f for _, f, _ in desired if not f.startswith("dry:")})
        out: dict[tuple[str, str, str], str] = {}
        for i in range(0, len(froms), 500):
            chunk = froms[i : i + 500]
            for rid, t, f, to in (
                await s.execute(
                    select(Relation.id, Relation.type_key, Relation.from_id, Relation.to_id).where(
                        Relation.from_id.in_(chunk)
                    )
                )
            ).all():
                if (t, f, to) in desired:
                    out[(t, f, to)] = rid
        return out

    async def _relation_item(
        self, s: AsyncSession, action: str, t: tuple[str, str, str], message: str | None = None
    ) -> None:
        type_key, from_id, to_id = t
        rel: dict[str, Any] = {
            "type_key": type_key,
            "from": {
                "id": None if from_id.startswith("dry:") else from_id,
                "name": await self._name(s, from_id),
            },
            "to": {"id": None if to_id.startswith("dry:") else to_id, "name": await self._name(s, to_id)},
        }
        self.rec.item(
            action if message is None else "error",
            type_key,
            asset_id=from_id,
            name=rel["from"]["name"],
            relation=rel,
            message=message,
        )

    async def _create_relation(self, s: AsyncSession, t: tuple[str, str, str]) -> str | None:
        type_key, from_id, to_id = t
        try:
            async with events.savepoint(s):
                rel, _ = await relation_service.create_relation(
                    s,
                    self.actor,
                    from_id,
                    {"type_key": type_key, "target_id": to_id, "direction": "out"},
                    origin=self.source,
                    context=dict(self.context),
                )
        except AssetraError as exc:
            self.rec.counts["errors"] += 1
            await self._relation_item(s, "relation_create", t, message=_errors_text(exc))
            self.log.error(f"relation {type_key} {from_id} -> {to_id}: {_errors_text(exc)}")
            return None
        self.rec.counts["relations_created"] += 1
        await self._relation_item(s, "relation_create", t)
        return rel.id

    # -- phase C --------------------------------------------------------------------------

    async def phase_stale(self) -> str:
        if self.partial:
            return "skipped_partial"
        if self.limit_hit:
            return "skipped_failed"
        threshold = self.inst.stale_after_runs
        if threshold is None:
            await self._obsolete_proposals()
            return "disabled"
        failed = {f["key"] for f in self.rec.failed_scopes}
        links = [lk for lk in self.planner.links.values() if lk.id is not None]
        missed = [
            lk
            for lk in links
            if (lk.type_key, lk.external_id) not in self.touched and not (set(lk.scope_keys) & failed)
        ]
        fresh = [lk for lk in links if not lk.stale]
        missed_fresh = [lk for lk in missed if not lk.stale]
        guard = self.inst.stale_guard_percent
        if guard is not None and len(fresh) >= 10 and len(missed_fresh) * 100 > guard * len(fresh):
            self.log.warning(
                f"stale detection skipped: {len(missed_fresh)} of {len(fresh)} links would be missed "
                f"(guard {guard} %)"
            )
            await self._obsolete_proposals()
            async with self.rt.db.writing() as s:
                await self.rec.flush(s)
                await s.commit()
            return "skipped_guard"
        newly = [lk for lk in missed_fresh if lk.missed_runs + 1 >= threshold]
        async with self.rt.db.writing() as s:
            now = clock.now()
            if not self.dry_run:
                ids = [lk.id for lk in missed if lk.id]
                for i in range(0, len(ids), 500):
                    await s.execute(
                        update(ConnectorLink)
                        .where(ConnectorLink.id.in_(ids[i : i + 500]))
                        .values(missed_runs=ConnectorLink.missed_runs + 1)
                        .execution_options(synchronize_session=False)
                    )
                new_ids = [lk.id for lk in newly if lk.id]
                for i in range(0, len(new_ids), 500):
                    await s.execute(
                        update(ConnectorLink)
                        .where(ConnectorLink.id.in_(new_ids[i : i + 500]))
                        .values(stale=True, stale_since=now)
                        .execution_options(synchronize_session=False)
                    )
            for lk in newly:
                self.rec.counts["stale"] += 1
                self.rec.item(
                    "stale",
                    lk.type_key,
                    external_id=lk.external_id,
                    asset_id=lk.asset_id,
                    name=await self._name(s, lk.asset_id),
                    message=f"not reported in {lk.missed_runs + 1} complete runs",
                )
                if self.dry_run:
                    continue
                await history.record(
                    s,
                    self.actor,
                    entity_type="connector_link",
                    entity_id=lk.id,
                    asset_id=lk.asset_id,
                    action="marked_stale",
                    diff={
                        "connector_id": self.inst.id,
                        "type_key": lk.type_key,
                        "external_id": lk.external_id,
                        "missed_runs": lk.missed_runs + 1,
                    },
                    context=dict(self.context),
                )
            if newly and not self.dry_run:
                await s.flush()
                flags = await asset_service.stale_flags(s, sorted({lk.asset_id for lk in newly}))
                for asset_id, stale in sorted(flags.items()):
                    if stale:
                        events.stage(
                            s,
                            events.DomainEvent(
                                name="asset.stale_changed",
                                payload={"asset_id": asset_id, "stale": True},
                                source=self.source,
                            ),
                        )
            await self._stale_relations(s, threshold, failed)
            await self._obsolete_proposals(s)
            await self.rec.flush(s)
            if self.dry_run:
                await s.commit()
            else:
                await events.commit(s)
        return "applied"

    async def _stale_relations(self, s: AsyncSession, threshold: int, failed: set[str]) -> None:
        sources = getattr(self, "_relation_sources", {})
        missed = {
            rid: missed_runs
            for rid, (scopes, missed_runs) in sources.items()
            if rid not in self.relation_seen and not (set(scopes) & failed)
        }
        if not missed:
            return
        expired = sorted(rid for rid, m in missed.items() if m + 1 >= threshold)
        if not self.dry_run:
            ids = sorted(missed)
            for i in range(0, len(ids), 500):
                await s.execute(
                    update(RelationSource)
                    .where(
                        RelationSource.instance_id == self.inst.id,
                        RelationSource.relation_id.in_(ids[i : i + 500]),
                    )
                    .values(missed_runs=RelationSource.missed_runs + 1)
                    .execution_options(synchronize_session=False)
                )
        for rid in expired:
            rel = await s.get(Relation, rid)
            if rel is None:
                continue
            others = await s.scalar(
                select(func.count())
                .select_from(RelationSource)
                .where(RelationSource.relation_id == rid, RelationSource.instance_id != self.inst.id)
            )
            t = (rel.type_key, rel.from_id, rel.to_id)
            if self.dry_run:
                if rel.origin is not None and not others:
                    self.rec.counts["relations_removed"] += 1
                    await self._relation_item(s, "relation_remove", t)
                continue
            await s.execute(
                delete(RelationSource).where(
                    RelationSource.relation_id == rid, RelationSource.instance_id == self.inst.id
                )
            )
            if rel.origin is None or others:
                continue
            try:
                async with events.savepoint(s):
                    await relation_service.delete_relation(
                        s,
                        self.actor,
                        rid,
                        reason="no longer reported by the connector",
                        context=dict(self.context),
                    )
            except AssetraError as exc:
                self.rec.counts["errors"] += 1
                await self._relation_item(s, "relation_remove", t, message=_errors_text(exc))
                continue
            self.rec.counts["relations_removed"] += 1
            await self._relation_item(s, "relation_remove", t)

    async def _obsolete_proposals(self, s: AsyncSession | None = None) -> None:
        if s is None:
            async with self.rt.db.writing() as s2:
                await self._obsolete_proposals(s2)
                await self.rec.flush(s2)
                await s2.commit()
            return
        rows = (
            await s.scalars(
                select(ConnectorProposal).where(
                    ConnectorProposal.instance_id == self.inst.id, ConnectorProposal.status == "open"
                )
            )
        ).all()
        now = clock.now()
        for p in rows:
            if (p.type_key, p.external_id) in self.proposed:
                continue
            self.rec.item(
                "proposal_obsolete",
                p.type_key,
                external_id=p.external_id,
                asset_id=p.target_asset_id,
                name=p.name,
                message="no longer reported"
                if self.inst.mode == "propose"
                else "the connector is in apply mode",
            )
            if not self.dry_run:
                p.status = "obsolete"
                p.updated_at = now
        await s.flush()


async def run_job(ctx: JobContext) -> dict[str, Any]:
    run_id = (ctx.payload or {}).get("run_id")
    if not isinstance(run_id, str):
        raise JobError("payload needs run_id", retry=False)
    engine = Engine(ctx.runtime, run_id, ctx)
    return await engine.execute()


async def abandon_run(info: JobRunInfo) -> None:
    """The job ended without the engine finishing the connector run (cancelled while queued, lease lost)."""
    from assetra.core.runtime import get_runtime

    run_id = (info.payload or {}).get("run_id")
    if not isinstance(run_id, str):
        return
    rt = get_runtime()
    async with rt.db.writing() as s:
        run = await s.get(ConnectorRun, run_id)
        if run is None or run.status not in ACTIVE:
            return
        run.status = "cancelled" if info.cancelled else "failed"
        run.error = (info.error or run.status)[:ERROR_MAX]
        run.finished_at = clock.now()
        run.stale_phase = "skipped_failed"
        inst = await s.get(ConnectorInstance, run.instance_id)
        engine = Engine(rt, run_id)
        await engine._history_finished(s, run, inst)
        await events.commit(s)
