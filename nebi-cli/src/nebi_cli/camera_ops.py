"""Camera and media commands: photo, record, zoom, media (robot storage)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from nebi_cli import spec as S
from nebi_cli.errors import CACHE_DIR, AgentError
from nebi_cli.registry import Args, CommandGroup, command

logger = logging.getLogger(__name__)

MEDIA_KEEP = ("file_id", "filename", "file_type", "size_bytes", "duration_s", "created_at", "width", "height")


class CameraCommands(CommandGroup):
    @command("photo")
    async def photo(self, a: Args) -> dict[str, Any]:
        # `take_photo` always raises CAMERA_PHOTO_UNSUPPORTED. It comes first, before anything is listed on the robot's media
        # server, so that nothing is sent to the robot, and `--download` is refused with the same answer: there is no photo to save.
        await self.client().camera.take_photo()

    @command("record")
    async def record(self, a: Args) -> dict[str, Any]:
        c = self.client()
        act = a["action"]
        if act == "start":
            return await c.camera.start_recording()
        if act == "stop":
            return await c.camera.stop_recording()
        await c.camera.mark_highlight()
        return {"highlight": True}

    @command("zoom")
    async def zoom(self, a: Args) -> dict[str, Any]:
        c = self.client()
        z = max(1.0, min(4.0, float(a["factor"])))
        await c.camera.set_zoom(z)
        return {"zoom": z}

    @command("media")
    async def media(self, a: Args) -> dict[str, Any]:
        c = self.client()
        act = a.get("action") or "ls"
        fid = a.get("file_id")
        if act == "stats":
            return await c.media.stats()
        if act == "ls":
            lst = await c.media.list_files(limit=int(a.get("limit") or 20), file_type=a.get("type"))
            files = lst.get("files", []) or lst.get("items", [])
            out = [{k: f.get(k) for k in MEDIA_KEEP if k in f} for f in files]
            res: dict[str, Any] = {"count": len(out), "files": out}
            if lst.get("auth_required"):
                res["note"] = "Robot media server requires auth on this firmware; listing unavailable."
            return res
        if not fid:
            raise AgentError("BAD_ARGUMENT", f"`nebi media {act}` needs a file_id (see `nebi media ls`).", exit_code=S.EXIT_USAGE)
        if act == "get":
            meta: dict[str, Any] = {}
            try:
                meta = await c.media.get_file(fid)
            except Exception:  # metadata only names the file; fall back to the id
                logger.debug("media get_file failed", exc_info=True)
            path = Path(a["out"]) if a.get("out") else CACHE_DIR / "media" / (meta.get("filename") or fid)
            p = await c.media.save_file(fid, path)
            return {"file_id": fid, "path": str(p.resolve()), "size_bytes": p.stat().st_size}
        if act == "rm":
            return await c.media.delete_file(fid)
        raise AgentError("BAD_ARGUMENT", f"Unknown media action {act!r}.", exit_code=S.EXIT_USAGE)
