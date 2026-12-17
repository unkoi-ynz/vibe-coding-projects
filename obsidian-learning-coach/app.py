from __future__ import annotations

import argparse
import json
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from coach_core import CoachError, LearningService


APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"


class CoachRequestHandler(BaseHTTPRequestHandler):
    service: LearningService
    server_version = "ObsidianLearningCoach/1.0"

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    def _json(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise CoachError("请求长度无效") from exc
        if length <= 0:
            return {}
        if length > 2_000_000:
            raise CoachError("请求内容过大", 413)
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CoachError("请求不是有效 JSON") from exc
        if not isinstance(payload, dict):
            raise CoachError("请求 JSON 必须是对象")
        return payload

    def _static(self, path: str) -> None:
        relative = "index.html" if path in {"", "/"} else path.lstrip("/")
        candidate = (STATIC_DIR / relative).resolve()
        try:
            candidate.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not candidate.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
        }.get(candidate.suffix.lower(), "application/octet-stream")
        data = candidate.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/health":
                self._json(self.service.health())
                return
            if parsed.path == "/api/notes":
                query = parse_qs(parsed.query).get("q", [""])[0]
                self._json({"ok": True, "notes": self.service.notes(query)})
                return
            if parsed.path == "/api/config":
                self._json({"ok": True, "config": self.service.public_config()})
                return
            self._static(parsed.path)
        except CoachError as exc:
            self._json({"ok": False, "error": str(exc)}, exc.status)
        except Exception as exc:
            self._json({"ok": False, "error": f"应用错误：{exc}"}, 500)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            payload = self._body()
            if parsed.path == "/api/config":
                config = self.service.update_config(payload)
                self._json({"ok": True, "config": config})
                return
            if parsed.path == "/api/session/start":
                result = self.service.start_session(
                    source_files=list(payload.get("source_files", [])),
                    focus=str(payload.get("focus", "")),
                    question_count=int(payload.get("question_count", 3)),
                )
                self._json({"ok": True, **result})
                return
            if parsed.path == "/api/session/begin":
                result = self.service.begin_quiz(str(payload.get("session_id", "")))
                self._json(result)
                return
            if parsed.path == "/api/session/hint":
                result = self.service.hint(str(payload.get("session_id", "")))
                self._json(result)
                return
            if parsed.path == "/api/session/answer":
                result = self.service.answer(
                    str(payload.get("session_id", "")),
                    str(payload.get("answer", "")),
                )
                self._json(result)
                return
            if parsed.path == "/api/session/next":
                result = self.service.next_question(
                    str(payload.get("session_id", ""))
                )
                self._json(result)
                return
            if parsed.path == "/api/session/finish":
                result = self.service.finish(str(payload.get("session_id", "")))
                self._json(result)
                return
            self._json({"ok": False, "error": "接口不存在"}, 404)
        except CoachError as exc:
            self._json({"ok": False, "error": str(exc)}, exc.status)
        except (TypeError, ValueError) as exc:
            self._json({"ok": False, "error": f"参数错误：{exc}"}, 400)
        except Exception as exc:
            self._json({"ok": False, "error": f"应用错误：{exc}"}, 500)


def serve(host: str, port: int, service: LearningService, open_browser: bool) -> None:
    handler = type(
        "BoundCoachHandler",
        (CoachRequestHandler,),
        {"service": service},
    )
    server = ThreadingHTTPServer((host, port), handler)
    url = f"http://{host}:{port}"
    print(f"Obsidian 学习教练已启动：{url}")
    print("关闭此窗口即可停止应用。")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Local Obsidian learning coach")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    serve(
        args.host,
        args.port,
        LearningService(),
        open_browser=not args.no_browser,
    )


if __name__ == "__main__":
    main()
