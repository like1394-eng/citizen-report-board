"""보고서 사이트 올리기 시험 (내 PC 안의 가짜 사이트로).
    python tests/test_report_upload.py
"""
import http.server
import os
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import report_upload  # noqa: E402

GOT = {}


class H(http.server.BaseHTTPRequestHandler):
    def do_PUT(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n)
        if self.headers.get("Authorization") != "Bearer good-key-123456":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"ok":false}')
            return
        GOT[self.path] = body
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *a):
        pass


def test_sync():
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "2026" / "11"
        d.mkdir(parents=True)
        (d / "2026-11-20_주간.pdf").write_bytes(b"%PDF-1")
        (d / "2026-11-20_주간.hwpx").write_bytes(b"PK\x03\x04")
        (d / "memo.txt").write_text("x")
        (Path(tmp) / "_work").mkdir()
        (Path(tmp) / "_work" / "2026-11-20_주간.pdf").write_bytes(b"x")
        cfg = {"reports": {"dir": tmp, "upload": {"enabled": True, "url": "https://x.example", "key_env": "T_KEY"}}}
        assert report_upload.enabled(cfg) == (False, "업로드 키(REPORT_UPLOAD_KEY) 없음") or not report_upload.enabled(cfg)[0]
        os.environ["T_KEY"] = "bad"
        cfg["reports"]["upload"]["url"] = "https://127.0.0.1"           # https 만 허용하므로 시험에서는 put 을 직접 바꿔 쓴다
        assert len(report_upload.candidates(cfg)) == 2 and len(report_upload.pending(cfg)) == 2

        real_put = report_upload.put
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def put_local(c, rel, data, timeout=60):
            c = {"reports": {"upload": {"url": base, "key_env": "T_KEY"}}}
            return real_put(c, rel, data, timeout)
        report_upload.put = put_local
        r = report_upload.sync(cfg)
        assert r["sent"] == 0 and r["failed"] == 1 and "401" in r["error"], r          # 키가 틀리면 첫 실패에서 멈춘다
        os.environ["T_KEY"] = "good-key-123456"
        r = report_upload.sync(cfg)
        assert r["sent"] == 2 and r["failed"] == 0, r
        assert GOT["/api/upload?path=2026/11/2026-11-20_%EC%A3%BC%EA%B0%84.pdf"] == b"%PDF-1"
        assert report_upload.pending(cfg) == []                                          # 다시 올리지 않는다
        (d / "2026-11-20_주간.pdf").write_bytes(b"%PDF-1 changed")
        assert len(report_upload.pending(cfg)) == 1                                      # 바뀐 파일만
        assert report_upload.sync(cfg, only_new=False)["sent"] == 2                       # --all
        report_upload.put = real_put
    srv.shutdown()


if __name__ == "__main__":
    test_sync()
    print("ok test_sync")
