from __future__ import annotations

import http.client
import json
import struct
import threading
import zlib
from pathlib import Path

import pytest

from scorpion.screenshot_intake_console import load_token, make_server

TOKEN = "a"*64


def png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data))+kind+data+struct.pack(">I", zlib.crc32(kind+data))
    raw = b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    return raw+chunk(b"IDAT", zlib.compress(b"\x00\xff\xff\xff"))+chunk(b"IEND", b"")


def test_loopback_upload_rejects_bad_origin_token_and_duplicates(tmp_path: Path) -> None:
    tmp_path.chmod(0o700)
    with make_server(tmp_path, TOKEN, 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host = f"127.0.0.1:{server.server_port}"

        def request(method: str, path: str, headers: dict[str, str],
                    body: bytes | None = None) -> tuple[int, bytes]:
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request(method, path, body, headers)
                response = conn.getresponse()
                assert response.getheader("Cache-Control") == "no-store"
                return response.status, response.read()
            finally:
                conn.close()

        try:
            status, page = request("GET", "/", {"Host": host})
            assert status == 200 and b"Scorpion" in page and TOKEN.encode() not in page
            headers = {"Host": host, "Origin": "http://"+host,
                       "Authorization": "Bearer "+TOKEN, "Content-Type": "image/png"}
            assert request("POST", "/upload", {**headers, "Origin": "https://example.org"},
                           png())[0] == 403
            assert request("POST", "/upload", {**headers, "Authorization": "Bearer wrong"},
                           png())[0] == 401
            assert request("POST", "/upload", {**headers, "Host": "example.org"}, png())[0] == 403
            assert request("POST", "/upload", headers, b"not a png")[0] == 400
            status, body = request("POST", "/upload", headers, png())
            result = json.loads(body)
            assert status == 201 and result["authorizes_orders"] is False
            assert not result["source_authenticity_verified"]
            assert (tmp_path/(result["image_sha256"]+".png")).read_bytes() == png()
            assert request("POST", "/upload", headers, png())[0] == 400
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_token_requires_private_owned_regular_file(tmp_path: Path) -> None:
    token = tmp_path/"token"
    token.write_text(TOKEN+"\n")
    token.chmod(0o600)
    assert load_token(token) == TOKEN
    token.chmod(0o644)
    with pytest.raises(ValueError):
        load_token(token)
    link = tmp_path/"link"
    link.symlink_to(token)
    with pytest.raises(OSError):
        load_token(link)
