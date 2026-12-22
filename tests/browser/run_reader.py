"""Optional Chromium integration test of live updates. No live APIs or user data.

Run from the repository root with Python project dependencies and Playwright
for Node installed. The driver talks to this program over pipes. There are no
extra routes on the HTTP service, even in this test.
"""
from contextlib import ExitStack
from datetime import timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from macro import core, llm, refresh, sources
from server import open_server
from test_investment import ANSWER, fixture, sample_response
from test_briefing import pair


def run():
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {"MACROLICHI_OFFLINE_DEMO": "0"}))
        stack.enter_context(patch.object(sources, "request", side_effect=AssertionError("live source")))
        stack.enter_context(patch.object(sources, "secret", return_value=""))
        stack.enter_context(patch.object(llm, "secret", return_value="test"))
        calls = stack.enter_context(patch.object(llm, "request", return_value=sample_response()))
        service = fixture(stack.enter_context(tempfile.TemporaryDirectory()))
        service.store.upsert_events(pair())
        gate = threading.Event()
        armed = threading.Event()
        revisions = []

        def collect(store, assets, plan, on_status):
            if not gate.wait(15):
                raise ValueError("test fixture timed out")
            armed.clear()
            return [], None, [dict(name="fixture", status="ok", count=1)]

        def snapshot(change="same", **kwargs):
            # Stable event ids, changing report ids. The first article moves
            # down on every revision to catch accidental rank-based jumps.
            r = service.store.report("synthetic-current")
            index = len(revisions) + 1
            r["cutoff"] = (core.dt(r["cutoff"]) + timedelta(minutes=index)).isoformat()
            r["id"] = "revision-" + str(index)
            revisions.append(r["id"])
            article, calendar, conflicted = r["events"]
            calendar["title"] = "第%d期 · 美联储利率决议日程" % index
            if change == "changed":
                article.update(title="特斯拉更新建厂计划", quote="厂房计划有修订。", version="two")
            r["events"] = [calendar, conflicted] if change == "removed" else [calendar, article, conflicted]
            return r

        stack.enter_context(patch.object(refresh, "due", side_effect=lambda *a, **k: ["fixture"] if armed.is_set() else []))
        stack.enter_context(patch.object(refresh, "collect", side_effect=collect))
        stack.enter_context(patch.object(service, "build", side_effect=lambda *a, **k: snapshot()))
        srv = open_server(service, 0)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        stack.callback(srv.server_close)
        stack.callback(thread.join)
        stack.callback(srv.shutdown)
        stack.callback(gate.set)
        driver = Path(__file__).with_name("reader.cjs")
        with subprocess.Popen(["node", str(driver), f"http://127.0.0.1:{srv.server_port}"],
                              cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
            for line in proc.stdout:
                cmd = line.strip()
                if cmd == "arm":
                    gate.clear()
                    service.store.put("auto_refresh", True)
                    armed.set()
                elif cmd == "release":
                    gate.set()
                    service.store.put("auto_refresh", False)
                elif cmd in ("same", "changed", "removed"):
                    service.store.save_report(snapshot(cmd))
                elif cmd == "period":
                    calls.return_value = sample_response(dict(
                        ANSWER, impact="月度组合里，特斯拉的融资成本需要再查。", evidence=["E", "L1", "L2"]))
                elif cmd != "inspect":
                    raise ValueError("Unknown command " + cmd)
                print(json.dumps({"current": service.store.get("current_report_id"), "runs": calls.call_count,
                                  "saved": service.investment.reviews()["total"]}), file=proc.stdin, flush=True)
            return proc.wait()


if __name__ == "__main__":
    sys.exit(run())
