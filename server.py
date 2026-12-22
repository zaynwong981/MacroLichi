#!/usr/bin/env python3
"""Single-user local server. Runtime data and credentials are never static files."""
import argparse
import csv
import errno
import io
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import time
import traceback
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from macro.service import Service, markdown
from macro.investment import ReportChanged
from macro import article_layout, catalog, core, corpus, housing, housing_archive, reading

ROOT = Path(__file__).resolve().parent
DEFAULT_PORTS = (8768, 8769, 8770, 8771, 8772, 8773, 8774, 8765, 8766, 8767)
STATIC = {
    "/housing.js": ("housing.js", "text/javascript; charset=utf-8"),
    "/": ("index.html", "text/html; charset=utf-8"),
    "/catalog.js": ("catalog.js", "text/javascript; charset=utf-8"),
    "/ui.js": ("ui.js", "text/javascript; charset=utf-8"),
    "/request.js": ("request.js", "text/javascript; charset=utf-8"),
    "/reader.js": ("reader.js", "text/javascript; charset=utf-8"),
    "/guide.html": ("guide.html", "text/html; charset=utf-8"),
    "/guide.js": ("guide.js", "text/javascript; charset=utf-8"),
    "/guide.css": ("guide.css", "text/css; charset=utf-8"),
    "/ranking-data.js": ("ranking-data.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/workbench.css": ("workbench.css", "text/css; charset=utf-8"),
    "/official.js": ("official.js", "text/javascript; charset=utf-8"),
    "/briefing.js": ("briefing.js", "text/javascript; charset=utf-8"),
    "/article.js": ("article.js", "text/javascript; charset=utf-8"),
    "/article.css": ("article.css", "text/css; charset=utf-8"),
    "/investment.js": ("investment.js", "text/javascript; charset=utf-8"),
    "/investment.css": ("investment.css", "text/css; charset=utf-8"),
    "/display.js": ("display.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


# Optional private artwork is never required by a clean installation.
PORTRAITS = {"portraits-" + sheet + ".webp" for sheet in "abc"}


def has_portraits():
    return all((ROOT / "web" / name).is_file() and not (ROOT / "web" / name).is_symlink()
               for name in PORTRAITS | {"local-portraits.css"})


class LocalServer(ThreadingHTTPServer):
    # Repeated desktop reloads can enqueue more than the default five sockets
    # before the serving thread accepts the parallel script and image requests.
    request_queue_size = 64


def log_failure(error):
    # Keep diagnostic locations on the local console, never payloads, query strings or keys.
    frames = traceback.extract_tb(error.__traceback__)
    locations = " > ".join(f"{Path(f.filename).name}:{f.lineno}" for f in frames[-5:])
    print(f"MacroLichi {type(error).__name__} {locations}", file=sys.stderr, flush=True)


def handler_for(service, port):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        timeout = 30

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
            except Exception as exc:
                log_failure(exc)
                self.send(500, {"error": "本地服务暂时不可用，请稍后重试；已保存资料保留"})

        def read_route(self):
            if not self.allowed():
                return self.send(403, {"error": "仅允许本机同源访问"})
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if url.path == "/local-portraits.css":
                css = (ROOT / "web" / "local-portraits.css").read_bytes() if has_portraits() else b"/* Method icons */"
                return self.send(200, css, "text/css; charset=utf-8")
            if url.path[1:] in PORTRAITS and has_portraits():
                return self.send(200, (ROOT / "web" / url.path[1:]).read_bytes(), "image/webp")
            if url.path in STATIC:
                name, typ = STATIC[url.path]
                return self.send(200, (ROOT / "web" / name).read_bytes(), typ)
            if url.path == "/api/article-layout":
                try:
                    return self.send(200, article_layout.for_report(service, q))
                except (ValueError, KeyError, TypeError, OverflowError):
                    return self.send(400, {"error": "未找到对应版本，请回到当期材料。"})
            if url.path in ("/api/catalog/corpus", "/api/catalog/article"):
                try:
                    key = q.get("source", [""])[0]
                    data = service.store.path.parent
                    if url.path.endswith("/article"):
                        identifier = q.get("id", [""])[0]
                        item = reading.detail(data, key, identifier, original=q.get("original") == ["1"])
                        if q.get("layout") == ["1"] and "content" in item and not item.get("cleaned_only"):
                            item["layout"] = article_layout.catalog_article(service.store, key, identifier, item)
                        return self.send(200, item)
                    return self.send(200, reading.browse(data, key, q.get("day", [""])[0],
                                     q.get("q", [""])[0], int(q.get("page", ["1"])[0])))
                except corpus.ArchiveError:
                    return self.send(409, {"error": "正文校验未通过，请检查本机源本与索引。"})
                except (ValueError, TypeError, OverflowError, sqlite3.DatabaseError):
                    return self.send(400, {"error": "请选择有效来源和日期，或检查语料索引"})
            if url.path in ["/api/catalog", "/api/catalog/records", "/api/catalog/event"]:
                try:
                    if url.path == "/api/catalog":
                        data = catalog.overview(service.store)
                    elif url.path.endswith("/event"):
                        data = catalog.event(service.store, q.get("id", [""])[0])
                        if q.get("layout") == ["1"]:
                            data["layout"] = article_layout.catalog_event(service.store, data)
                    else:
                        data = catalog.records(service.store, q.get("kind", ["events"])[0], q.get("source", [""])[0], q.get("q", [""])[0], int(q.get("page", ["1"])[0]))
                    return self.send(200, data)
                except (ValueError, TypeError):
                    return self.send(400, {"error":"查询参数无效或记录不存在"})
            if url.path == "/api/job":
                return self.send(200, dict(service.job))
            if url.path == "/api/current":
                # A different tab may have finished a refresh. Do not load article
                # bodies or run a source check just to compare report identifiers.
                return self.send(200, {"report_id": service.store.get("current_report_id"),
                                       "auto_refresh": service.store.get("auto_refresh", True)
                                       and not bool(service.store.get("demo_mode")),
                                       "job": dict(service.job)})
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
            if url.path in ("/api/investment/context", "/api/investment/reviews", "/api/investment/period"):
                try:
                    if url.path.endswith("/period"):
                        data = {k: q.get(k, [""])[0] for k in ("report_id", "period", "anchor")}
                        return self.send(200, service.investment.period_context(data))
                    if url.path.endswith("/reviews"):
                        page = int(q.get("page", ["1"])[0])
                        return self.send(200, service.investment.reviews(page))
                    data = {k: q.get(k, [""])[0] for k in ("report_id", "event_id", "day")}
                    return self.send(200, service.investment.context(data))
                except ReportChanged as exc:
                    return self.send(400, {"error": str(exc), "code": "report_changed"})
                except (ValueError, TypeError, OverflowError) as exc:
                    return self.send(400, {"error": str(exc)[:120] if isinstance(exc, ValueError)
                                           else "无法读取本次研究上下文。"})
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
                    200, service.store.events(event_id=q.get("id", [""])[0]).get(q.get("id", [""])[0], [])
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
                if route == "/api/refresh":
                    automatic = body.get("automatic", False)
                    if type(automatic) is not bool:
                        raise ValueError("检查方式无效")
                    result = service.start(dict(automatic=automatic, force=not automatic, use_llm=False))
                elif route == "/api/generate":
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
                elif route == "/api/sources":
                    result = service.save_sources(body)
                elif route == "/api/watch":
                    result = service.watch(body)
                elif route == "/api/investment":
                    result = service.investment.generate(body)
                elif route == "/api/investment/save":
                    result = service.investment.save(body)
                elif route == "/api/investment/review":
                    result = service.investment.update(body)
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
            except ReportChanged as exc:
                self.send(400, {"error": str(exc), "code": "report_changed"})
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                self.send(400, {"error": str(e)[:300]})
            except Exception as exc:
                log_failure(exc)
                self.send(500, {"error": "本地服务异常；已保存的报告不受影响"})

    return Handler


def open_server(service, port=None):
    """Use the next loopback port only for default launches. Explicit ports are strict."""
    ports = DEFAULT_PORTS if port is None else (port,)
    for candidate in ports:
        try:
            server = LocalServer(("127.0.0.1", candidate), handler_for(service, candidate))
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE or port is not None:
                raise
        else:
            if candidate == 0:
                server.RequestHandlerClass = handler_for(service, server.server_port)
            return server
    raise OSError(errno.EADDRINUSE, "本机默认端口均已占用")


@contextmanager
def desktop_session(root, port):
    """Finder can open the same command twice. Only its owner publishes a port.

    Use a kernel lock in this workspace rather than trusting a leftover port
    number, scanning other apps or opening an unrelated service on 8768.
    Explicit CLI ports remain independent and strict.
    """
    if port is not None or os.name != "posix":
        yield None, None
        return
    import fcntl
    data = root / "data"
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (data / ".workbench").open("a+", encoding="utf-8") as marker:
        for _ in range(80):
            try:
                fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                marker.seek(0)
                info = marker.read(128).split()
                if len(info) in (2, 3) and info[0] in {str(p) for p in DEFAULT_PORTS}:
                    if info[1] != core.VERSION:
                        raise ValueError("另一个终端仍在运行旧版本。请在原终端按 Ctrl+C 后再启动。")
                    if (info[2:] == ["free"]) != (os.environ.get("MACROLICHI_FREE_SOURCES") == "1"):
                        raise ValueError("当前工作区的数据模式不同。请先停止原服务，再用所需模式启动。")
                    yield None, int(info[0])
                    return
                time.sleep(.1)
            else:
                marker.truncate(0)
                try:
                    yield marker, None
                finally:
                    marker.truncate(0)
                return
        raise ValueError("工作台仍在启动，请稍后重新打开。")


def announce(port, launch, running=False):
    address = f"http://127.0.0.1:{port}/"
    status = "已在运行，沿用原窗口" if running else "已启动"
    print(f"荔观 MacroLichi v{core.VERSION}  {status}\n{address}", flush=True)
    if not running:
        print("使用期间请保留此终端。按 Ctrl+C 停止工作台。", flush=True)
    if launch:
        try:
            opened = (subprocess.run(["/usr/bin/open", address], check=False).returncode == 0
                      if sys.platform == "darwin" else webbrowser.open(address))
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            print("未能自动打开浏览器，请点击或复制上方地址。", flush=True)


def serve(root, port, launch):
    with desktop_session(root, port) as (marker, running):
        if running:
            announce(running, launch, running=True)
            return
        service = Service(root)
        if service.store.get("demo_mode"):
            # Reopening an existing demo without --demo must remain offline, too.
            os.environ["MACROLICHI_OFFLINE_DEMO"] = "1"
        with open_server(service, port) as server:
            if marker is not None:
                mode = " free" if os.environ.get("MACROLICHI_FREE_SOURCES") == "1" else ""
                marker.write(f"{server.server_port} {core.VERSION}{mode}\n")
                marker.flush()
            announce(server.server_port, launch)
            server.serve_forever()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, help="default: 8768, then other loopback ports in 8765–8774")
    ap.add_argument("--open-browser", dest="launch", action="store_true", help="Open the actual local URL")
    ap.add_argument("--no-browser", dest="launch", action="store_false", help="Print the URL only")
    ap.set_defaults(launch=False)
    ap.add_argument("--workspace", type=Path, default=ROOT,
                    help="Isolated runtime root; its data/ directory holds the database")
    ap.add_argument("--demo", action="store_true", help="Offline synthetic demo; requires a separate --workspace")
    ap.add_argument("--free-sources", action="store_true",
                    help="Disable Tushare network access, leaving local archives and model preferences intact")
    args = ap.parse_args()
    if args.free_sources:
        os.environ["MACROLICHI_FREE_SOURCES"] = "1"
    if args.port is not None and not 0 <= args.port <= 65535:
        ap.error("端口应为 0 到 65535 的整数")
    if args.demo:
        if args.workspace.resolve() == ROOT:
            ap.error('--demo 必须指定独立 --workspace，不能使用个人主库')
        os.environ['MACROLICHI_OFFLINE_DEMO'] = '1'
        from macro.demo import prepare
        try:
            prepare(args.workspace)
        except ValueError as exc:
            ap.error(str(exc))
    try:
        serve(args.workspace.resolve(), args.port, args.launch)
    except KeyboardInterrupt:
        return
    except ValueError as exc:
        ap.error(str(exc))
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        ap.error("端口已占用。可不传 --port 自动选择端口，或用 --port 0 分配临时端口。")


if __name__ == "__main__":
    main()
