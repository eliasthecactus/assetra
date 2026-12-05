"""CSV/JSON import (dry run by default, all-or-nothing apply) and streaming export."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse

from assetra.api.deps import WriteSession, get_rt, get_settings_dep, require
from assetra.api.idempotency import IdempotencyKeyHeader, build_idempotency, finish
from assetra.api.schemas.assets import ImportResult
from assetra.config import Settings
from assetra.core import events
from assetra.core.assets import importexport
from assetra.core.db import utcnow
from assetra.core.errors import PayloadTooLarge, ValidationFailed
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime

router = APIRouter(tags=["import-export"])

Importer = Annotated[AuthContext, Depends(require("assets:read", "assets:import"))]
Exporter = Annotated[AuthContext, Depends(require("assets:read", "assets:export"))]
_CHUNK = 64 * 1024


async def _read_limited(file: UploadFile, limit: int) -> bytes:
    buf = bytearray()
    while chunk := await file.read(_CHUNK):
        buf.extend(chunk)
        if len(buf) > limit:
            raise PayloadTooLarge(
                f"import file exceeds {limit} bytes (ASSETRA_MAX_IMPORT_BYTES)", limit=limit
            )
    return bytes(buf)


def _format_for(filename: str | None, fmt: str | None) -> Literal["csv", "json"]:
    if fmt in ("csv", "json"):
        return fmt  # type: ignore[return-value]
    if fmt:
        raise ValidationFailed(
            "invalid format", errors=[{"field": "format", "message": "must be csv or json"}]
        )
    return "json" if (filename or "").lower().endswith(".json") else "csv"


@router.post(
    "/import",
    response_model=ImportResult,
    operation_id="import_assets",
    description="Rows are numbered from 1 (first data row). With `dry_run=false` any row error → 422 "
    "with `errors[].row` and nothing is written.",
)
async def import_assets(
    request: Request,
    db: WriteSession,
    ctx: Importer,
    settings: Annotated[Settings, Depends(get_settings_dep)],
    file: Annotated[UploadFile, File()],
    type_key: Annotated[str, Form()],
    format: Annotated[Literal["csv", "json"] | None, Form()] = None,
    mapping: Annotated[str | None, Form(description="JSON object {source column: target}")] = None,
    mode: Annotated[Literal["create", "upsert"], Form()] = "create",
    match_on: Annotated[str | None, Form()] = None,
    dry_run: Annotated[bool, Form()] = True,
    idempotency_key: IdempotencyKeyHeader = None,
) -> Any:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > settings.max_import_bytes + _CHUNK:
        raise PayloadTooLarge(
            f"import exceeds {settings.max_import_bytes} bytes", limit=settings.max_import_bytes
        )
    content = await _read_limited(file, settings.max_import_bytes)
    parsed_mapping: dict[str, str] | None = None
    if mapping:
        try:
            raw = json.loads(mapping)
        except ValueError:
            raw = None
        if not isinstance(raw, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in raw.items()
        ):
            raise ValidationFailed(
                "invalid mapping",
                errors=[{"field": "mapping", "message": "must be a JSON object of strings"}],
            )
        parsed_mapping = raw
    fingerprint = json.dumps(
        [type_key, format, mapping, mode, match_on, dry_run, file.filename], separators=(",", ":")
    ).encode()
    idem = build_idempotency(request, ctx, idempotency_key, fingerprint + b"\0" + content)
    if not dry_run and idem and (replay := await idem.replay(db)):
        return replay
    opts = importexport.ImportOptions(
        type_key=type_key,
        fmt=_format_for(file.filename, format),
        mapping=parsed_mapping,
        mode=mode,
        match_on=match_on or None,
        dry_run=dry_run,
    )
    result = await importexport.import_assets(db, ctx, content, opts)
    out = ImportResult.model_validate(result.as_dict()).model_dump(mode="json")
    if dry_run:
        events.discard(db)
        await db.rollback()
        return out
    return await finish(db, idem, out)


@router.get(
    "/export",
    operation_id="export_assets",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/csv": {}, "application/json": {}}, "description": "File download"}},
)
async def export_assets(
    ctx: Exporter,
    rt: Annotated[Runtime, Depends(get_rt)],
    format: Annotated[Literal["csv", "json"], Query()] = "csv",
    type: str | None = None,
    filter: str | None = None,
    q: str | None = None,
) -> StreamingResponse:
    session = rt.db.sessionmaker()
    try:
        stream = importexport.export_assets(session, ctx, fmt=format, type_key=type, filter_expr=filter, q=q)
        first = await anext(stream)  # validates parameters before the response starts
        rows = await importexport.count_export(session, ctx, type_key=type, filter_expr=filter, q=q)
        # audited before the download starts, like the CLI export
        async for w in rt.db.write_session():
            await importexport.record_export(
                w, ctx, fmt=format, type_key=type, filter_expr=filter, q=q, rows=rows
            )
            await events.commit(w)
    except BaseException:
        await session.close()
        raise

    async def body() -> AsyncIterator[str]:
        try:
            yield first
            async for chunk in stream:
                yield chunk
        finally:
            await session.close()

    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    media = "text/csv; charset=utf-8" if format == "csv" else "application/json"
    return StreamingResponse(
        body(),
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="assets-{stamp}.{format}"'},
    )
