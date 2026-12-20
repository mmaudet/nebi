"""A firmware upload, a format and a media delete need `nebi-cockpit serve --allow-maintenance`."""

from __future__ import annotations

import hashlib
import json
import tracemalloc
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nebi.http import media_support
from nebi.simulator import MockNebiRobot
from nebi_cockpit import routes_system
from nebi_cockpit.app import create_app
from nebi_cockpit.cli import main

MIB = 1024**2
PREAMBLE = b'--end\r\nContent-Disposition: form-data; name="file"; filename="fw.tar"\r\n\r\n'
EPILOGUE = b"\r\n--end--\r\n"

Receive = Callable[[], Awaitable[dict[str, Any]]]


@pytest.fixture()
def serve(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Callable[..., tuple[TestClient, MockNebiRobot]]]:
    """Serve the cockpit on the simulator, with a photo and a video on it."""
    monkeypatch.setattr(media_support.Path, "home", lambda: tmp_path)  # no stray ~/.config/pynebi/media_token
    monkeypatch.delenv(media_support.MEDIA_TOKEN_ENV, raising=False)
    clients: list[TestClient] = []

    def start(**options: Any) -> tuple[TestClient, MockNebiRobot]:
        app = create_app(start_simulator=True, **options)
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        simulator: MockNebiRobot = app.state.manager.simulator
        simulator.capture_photo()
        return client, simulator

    yield start
    for client in clients:
        client.__exit__(None, None, None)


def upload(client: TestClient, receive: Receive, **headers: str) -> tuple[int, dict[str, Any]]:
    """Post a firmware whose body comes from `receive`, one piece at a time; returns the status and the JSON answer."""
    sent: list[dict[str, Any]] = []

    async def send(message: Any) -> None:
        sent.append(message)

    given = {"host": "127.0.0.1:8000", "content-type": "multipart/form-data; boundary=end"}
    given.update({name.replace("_", "-"): value for name, value in headers.items()})
    path = "/api/system/ota/upload"
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
        "path": path, "raw_path": path.encode(), "root_path": "", "query_string": b"",
        "headers": [(k.encode(), v.encode()) for k, v in given.items()],
        "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8000),
    }  # fmt: skip
    assert client.portal is not None
    client.portal.call(client.app, scope, receive, send)
    return sent[0]["status"], json.loads(b"".join(m.get("body", b"") for m in sent))


async def never_read() -> dict[str, Any]:
    raise AssertionError("the server read the body of a request that it refuses")


# ------------------------------------------------------------------------------------------------- without the option


def test_without_the_option_the_three_operations_are_refused_and_the_robot_gets_nothing(serve: Callable[..., Any]) -> None:
    client, simulator = serve()
    album, stage = dict(simulator.media_files), simulator.ota_stage
    answers = [
        client.post("/api/system/ota/upload", files={"file": ("fw.tar", b"firmware")}),
        client.post("/api/media/format"),
        client.delete(f"/api/media/files/{next(iter(album))}"),
    ]
    for answer in answers:
        assert answer.status_code == 403
        assert answer.json()["error"]["code"] == "MAINTENANCE_DISABLED"
        assert "nebi-cockpit serve --allow-maintenance" in answer.json()["error"]["hint"]
    assert simulator.media_files == album and album
    assert (simulator.ota_packages, simulator.ota_stage) == ([], stage)
    assert client.get("/api/status").json()["maintenance"] is False


def test_a_firmware_is_refused_before_it_is_sent(serve: Callable[..., Any]) -> None:
    client, _ = serve()
    status, answer = upload(client, never_read)
    assert (status, answer["error"]["code"]) == (403, "MAINTENANCE_DISABLED")


# ---------------------------------------------------------------------------------------------------- with the option


def test_with_the_option_the_three_operations_work(serve: Callable[..., Any]) -> None:
    client, simulator = serve(allow_maintenance=True)
    assert client.get("/api/status").json()["maintenance"] is True

    firmware = bytes(range(256)) * 10_000  # over the 1 MiB that stays in memory
    answer = client.post("/api/system/ota/upload", files={"file": ("fw.tar", firmware)})
    assert answer.status_code == 200 and answer.json()["ret_code"] == 0
    [package] = simulator.ota_packages
    assert (package["filename"], package["bytes"]) == ("fw.tar", len(firmware))
    assert package["md5"] == package["announced_md5"] == hashlib.md5(firmware).hexdigest()

    photo = next(f["file_id"] for f in client.get("/api/media/files").json()["files"] if f["file_type"] == "photo")
    assert client.delete(f"/api/media/files/{photo}").status_code == 200
    assert simulator.media_files and photo not in simulator.media_files
    assert client.post("/api/media/format").status_code == 200
    assert simulator.media_files == {}


def test_an_upload_without_a_file_is_a_bad_request(serve: Callable[..., Any]) -> None:
    client, simulator = serve(allow_maintenance=True)
    for body in ({}, {"data": {"file": "not a file"}}, {"json": {"file": "fw.tar"}}):
        assert client.post("/api/system/ota/upload", **body).status_code == 422
    assert simulator.ota_packages == []


def test_an_upload_with_other_fields_is_refused(serve: Callable[..., Any]) -> None:
    """Unlike a file, a text field stays in memory, up to 1 MiB each."""
    client, simulator = serve(allow_maintenance=True)
    fields = {f"field{n}": "x" for n in range(2)}
    assert client.post("/api/system/ota/upload", data=fields, files={"file": ("fw.tar", b"firmware")}).status_code == 400
    assert simulator.ota_packages == []


def test_a_page_of_another_site_gets_none_of_the_three_operations(serve: Callable[..., Any]) -> None:
    """With the option, only the check of the Origin stands between such a page and the robot."""
    client, simulator = serve(allow_maintenance=True)
    album, stage = dict(simulator.media_files), simulator.ota_stage
    elsewhere = {"origin": "http://evil.example"}
    answers = [
        client.post("/api/system/ota/upload", files={"file": ("fw.tar", b"firmware")}, headers=elsewhere),
        client.post("/api/media/format", headers={"referer": "http://evil.example/page"}),
        client.delete(f"/api/media/files/{next(iter(album))}", headers=elsewhere),
    ]
    assert [answer.status_code for answer in answers] == [403] * 3
    assert simulator.media_files == album and album
    assert (simulator.ota_packages, simulator.ota_stage) == ([], stage)


def test_a_firmware_over_2_gib_is_refused_before_it_is_sent(serve: Callable[..., Any]) -> None:
    client, simulator = serve(allow_maintenance=True)
    status, answer = upload(client, never_read, content_length=str(2 * 1024**3 + 1))
    assert (status, answer["error"]["code"]) == (413, "OTA_TOO_LARGE")
    assert simulator.ota_packages == []


def test_a_firmware_of_unknown_length_is_cut_at_the_limit(serve: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """A chunked upload does not say its length."""
    client, simulator = serve(allow_maintenance=True)
    monkeypatch.setattr(routes_system, "MAX_FIRMWARE_BYTES", 2 * MIB)
    received = 0

    async def endless() -> dict[str, Any]:
        nonlocal received
        assert received < 8 * MIB, "the server reads on over the limit"  # it would fill the disk
        chunk = bytes(MIB // 4) if received else PREAMBLE
        received += len(chunk)
        return {"type": "http.request", "body": chunk, "more_body": True}

    status, answer = upload(client, endless, transfer_encoding="chunked")
    assert (status, answer["error"]["code"]) == (413, "OTA_TOO_LARGE")
    assert 2 * MIB < received <= 2 * MIB + MIB // 4  # it stops at the first piece over the limit
    assert simulator.ota_packages == []


def test_an_upload_that_stops_halfway_does_not_reach_the_robot(serve: Callable[..., Any]) -> None:
    client, simulator = serve(allow_maintenance=True)
    messages = iter([{"type": "http.request", "body": PREAMBLE + b"half", "more_body": True}, {"type": "http.disconnect"}])

    async def receive() -> dict[str, Any]:
        return next(messages)

    assert upload(client, receive, content_length="100000")[0] == 400
    assert simulator.ota_packages == []


def test_a_firmware_is_not_held_in_memory(serve: Callable[..., Any]) -> None:
    client, simulator = serve(allow_maintenance=True)
    size, chunk = 48 * MIB, bytes(MIB // 4)
    pieces = iter([PREAMBLE, *[chunk] * (size // len(chunk)), EPILOGUE])

    async def receive() -> dict[str, Any]:
        piece = next(pieces)
        return {"type": "http.request", "body": piece, "more_body": piece is not EPILOGUE}

    tracemalloc.start()
    try:
        status, _ = upload(client, receive, transfer_encoding="chunked")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert status == 200 and simulator.ota_packages[0]["bytes"] == size
    assert peak < size / 3, f"{peak / MIB:.0f} MiB held for a firmware of {size / MIB:.0f} MiB"


# -------------------------------------------------------------------------------------------------- nebi-cockpit serve


@pytest.mark.parametrize(("options", "allowed"), [([], False), (["--allow-maintenance"], True)])
def test_the_option_of_the_command(monkeypatch: pytest.MonkeyPatch, options: list[str], allowed: bool) -> None:
    served: list[FastAPI] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **_: served.append(app))
    main(["serve", *options])
    with TestClient(served[0], base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/status").json()["maintenance"] is allowed
