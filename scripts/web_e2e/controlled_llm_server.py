"""Run the real Web stack against an explicitly controlled local LLM service.

Only the model's HTTP response is synthetic: empty array, then valid species.
This exercises real completion parsing, job failure, browser feedback and retry.
The user's LM Studio service is never contacted or changed.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    calls: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/v1/models":
                self.reply({"data": [{"id": "e2e-controlled-llm"}]})
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path != "/v1/completions":
                self.send_error(404)
                return
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            text = "[]" if len(calls) % 2 == 0 else json.dumps([
                {"ion": "C+", "mz": 999, "reason": "Controlled retry fixture"},
                {"ion": "Si+", "mz": 28, "reason": "Controlled retry fixture"},
            ])
            calls.append({"request": request, "response_text": text,
                          "provenance": "controlled-HTTP-LLM-service; not a real model"})
            (output / "controlled-llm-http.json").write_text(json.dumps(calls, indent=2) + "\n")
            self.reply({"choices": [{"text": text}]})

    model_server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    model_thread = threading.Thread(target=model_server.serve_forever, daemon=True)
    model_thread.start()
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("NUMBA_DISABLE_JIT", "1")
    os.environ["TOF_SIMS_LLM_MODEL"] = "e2e-controlled-llm"
    import uvicorn

    from tof_sims_studio.server import llm
    from tof_sims_studio.server.app import create_app

    controlled_config = llm.LlmConfig(
        base_url=f"http://127.0.0.1:{model_server.server_port}/v1", model="e2e-controlled-llm"
    )
    llm.default_config = lambda: controlled_config
    web_socket = socket.socket()
    web_socket.bind(("127.0.0.1", 0))
    port = web_socket.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(), log_level="warning"))
    web_thread = threading.Thread(target=lambda: server.run(sockets=[web_socket]), daemon=True)
    web_thread.start()
    try:
        deadline = time.monotonic() + 30
        while not server.started and web_thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not server.started:
            raise RuntimeError("Controlled Web server did not start")
        result = subprocess.run(
            ["node", str(ROOT / "scripts/web_e2e/run.mjs"), "--base-url", f"http://127.0.0.1:{port}",
             "--cases", "llm_failure", "--output-dir", str(output), "--timeout", "60000"],
            cwd=ROOT, check=False,
        )
        return result.returncode
    finally:
        server.should_exit = True
        web_thread.join(timeout=10)
        model_server.shutdown()
        model_server.server_close()
        model_thread.join(timeout=5)
        web_socket.close()


if __name__ == "__main__":
    raise SystemExit(main())
