"""Media album proxy routes (the robot's media server, :8084).

`/api/media/files/{id}/content` streams the robot's response through instead of buffering the whole
file, and forwards `Range` requests: status 206, `Content-Range`, `Content-Length` and `Accept-Ranges`
pass through so `<video>` seeking works.

Robot-side failures surface as structured `NebiError` JSON (see `errors.py`): `MEDIA_AUTH_REQUIRED` (bearer
rejected), `MEDIA_UNREACHABLE`, `MEDIA_NOT_FOUND`, `MEDIA_STORAGE_BUSY`, or `NOT_CONNECTED` when there is no link,
so the gallery can tell "empty album" from "cannot read the album".
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from nebi_cockpit.deps import ClientDep, require_maintenance
from nebi_cockpit.errors import error_responses

_FORWARD_RESPONSE_HEADERS = ("content-length", "content-encoding", "content-range", "accept-ranges", "last-modified", "etag")
_STREAM_CHUNK_BYTES = 65536

_FILENAME_RE = re.compile(r'filename="?([^";]+)"?')
# The robot's media server sends sidecars (.thm JPEG thumbnails, .lrv low-res MP4 proxies) as application/octet-stream
_EXT_MEDIA_TYPES = {".thm": "image/jpeg", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".lrv": "video/mp4", ".mp4": "video/mp4"}

# What any reading of the album can answer, see `nebi.http.media_support`.
_ALBUM_ERRORS = ("MEDIA_TOKEN_MISSING", "MEDIA_AUTH_REQUIRED", "MEDIA_UNREACHABLE", "MEDIA_STORAGE_BUSY", "MEDIA_HTTP_ERROR")

router = APIRouter(prefix="/api/media", tags=["media"])


def _media_type(headers: Any) -> str:
    ctype = str(headers.get("content-type", "application/octet-stream"))
    if not ctype.startswith("application/octet-stream"):
        return ctype
    m = _FILENAME_RE.search(str(headers.get("content-disposition", "")))
    ext = ("." + m.group(1).rsplit(".", 1)[-1].lower()) if m and "." in m.group(1) else ""
    return _EXT_MEDIA_TYPES.get(ext, ctype)


@router.get("/status")
async def api_media_status(client: ClientDep) -> dict[str, Any]:
    """Can the album be read? `state` is `ok`, `empty`, `auth_error`, `unreachable` or `error`: even a refusal is a 200."""
    return await client.media.probe()


@router.get("/stats", responses=error_responses(*_ALBUM_ERRORS))
async def api_media_stats(client: ClientDep) -> dict[str, Any]:
    """How many photos and videos the robot holds, and the space they take."""
    return await client.media.stats()


@router.get("/files", responses=error_responses(*_ALBUM_ERRORS))
async def api_media_files(
    client: ClientDep, limit: int = 50, file_type: str | None = None, cursor: str | None = None, include_aux: bool = False
) -> dict[str, Any]:
    """One page of the robot's recordings, newest first. While `has_more` is true, pass `next_cursor` as `cursor` for the next
    page. A video carries the ids of its thumbnail and of its light version (`thumbnail_file_id`, `proxy_file_id`):
    `include_aux` lists those files too."""
    return await client.media.list_files(limit=limit, file_type=file_type, cursor=cursor, include_aux=include_aux)


@router.get("/files/{file_id}", responses=error_responses(*_ALBUM_ERRORS, "MEDIA_NOT_FOUND"))
async def api_media_file(file_id: str, client: ClientDep) -> dict[str, Any]:
    """What the robot knows about one recording."""
    return await client.media.get_file(file_id)


@router.get("/sessions", responses=error_responses(*_ALBUM_ERRORS))
async def api_media_sessions(client: ClientDep) -> dict[str, Any]:
    """The recording sessions, as the robot lists them."""
    return await client.media.list_sessions()


@router.get("/files/{file_id}/content", responses=error_responses(*_ALBUM_ERRORS, "MEDIA_NOT_FOUND"))
async def api_media_content(file_id: str, request: Request, client: ClientDep) -> Response:
    """The file itself, as it arrives from the robot. `Range` requests work, so that a player can seek."""
    stack = AsyncExitStack()
    # Errors (unreachable, 401/403, 404, ...) surface as NebiError -> structured JSON via the app handler.
    upstream = await stack.enter_async_context(
        client.media_http.open_content_stream(file_id, byte_range=request.headers.get("range"))  # client URL-encodes
    )
    out_headers = {h: upstream.headers[h] for h in _FORWARD_RESPONSE_HEADERS if h in upstream.headers}
    out_headers.setdefault("accept-ranges", "bytes")

    async def body() -> AsyncIterator[bytes]:
        try:
            # raw bytes: Content-Length is forwarded, so never let httpx undo a content-encoding
            async for chunk in upstream.aiter_raw(_STREAM_CHUNK_BYTES):
                yield chunk
        finally:
            await stack.aclose()

    return StreamingResponse(
        body(),
        status_code=upstream.status_code,
        headers=out_headers,
        media_type=_media_type(upstream.headers),
        background=BackgroundTask(stack.aclose),  # also closes if the body was never iterated
    )


@router.delete(
    "/files/{file_id}",
    dependencies=[Depends(require_maintenance)],
    responses=error_responses("MAINTENANCE_DISABLED", *_ALBUM_ERRORS, "MEDIA_NOT_FOUND"),
)
async def api_media_delete(file_id: str, client: ClientDep) -> dict[str, Any]:
    """Delete a recording for good. Only with a server that was started with `--allow-maintenance`."""
    return await client.media.delete_file(file_id)


@router.post("/format", dependencies=[Depends(require_maintenance)], responses=error_responses("MAINTENANCE_DISABLED"))
async def api_media_format(client: ClientDep) -> dict[str, Any]:
    """Erase the robot's storage. Only with a server that was started with `--allow-maintenance`."""
    return await client.media.format_storage()
