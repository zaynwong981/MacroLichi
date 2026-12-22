"""Exercise the public PC workflows against a new, disposable synthetic database."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from macro import demo, llm, sources
from macro.service import Service
from server import open_server


def run():
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {"MACROLICHI_OFFLINE_DEMO": "1"}))
        forbidden = [stack.enter_context(patch.object(obj, attr, side_effect=AssertionError(attr)))
                     for obj in (llm, sources) for attr in ("secret", "request")]
        root = stack.enter_context(tempfile.TemporaryDirectory())
        demo.prepare(root)
        service = Service(root)
        server = stack.enter_context(open_server(service, 0))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        stack.callback(worker.join)
        stack.callback(server.shutdown)
        script = Path(__file__).with_name("demo.cjs")
        result = subprocess.run(["node", str(script), f"http://127.0.0.1:{server.server_port}"], cwd=ROOT)
        for mock in forbidden:
            mock.assert_not_called()
        return result.returncode


if __name__ == "__main__":
    sys.exit(run())
