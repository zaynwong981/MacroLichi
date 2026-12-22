"""Start a temporary, synthetic local service for the data-source browser tests."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from macro import broadcast, channels, core, llm, official, refresh, sources
from macro.service import Service
from server import open_server
from test_broadcast import save, TITLE, BODY
from test_official import AT, sample


def run():
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {"MACROLICHI_OFFLINE_DEMO":"0","MACROLICHI_FREE_SOURCES":"1"}))
        stack.enter_context(patch.object(sources, "secret", return_value=""))
        stack.enter_context(patch.object(core, "now", return_value=AT.isoformat()))
        stack.enter_context(patch.object(llm, "secret", return_value=""))
        blocked = stack.enter_context(patch.object(llm,"request",side_effect=AssertionError("model call")))
        calls = stack.enter_context(patch.object(sources,"request",side_effect=sample))
        service = Service(stack.enter_context(tempfile.TemporaryDirectory()))
        service.save_settings({"auto_refresh":False})
        store = service.store
        service.save_sources({k:k in (official.FED,official.BLS) for k in channels.OPTIONS})
        checks,_,_ = refresh.collect(store, [], [official.FED,official.BLS])
        service.remember_snapshot("source_status",checks,core.now())
        data = store.path.parent
        save(data,"20260908",[["20260908",TITLE,BODY]],"2026-09-09T01:00:00+08:00")
        broadcast.build(data)
        service.build(core.now(),False)
        service.save_sources({k:k not in channels.US_OPT_IN for k in channels.OPTIONS})
        calls.reset_mock()
        srv = open_server(service, 0)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        stack.callback(srv.server_close)
        stack.callback(thread.join)
        stack.callback(srv.shutdown)
        status=subprocess.call(["node", str(Path(__file__).with_name("sources.cjs")),
                                f"http://127.0.0.1:{srv.server_port}"], cwd=ROOT)
        calls.assert_not_called()
        blocked.assert_not_called()
        if not status:
            assert not any(channels.preferences(store).values())
            assert broadcast.inventory(data)["articles"] == 1
        return status


if __name__ == "__main__":
    sys.exit(run())
