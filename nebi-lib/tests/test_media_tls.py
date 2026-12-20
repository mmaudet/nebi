"""Media client transport: HTTPS first, the bearer token never outside TLS, plain HTTP only for a simulator on this machine.

Real sockets on 127.0.0.1. The robot's media server is the simulator's media app served over TLS with a self-signed
certificate that each test generates (nothing is committed), and `Tap` is a recording TCP listener that sees exactly
the bytes the client puts on the wire: a transparent proxy in front of a real server, or a server that is not TLS.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import ipaddress
import socket
import struct
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from nebi.exceptions import NebiError
from nebi.http import media_support as ms
from nebi.http.clients import ConfigHttpClient, MediaHttpClient
from nebi.sim.http import build_http_app
from nebi.simulator import MockNebiRobot

TOKEN = "unit-test-media-token-4f9a1c"  # the user's token; the simulator app is made to accept it
TLS_HANDSHAKE = b"\x16\x03"  # first bytes of a TLS ClientHello record (handshake, TLS 1.x)
PROXY_VARIABLES = [f(name) for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY") for f in (str.upper, str.lower)]

ASGIApp = Callable[[MutableMapping[str, Any], Callable[[], Awaitable[Any]], Callable[[Any], Awaitable[None]]], Awaitable[None]]


def write_self_signed_cert(directory: Path) -> tuple[str, str]:
    """A throwaway self-signed certificate and key for 127.0.0.1, like the robot's device certificate."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "nebi-test-robot")])
    now = datetime.datetime.now().astimezone()
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = directory / "robot.pem", directory / "robot.key"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return str(cert_file), str(key_file)


class SeenAuth:
    """ASGI wrapper noting the Authorization header of every request that reaches the app (inside TLS, if any)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.headers: list[str] = []

    async def __call__(self, scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            self.headers.append(dict(scope["headers"]).get(b"authorization", b"").decode())
        await self.app(scope, receive, send)


@contextlib.asynccontextmanager
async def serve(app: ASGIApp, *, tls: tuple[str, str] | None = None) -> AsyncIterator[int]:
    """Serve `app` with uvicorn on 127.0.0.1 (over TLS when given a certificate and key) and yield the port."""
    kwargs: dict[str, Any] = {"ssl_certfile": tls[0], "ssl_keyfile": tls[1]} if tls else {}
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", lifespan="off", **kwargs))
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            task.result()
        await asyncio.sleep(0.01)
    try:
        yield int(server.servers[0].sockets[0].getsockname()[1])
    finally:
        server.should_exit = True
        await task


class Tap:
    """A TCP listener on 127.0.0.1 recording what clients send, one entry per connection in `connections`.

    `behaviour` is read when a client connects. "relay" forwards to the local port `upstream` (a transparent proxy); the
    others play a server that is not TLS: "plain" answers whatever it gets with an HTTP 401 and closes, "silent" never
    answers, "close" closes without an answer, "reset" slams the connection shut.
    """

    def __init__(self, *, upstream: int | None = None, behaviour: str = "relay") -> None:
        self.upstream, self.behaviour, self.port = upstream, behaviour, 0
        self.connections: list[bytearray] = []
        self._writers: list[asyncio.StreamWriter] = []
        self._server: asyncio.Server | None = None

    async def __aenter__(self) -> Tap:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = int(self._server.sockets[0].getsockname()[1])
        return self

    async def __aexit__(self, *_exc: object) -> None:
        assert self._server is not None
        self._server.close()
        self.drop_connections()
        await self._server.wait_closed()

    def drop_connections(self) -> None:
        """Close every connection a client has open (the port changes hands: new connections meet the new behaviour)."""
        for writer in self._writers:
            writer.close()

    @property
    def received(self) -> bytes:
        """Everything every client sent, connections end to end."""
        return b"".join(self.connections)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        record = bytearray()
        self.connections.append(record)
        self._writers.append(writer)
        try:
            if self.behaviour == "reset":
                sock = writer.get_extra_info("socket")
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # close() sends RST
                writer.transport.abort()
            elif self.behaviour == "relay":
                await self._relay(reader, writer, record)
            else:
                record.extend(await reader.read(65536))
                if self.behaviour == "plain":
                    writer.write(b"HTTP/1.1 401 Unauthorized\r\ncontent-length: 0\r\nconnection: close\r\n\r\n")
                    await writer.drain()
                elif self.behaviour == "silent":  # hold the connection until the client gives up
                    while chunk := await reader.read(65536):
                        record.extend(chunk)
        except OSError:
            pass
        finally:
            writer.close()

    async def _relay(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, record: bytearray) -> None:
        up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self.upstream)

        async def pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter, sink: bytearray | None) -> None:
            try:
                while chunk := await src.read(65536):
                    if sink is not None:
                        sink.extend(chunk)
                    dst.write(chunk)
                    await dst.drain()
            except OSError:
                pass
            finally:
                dst.close()

        await asyncio.gather(pump(reader, up_writer, record), pump(up_reader, writer, None))


@pytest.fixture(autouse=True)
def isolated_tokens(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(ms.Path, "home", lambda: tmp_path)  # no stray ~/.config/pynebi/media_token
    monkeypatch.delenv(ms.MEDIA_TOKEN_ENV, raising=False)
    for name in PROXY_VARIABLES:  # nor the developer's proxy
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def sim(monkeypatch: pytest.MonkeyPatch) -> MockNebiRobot:
    """A simulator whose media app takes TOKEN as the user's token, with one photo (file id 1) in its album."""
    monkeypatch.setattr("nebi.sim.http.token_matches_firmware", lambda token: token == TOKEN)
    robot = MockNebiRobot(ucp_port=0, http_port=0)
    robot._seed_demo_media()
    return robot


@pytest.fixture()
def cert(tmp_path: Path) -> tuple[str, str]:
    return write_self_signed_cert(tmp_path)


# ----------------------------------------------------------------------------- the robot: TLS


@pytest.mark.asyncio
async def test_json_calls_never_leave_tls(sim: MockNebiRobot, cert: tuple[str, str]) -> None:
    seen = SeenAuth(build_http_app(sim))
    async with serve(seen, tls=cert) as robot_port, Tap(upstream=robot_port) as tap:
        client = MediaHttpClient("127.0.0.1", port=tap.port, token=TOKEN, timeout=5.0)
        try:
            assert (await client.stats())["photos"] == 1
            assert [f["file_id"] for f in (await client.list_files())["files"]] == ["1"]
        finally:
            await client.close()

    assert tap.connections[0].startswith(TLS_HANDSHAKE)  # the very first bytes on the wire are a TLS handshake
    assert TOKEN.encode() not in tap.received  # no byte of the token travels outside TLS
    assert seen.headers and set(seen.headers) == {f"Bearer {TOKEN}"}  # and the robot did receive it, decrypted
    assert sim.media_auth_failures == 0


async def _stats(client: MediaHttpClient) -> None:
    assert (await client.stats())["photos"] == 1


async def _download(client: MediaHttpClient) -> None:
    body, _ = await client.download_content("1", byte_range="bytes=0-9")
    assert len(body) == 10


async def _open_stream(client: MediaHttpClient) -> None:
    async with client.open_content_stream("1", "bytes=0-9") as resp:
        assert resp.status_code == 206
        assert len(await resp.aread()) == 10


async def _stream(client: MediaHttpClient) -> None:
    assert b"".join([chunk async for chunk in client.stream_content("1", chunk_size=1024)])[:2] == b"\xff\xd8"


@pytest.mark.asyncio
@pytest.mark.parametrize("first_call", [_download, _open_stream, _stream], ids=lambda call: call.__name__.strip("_"))
async def test_content_never_leaves_tls(sim: MockNebiRobot, cert: tuple[str, str], first_call: Any) -> None:
    seen = SeenAuth(build_http_app(sim))
    async with serve(seen, tls=cert) as robot_port, Tap(upstream=robot_port) as tap:
        client = MediaHttpClient("127.0.0.1", port=tap.port, token=TOKEN, timeout=5.0)
        try:
            await first_call(client)  # a content request is the first request of the session
        finally:
            await client.close()

    assert tap.connections[0].startswith(TLS_HANDSHAKE)
    assert TOKEN.encode() not in tap.received
    assert seen.headers and set(seen.headers) == {f"Bearer {TOKEN}"}


# ----------------------------------------------------------------------------- the simulator: plain HTTP on this machine


@pytest.mark.asyncio
async def test_simulator_album_works_after_one_failed_handshake() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0)
    await sim.start()
    try:
        async with Tap(upstream=sim.http_port) as tap:
            client = MediaHttpClient(sim.host, port=tap.port, timeout=5.0)
            try:
                assert (await client.stats())["photos"] == 1
                file_id = (await client.list_files())["files"][0]["file_id"]
                body, _ = await client.download_content(file_id)
                assert body[:2] == b"\xff\xd8"
                async with client.open_content_stream(file_id, "bytes=0-9") as resp:
                    assert resp.status_code == 206
            finally:
                await client.close()
        auth_failures = sim.media_auth_failures
    finally:
        await sim.stop()

    handshakes = [c for c in tap.connections if c.startswith(TLS_HANDSHAKE)]
    assert len(handshakes) == 1  # the one probe of the first request, then the client remembers the port is not TLS
    assert ms.SIM_MEDIA_TOKEN.encode() not in handshakes[0]
    assert any(ms.SIM_MEDIA_TOKEN.encode() in c for c in tap.connections if c.startswith(b"GET "))  # plain HTTP, on loopback
    assert auth_failures == 0


@pytest.mark.asyncio
async def test_burst_of_first_requests_works_against_the_simulator() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0)
    await sim.start()
    try:
        async with Tap(upstream=sim.http_port) as tap:
            client = MediaHttpClient(sim.host, port=tap.port, timeout=5.0)
            try:  # the gallery asks for many thumbnails at once, before the client knows what the port speaks
                bodies = await asyncio.gather(*(client.download_content("1") for _ in range(8)))
                probes = sum(c.startswith(TLS_HANDSHAKE) for c in tap.connections)
                await client.stats()
                await client.download_content("1")
            finally:
                await client.close()
    finally:
        await sim.stop()

    assert all(body[:2] == b"\xff\xd8" for body, _ in bodies)
    assert sum(c.startswith(TLS_HANDSHAKE) for c in tap.connections) == probes  # known now: no more probes


@pytest.mark.asyncio
@pytest.mark.parametrize("variable", ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"])
async def test_a_simulator_on_this_machine_is_not_reached_through_a_proxy(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, variable: str
) -> None:
    async with serve(build_http_app(sim)) as sim_port, Tap(behaviour="plain") as proxy:
        monkeypatch.setenv(variable, f"http://127.0.0.1:{proxy.port}")
        client = MediaHttpClient("127.0.0.1", port=sim_port, token=TOKEN, timeout=5.0)
        try:
            assert (await client.stats())["photos"] == 1  # plain HTTP, straight to the simulator on this machine
        finally:
            await client.close()

    assert proxy.connections == []  # the proxy, another machine as far as the token goes, never heard of the request


@pytest.mark.asyncio
async def test_nothing_but_a_handshake_is_sent_before_the_port_is_known_to_be_plain() -> None:
    async with Tap(behaviour="plain") as tap:  # on this machine, a port that is not TLS: the simulator's case
        client = MediaHttpClient("127.0.0.1", port=tap.port, token=TOKEN, timeout=5.0)
        try:
            with pytest.raises(NebiError) as err:  # the listener answers every request with a 401
                await client.stats()
        finally:
            await client.close()

    assert err.value.code == "MEDIA_AUTH_REQUIRED"
    probe, request = tap.connections[:2]
    assert probe.startswith(TLS_HANDSHAKE) and TOKEN.encode() not in probe and b"HTTP/1.1" not in probe
    assert request.startswith(b"GET /media/stats HTTP/1.1") and f"Bearer {TOKEN}".encode() in request


# ----------------------------------------------------------------------------- never plain HTTP to another machine


ROBOT_NAME = "nebi-robot.test"  # a robot reached by name: nothing proves it is this machine


@pytest.mark.asyncio
@pytest.mark.parametrize("call", [_stats, _download, _open_stream, _stream], ids=lambda call: call.__name__.strip("_"))
async def test_port_of_another_host_that_is_not_tls_never_gets_the_token(monkeypatch: pytest.MonkeyPatch, call: Any) -> None:
    resolve = socket.getaddrinfo
    name = (ROBOT_NAME, ROBOT_NAME.encode())  # anyio resolves the name as bytes
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: resolve("127.0.0.1" if host in name else host, *a, **k))
    async with Tap(behaviour="plain") as tap:  # what an attacker answering for the robot's address would run
        client = MediaHttpClient(ROBOT_NAME, port=tap.port, token=TOKEN, timeout=5.0)
        try:
            with pytest.raises(NebiError) as err:
                await call(client)
        finally:
            await client.close()

    assert err.value.code == "MEDIA_UNREACHABLE" and "TLS handshake failed" in err.value.message
    assert [bytes(c[:2]) for c in tap.connections] == [TLS_HANDSHAKE]  # one handshake attempt, then nothing
    assert TOKEN.encode() not in tap.received


@pytest.mark.asyncio
async def test_port_that_stops_speaking_tls_never_gets_the_token(sim: MockNebiRobot, cert: tuple[str, str]) -> None:
    async with serve(build_http_app(sim), tls=cert) as robot_port, Tap(upstream=robot_port) as tap:
        # on this machine, where plain HTTP is allowed: only the memory that HTTPS has answered stops the downgrade
        client = MediaHttpClient("127.0.0.1", port=tap.port, token=TOKEN, timeout=5.0)
        try:
            assert (await client.stats())["photos"] == 1  # HTTPS has answered once
            before = len(tap.connections)
            tap.behaviour = "plain"  # the port changes hands: what answers now is not TLS
            tap.drop_connections()
            await asyncio.sleep(0.05)  # let the client see its connection close
            for _ in range(2):  # (should the first call still meet the closed connection, the second opens a new one)
                with pytest.raises(NebiError) as err:
                    await client.stats()
        finally:
            await client.close()

    after = tap.connections[before:]
    assert err.value.code == "MEDIA_UNREACHABLE"
    assert after and all(c.startswith(TLS_HANDSHAKE) for c in after)  # the client only tried TLS again
    assert TOKEN.encode() not in b"".join(after)


@pytest.mark.asyncio
@pytest.mark.parametrize("behaviour", ["silent", "close", "reset"])
async def test_no_answer_is_not_a_reason_for_plain_http(behaviour: str) -> None:
    async with Tap(behaviour=behaviour) as tap:
        client = MediaHttpClient("127.0.0.1", port=tap.port, token=TOKEN, timeout=0.5)
        try:
            with pytest.raises(NebiError) as err:
                await client.stats()
        finally:
            await client.close()

    assert err.value.code == "MEDIA_UNREACHABLE"
    assert len(tap.connections) == 1 and TOKEN.encode() not in tap.received


@pytest.mark.asyncio
async def test_refused_connection_is_not_a_reason_for_plain_http(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as s:  # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    attempts: list[int] = []
    connect = socket.socket.connect

    def counting_connect(self: socket.socket, address: Any) -> None:
        attempts.append(address[1])
        connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", counting_connect)
    client = MediaHttpClient("127.0.0.1", port=port, token=TOKEN, timeout=2.0)
    try:
        with pytest.raises(NebiError) as err:
            await client.stats()
    finally:
        await client.close()

    assert err.value.code == "MEDIA_UNREACHABLE"
    assert attempts.count(port) == 1  # the https attempt; no second connection in plain HTTP


# ----------------------------------------------------------------------------- what stays as it was


@pytest.mark.asyncio
async def test_config_client_still_starts_in_plain_http_and_upgrades(sim: MockNebiRobot, cert: tuple[str, str]) -> None:
    async with serve(build_http_app(sim), tls=cert) as robot_port, Tap(upstream=robot_port) as tap:
        client = ConfigHttpClient("127.0.0.1", port=tap.port, timeout=5.0)  # it sends no token
        try:
            assert (await client.health())["ok"] is True
            assert client.base_url.startswith("https://")
        finally:
            await client.close()

    assert tap.connections[0].startswith(b"GET /config/v1/local/health HTTP/1.1")


@pytest.mark.parametrize("host", ["127.0.0.1", "127.1.2.3", "::1", "[::1]", "localhost", "LocalHost", "localhost."])
def test_plain_http_is_allowed_for_this_machine(host: str) -> None:
    assert ms.plain_http_allowed(host)


@pytest.mark.parametrize(
    "host",
    [
        "192.168.7.1",
        "192.0.2.10",
        "198.51.100.7",
        "0.0.0.0",
        "::",
        "nebi.local",
        ROBOT_NAME,
        "127.example.test",
        "localhost.example.test",
        "",
    ],
)
def test_plain_http_is_not_allowed_for_another_machine(host: str) -> None:
    assert not ms.plain_http_allowed(host)
