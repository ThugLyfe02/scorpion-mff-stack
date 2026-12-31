"""Loopback-only operator screenshot intake, with no order or market authority.

Run on a dedicated private host; remote operators use an authenticated SSH
tunnel. This is an intake surface, not a public web service or broker terminal.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import os
import re
import stat
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, cast

from .provenance import canonical_json
from .screenshot_trade_intelligence import MAX_IMAGE
from .screenshot_upload import stage_bytes

_SCRIPT = """const f=document.querySelector('form'),o=document.querySelector('output');
f.addEventListener('submit',async e=>{e.preventDefault();const b=f.querySelector('button');
b.disabled=true;o.textContent='Staging…';try{const r=await fetch('/upload',{method:'POST',
headers:{'Authorization':'Bearer '+f.token.value,'Content-Type':'image/png'},
body:f.image.files[0]});const j=await r.json();o.textContent=r.ok?
'Staged: '+j.image_sha256+'\\nAwaiting independent provenance; no trade authorized.':
'Refused: '+j.error;}catch{ o.textContent='Intake unavailable.'; }
finally{b.disabled=false;f.token.value='';}});"""
_STYLE = """body{background:#10161d;color:#e5edf5;font:16px system-ui;max-width:660px;
margin:70px auto;padding:20px}h1{font-size:34px;letter-spacing:-1px}
form{display:grid;gap:18px;border:1px solid #364655;padding:24px;border-radius:12px}
input,button{font:inherit;padding:12px;border-radius:6px}input{background:#1b2631;
color:#e5edf5;border:1px solid #637586}button{background:#a7f3c0;color:#102218;
border:0;font-weight:700}output{white-space:pre-wrap;overflow-wrap:anywhere;color:#a7f3c0}
p{color:#a5b2c1;line-height:1.5}label{display:grid;gap:8px}"""
_PAGE = ("""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Scorpion private intake</title><style>"""+_STYLE+"""</style><main>
<h1>Scorpion · Private intake</h1><p>Stage a trade screenshot for independent
source verification and analysis. Uploads cannot approve or execute an order.</p>
<form><label>Operator intake token<input name="token" type="password" required
autocomplete="off" maxlength="64"></label><label>Trade screenshot (PNG, max 8 MiB)
<input name="image" type="file" accept="image/png" required></label>
<button type="submit">Stage screenshot</button><output aria-live="polite"></output>
</form></main><script>"""+_SCRIPT+"</script></html>").encode()


def _hash(value: str) -> str:
    return "sha256-"+base64.b64encode(hashlib.sha256(value.encode()).digest()).decode()


def load_token(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid():
            raise ValueError("private owned token file required")
        raw = handle.read(66)
    token = raw.decode("ascii").removesuffix("\n")
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        raise ValueError("64-character lowercase hex intake token required")
    return token


def make_server(directory: Path, token: str, port: int = 8765) -> HTTPServer:
    if not re.fullmatch(r"[a-f0-9]{64}", token) or not 0 <= port <= 65535:
        raise ValueError("invalid console configuration")
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid():
        raise ValueError("private owned upload directory required")

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            self.request.settimeout(3.0)
            super().setup()

        def log_message(self, format: str, *args: Any) -> None:
            # Never log paths, tokens, private screenshots or request contents.
            return

        def _host(self) -> str:
            return f"127.0.0.1:{cast(HTTPServer, self.server).server_port}"

        def _reply(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; connect-src 'self'; "
                             f"script-src '{_hash(_SCRIPT)}'; style-src '{_hash(_STYLE)}'; "
                             "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def _json(self, status: int, value: object) -> None:
            self._reply(status, canonical_json(value).encode(), "application/json")

        def do_GET(self) -> None:  # noqa: N802
            if self.headers.get_all("Host") != [self._host()] or self.path != "/":
                self._json(404, {"error": "not found"})
                return
            self._reply(200, _PAGE, "text/html; charset=utf-8")

        def do_POST(self) -> None:  # noqa: N802
            if (self.path != "/upload" or self.headers.get_all("Host") != [self._host()]
                    or self.headers.get_all("Origin") != ["http://"+self._host()]):
                self._json(403, {"error": "origin refused"})
                return
            authorization = self.headers.get_all("Authorization")
            if (authorization is None or len(authorization) != 1
                    or not hmac.compare_digest(authorization[0].encode(),
                                               ("Bearer "+token).encode())):
                self._json(401, {"error": "intake authorization required"})
                return
            lengths = self.headers.get_all("Content-Length")
            if (self.headers.get_all("Transfer-Encoding") is not None or lengths is None
                    or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0])
                    or not 33 <= int(lengths[0]) <= MAX_IMAGE
                    or self.headers.get_all("Content-Type") != ["image/png"]):
                self._json(400, {"error": "bounded PNG required"})
                return
            try:
                raw = self.rfile.read(int(lengths[0]))
                if len(raw) != int(lengths[0]):
                    raise ValueError("truncated request")
                result = stage_bytes(raw, directory)
            except (ValueError, OSError):
                self._json(400, {"error": "invalid or duplicate upload"})
                return
            self._json(201, result)

    return HTTPServer(("127.0.0.1", port), Handler)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-inbox", type=Path, required=True)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with make_server(args.private_inbox, load_token(args.token_file), args.port) as server:
        server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
