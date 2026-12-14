"""가격 예측 사이트 로컬 서버: site/ 정적 파일 + data/ 결과 JSON, gzip 압축 응답."""
from __future__ import annotations

import gzip
import mimetypes
import sys
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
DATA = ROOT / "results"


@lru_cache(maxsize=64)
def load(path: str, mtime: float) -> tuple[bytes, bytes]:
    raw = Path(path).read_bytes()
    return raw, gzip.compress(raw, 6)


class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # 조용히
        pass

    def do_GET(self):
        p = self.path.split("?")[0].split("#")[0]
        if p in ("", "/"):
            p = "/index.html"
        if ".." in p:
            return self.send_error(400)
        f = (DATA / p[len("/data/"):]) if p.startswith("/data/") else (SITE / p.lstrip("/"))
        if not f.is_file():
            return self.send_error(404)
        raw, gz = load(str(f), f.stat().st_mtime)
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if f.suffix in (".js", ".css", ".html", ".json"):
            ctype += "; charset=utf-8"
        use_gz = "gzip" in self.headers.get("Accept-Encoding", "")
        body = gz if use_gz else raw
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Robots-Tag", "noindex")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8610
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
