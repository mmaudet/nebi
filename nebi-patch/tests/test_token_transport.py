"""The tokens that nebi-patch sends stay inside TLS: `auto` tries HTTPS first and never takes a token to plain HTTP.

Real servers on 127.0.0.1. The one that speaks TLS uses a self-signed certificate that the test makes.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import http.server
import socket
import ssl
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from nebi_patch.cli import main as cli_main
from nebi_patch.uploader import check_robot_ota, trigger_zenoh_ota, upload_firmware

HOST = "127.0.0.1"
BEARER = "unit-test-bearer"
UPLOAD_TOKEN = "unit-test-upload-token"
TLS_HANDSHAKE = "TLS handshake"
ANSWER = b'{"state": "READY"}'  # of an upgrade task, the one thing the uploader waits for


class _Handler(http.server.BaseHTTPRequestHandler):
    server: OtaServer

    def handle(self) -> None:
        if not isinstance(self.connection, ssl.SSLSocket) and self.connection.recv(1, socket.MSG_PEEK) == b"\x16":
            self.server.requests.append(TLS_HANDSHAKE)  # a plain HTTP server cannot answer it: the connection closes
            return
        super().handle()

    def _answer(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.requests.append(f"{self.command} {self.path}")
        self.server.tokens += [self.headers[name] for name in ("Authorization", "Upload-Token") if name in self.headers]
        self.send_response(self.server.upload_status if self.path == "/upload" else 200)
        self.send_header("Content-Length", str(len(ANSWER)))
        self.end_headers()
        self.wfile.write(ANSWER)

    do_GET = do_POST = do_PATCH = _answer

    def log_message(self, format: str, *args: object) -> None:
        return


class OtaServer(http.server.ThreadingHTTPServer):
    """Stands for the robot's update server, or for whatever answers at its address: it keeps what it is sent."""

    daemon_threads = True

    def __init__(self, tls: ssl.SSLContext | None, upload_status: int) -> None:
        super().__init__((HOST, 0), _Handler)
        self.port = int(self.server_address[1])
        self.upload_status = upload_status
        self.requests: list[str] = []
        self.tokens: list[str] = []
        if tls is not None:
            self.socket = tls.wrap_socket(self.socket, server_side=True)


@contextlib.contextmanager
def ota_server(tls: ssl.SSLContext | None = None, upload_status: int = 200) -> Iterator[OtaServer]:
    server = OtaServer(tls, upload_status)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def tls(tmp_path: Path) -> ssl.SSLContext:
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
        .sign(key, hashes.SHA256())
    )
    cert_and_key = tmp_path / "robot.pem"
    cert_and_key.write_bytes(
        cert.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_and_key)
    return context


@pytest.fixture
def package(tmp_path: Path) -> Path:
    path = tmp_path / "V1_test.zip"
    path.write_bytes(b"not a real package: these tests skip its verification")
    return path


def test_auto_tries_https_first_and_sends_the_token_inside_tls(tls: ssl.SSLContext) -> None:
    with ota_server(tls) as server:
        info = check_robot_ota(HOST, server.port, bearer_token=BEARER)
    assert info["scheme"] == "https"
    assert server.tokens == [f"Bearer {BEARER}"] * 2  # /health and /list


def _status(port: int, package: Path) -> Any:
    return check_robot_ota(HOST, port, bearer_token=BEARER)


def _upload_v1(port: int, package: Path) -> Any:
    return upload_firmware(package, host=HOST, port=port, mode="v1", bearer_token=BEARER, verify_before_upload=False)


def _upload_v2(port: int, package: Path) -> Any:
    return upload_firmware(
        package,
        host=HOST,
        port=port,
        mode="v2",
        upgrade_id="uid",
        upload_token=UPLOAD_TOKEN,
        bearer_token="",
        verify_before_upload=False,
    )


def _install_v2(port: int, package: Path) -> Any:
    return asyncio.run(trigger_zenoh_ota(HOST, ota_port=port, upgrade_id="uid", upload_token=UPLOAD_TOKEN, bearer_token=""))


@pytest.mark.parametrize("send", [_status, _upload_v1, _upload_v2, _install_v2])
def test_auto_stops_rather_than_send_a_token_over_plain_http(
    send: Callable[[int, Path], Any], package: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_robot(**_kwargs: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr("nebi_patch.uploader.preflight_and_create_zenoh_task", no_robot)
    with ota_server() as server, pytest.raises(ValueError, match="--scheme http"):
        send(server.port, package)
    assert server.requests == [TLS_HANDSHAKE, "GET /health"]  # the probe alone, HTTPS first
    assert server.tokens == []


def test_auto_asks_for_no_upload_token_that_only_plain_http_would_carry(package: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def mint(**_kwargs: Any) -> tuple[str, str]:
        raise AssertionError("an upload session was opened")

    monkeypatch.setattr("nebi_patch.uploader._mint_v2_session", mint)
    with ota_server(upload_status=403) as server, pytest.raises(ValueError, match="--scheme http"):
        upload_firmware(package, host=HOST, port=server.port, bearer_token="", verify_before_upload=False)
    assert server.requests[-1] == "POST /upload"  # it carried no token, and the server refused it


def test_auto_accepts_plain_http_when_there_is_no_token_to_send() -> None:
    with ota_server() as server:
        assert check_robot_ota(HOST, server.port, bearer_token="")["scheme"] == "http"


def test_scheme_http_sends_the_token_over_plain_http() -> None:
    with ota_server() as server:
        check_robot_ota(HOST, server.port, scheme="http", bearer_token=BEARER)
    assert server.requests == ["GET /health", "GET /list"]
    assert server.tokens == [f"Bearer {BEARER}"] * 2


def test_the_command_line_names_the_way_out(capsys: pytest.CaptureFixture[str]) -> None:
    with ota_server() as server:
        assert cli_main(["status", "--host", HOST, "--port", str(server.port), "--bearer-token", BEARER]) == 1
    err = capsys.readouterr().err
    assert "--scheme http" in err and BEARER not in err
