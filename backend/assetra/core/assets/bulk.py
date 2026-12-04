"""Bulk create/update/delete: one transaction, all or nothing, errors reported per operation index."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core.assets.service import WriteOptions, create_asset, delete_asset, patch_asset
from assetra.core.errors import AssetraError, ValidationFailed
from assetra.core.rbac import AuthContext

MAX_OPERATIONS = 1000


async def run_bulk(
    session: AsyncSession,
    ctx: AuthContext,
    operations: Sequence[dict[str, Any]],
    *,
    reason: str | None = None,
) -> list[dict[str, Any]]:
    """Apply ``operations`` in order inside the caller's transaction.

    Every operation is attempted so the caller sees all problems at once. If any fails, raises
    ``ValidationFailed`` with ``errors[].index``; the caller must roll back (nothing is committed here).
    Scope checks use the ``assets:bulk`` grant scopes.
    """
    if len(operations) > MAX_OPERATIONS:
        raise ValidationFailed(
            "too many operations",
            errors=[{"field": "operations", "message": f"at most {MAX_OPERATIONS} operations per call"}],
        )
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    opts = WriteOptions(perm="assets:bulk", reason=reason)
    for index, op in enumerate(operations):
        kind = op["op"]
        try:
            if kind == "create":
                data = dict(op["data"])
                row = await create_asset(
                    session, ctx, data, WriteOptions(perm=opts.perm, reason=data.get("reason") or reason)
                )
            elif kind == "update":
                data = dict(op["data"])
                row = await patch_asset(
                    session,
                    ctx,
                    op["id"],
                    op["version"],
                    data,
                    WriteOptions(perm=opts.perm, reason=data.get("reason") or reason),
                )
            else:
                row = await delete_asset(session, ctx, op["id"], reason=reason, perm=opts.perm)
            results.append({"index": index, "op": kind, "id": row.id, "version": row.version})
        except AssetraError as exc:
            if exc.errors:
                errors.extend({**e, "index": index} for e in exc.errors)
            else:
                errors.append({"field": None, "message": exc.detail, "index": index})
    if errors:
        failed = len({e["index"] for e in errors})
        raise ValidationFailed(
            f"{failed} of {len(operations)} operations failed; nothing was applied", errors=errors
        )
    return results
