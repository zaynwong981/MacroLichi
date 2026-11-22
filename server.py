#!/usr/bin/env python3
"""Single-user local server. Runtime data and credentials are never static files."""
import argparse
import csv
import io
import json
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from macro.service import Service, markdown
from macro import catalog, housing, housing_archive

ROOT = Path(__file__).resolve().parent
STATIC = {
    "/housing.js": ("housing.js", "text/javascript; charset=utf-8"),
    "/": ("index.html", "text/html; charset=utf-8"),
    "/catalog.js": ("catalog.js", "text/javascript; charset=utf-8"),
    "/ui.js": ("ui.js", "text/javascript; charset=utf-8"),
    "/request.js": ("request.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/display.js": ("display.js", "text/javascript; charset=utf-8"),
    "/logo.png": ("logo.png", "image/png"),
    "/logo-ui.png": ("logo-ui.png", "image/png"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


def handler_for(service, port):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, body, typ="application/json; charset=utf-8", extra=None):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            headers = {
                "Content-Type": typ,
                "Content-Length": str(len(body)),
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
            }
            headers.update(extra or {})
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def allowed(self, write=False):
            hosts = {"127.0.0.1:" + str(port), "localhost:" + str(port)}
            if self.headers.get("Host") not in hosts:
                return False
            origin = self.headers.get("Origin")
            if origin and origin not in {"http://" + h for h in hosts}:
                return False
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                return False
            return not write or secrets.compare_digest(
                self.headers.get("X-Macro-Token", ""), token
            )

        def do_GET(self):
            try:
                self.read_route()
            except (BrokenPipeError, ConnectionResetError):
                pass  # The browser left; do not retry a response on a closed socket.
            except Exception:
                self.send(500, {"error": "本地服务暂时不可用，请稍后重试；已保存资料保留"})

        def read_route(self):
            if not self.allowed():
                return self.send(403, {"error": "仅允许本机同源访问"})
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if url.path in STATIC:
                name, typ = STATIC[url.path]
                return self.send(200, (ROOT / "web" / name).read_bytes(), typ)
            if url.path in ["/api/catalog", "/api/catalog/records", "/api/catalog/event"]:
                try:
                    if url.path == "/api/catalog":
                        data = catalog.overview(service.store)
                    elif url.path.endswith("/event"):
                        data = catalog.event(service.store, q.get("id", [""])[0])
                    else:
                        data = catalog.records(service.store, q.get("kind", ["events"])[0], q.get("source", [""])[0], q.get("q", [""])[0], int(q.get("page", ["1"])[0]))
                    return self.send(200, data)
                except (ValueError, TypeError):
                    return self.send(400, {"error":"查询参数无效或记录不存在"})
            if url.path == "/api/job":
                return self.send(200, dict(service.job))
            if url.path == '/api/housing':
                try:
                    return self.send(200,service.housing_overview(q.get('city',['深圳'])[0],q.get('market',['second'])[0],q.get('area',['all'])[0]))
                except (ValueError,TypeError):
                    return self.send(400,{'error':'城市或住宅类型、面积档无效'})
            if url.path == '/api/housing/archive':
                try:
                    return self.send(200,housing_archive.overview(service.store,q.get('city',['深圳'])[0],q.get('market',['second'])[0]))
                except (ValueError,TypeError):
                    return self.send(400,{'error':'城市或住宅类型无效'})
            if url.path == "/api/state":
                return self.send(200, dict(service.state(), csrf=token))
            if url.path == "/api/calendar":
                try:
                    return self.send(
                        200,
                        service.calendar(
                            q.get("report_id", [None])[0],
                            q.get("start", [""])[0],
                            q.get("end", [""])[0],
                        ),
                    )
                except (ValueError, TypeError):
                    return self.send(
                        400, {"error": "请提供有效报告与不超过 43 天的日期范围"}
                    )
            if url.path in ["/api/report", "/api/export"]:
                r = service.store.report(q.get("id", [None])[0])
                if not r:
                    return self.send(404, {"error": "报告不存在"})
                if url.path == "/api/export":
                    return self.send(
                        200,
                        markdown(r).encode(),
                        "text/markdown; charset=utf-8",
                        {
                            "Content-Disposition": 'attachment; filename="macro-weekly-'
                            + r["id"]
                            + '.md"'
                        },
                    )
                return self.send(200, service.display_report(r))
            if url.path == "/api/versions":
                return self.send(
                    200, service.store.events().get(q.get("id", [""])[0], [])
                )
            if url.path == "/api/example":
                name = (
                    "import-events.json"
                    if q.get("type", ["events"])[0] == "events"
                    else "import-prices.csv"
                )
                return self.send(
                    200,
                    (ROOT / "examples" / name).read_bytes(),
                    "text/plain; charset=utf-8",
                    {"Content-Disposition": 'attachment; filename="' + name + '"'},
                )
            return self.send(404, {"error": "路径不存在"})

        def do_POST(self):
            if not self.allowed(True):
                return self.send(403, {"error": "页面已过期或请求来源无效，请刷新页面"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 2_000_000:
                    raise ValueError("请求需小于 2 MB")
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("仅接受 JSON 请求")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("请求必须为对象")
                route = urlparse(self.path).path
                if route == "/api/generate":
                    result = service.start(body)
                elif route == '/api/housing/profile':
                    result = service.save_housing(body)
                elif route == '/api/housing/scenario':
                    result = housing.mortgage(body)
                elif route == '/api/housing/collect':
                    result = service.collect_housing(body)
                elif route == "/api/profile":
                    result = service.save_profile(body)
                elif route == "/api/settings":
                    result = service.save_settings(body)
                elif route == "/api/watch":
                    result = service.watch(body)
                elif route == "/api/feedback":
                    result = service.feedback(body)
                elif route == "/api/import":
                    if isinstance(body.get("csv"), str):
                        rows = list(csv.DictReader(io.StringIO(body["csv"])))
                        for row in rows:
                            for k, v in list(row.items()):
                                if v == "":
                                    row[k] = None
                                elif k in [
                                    "close",
                                    "actual",
                                    "amount",
                                    "rate",
                                    "maturity",
                                ]:
                                    row[k] = float(v)
                                elif k in [
                                    "factors",
                                    "forecast",
                                    "conflicting_sources",
                                ]:
                                    row[k] = json.loads(v)
                        body["rows"] = rows
                    result = service.import_data(body)
                else:
                    return self.send(404, {"error": "路径不存在"})
                self.send(200, result)
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                self.send(400, {"error": str(e)[:300]})
            except Exception:
                self.send(500, {"error": "本地服务异常；已保存的报告不受影响"})

    return Handler


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--workspace", type=Path, default=ROOT,
                    help="Isolated runtime root; its data/ directory holds the database")
    ap.add_argument("--demo", action="store_true", help="Offline synthetic demo; requires a separate --workspace")
    args = ap.parse_args()
    if args.demo:
        if args.workspace.resolve() == ROOT:
            ap.error('--demo 必须指定独立 --workspace，不能使用个人主库')
        os.environ['MACROLICHI_OFFLINE_DEMO'] = '1'
        from macro.demo import prepare
        try:
            prepare(args.workspace)
        except ValueError as exc:
            ap.error(str(exc))
    service = Service(args.workspace.resolve())
    server = ThreadingHTTPServer(
        ("127.0.0.1", args.port), handler_for(service, args.port)
    )
    print("MacroLichi: http://127.0.0.1:" + str(args.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    main()
