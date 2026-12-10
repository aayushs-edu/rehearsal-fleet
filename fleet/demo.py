"""One-command demo: serves the viewer and streams a live rehearsal to it.

    python -m fleet.demo              # opens http://127.0.0.1:8765 in your browser
    python -m fleet.demo --cli        # same run, printed to the terminal
    python -m fleet.demo --no-browser --port 9000

The forks run live on this machine. The agent's answers replay from agent/cache/
unless RF_LLM is set (see agent/llm.py).
"""
import argparse
import json
import os
import pathlib
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agent import loop
from fleet import commit
from fleet.runner import BASE, DEFAULT_SEED, Fleet, export_world

ROOT = pathlib.Path(__file__).resolve().parent.parent
VIEWER = ROOT / "viewer"
TYPES = {".html": "text/html; charset=utf-8", ".woff2": "font/woff2", ".js": "text/javascript", ".css": "text/css",
         ".svg": "image/svg+xml", ".txt": "text/plain; charset=utf-8"}

FLEET = None
RUN_LOCK = threading.Lock()
PLANS = {}  # round -> plan of the latest run, so any of its worlds can be written out as a file
EXPORTS = ROOT / "tmp" / "worlds"


def world_info():
    w = FLEET.world
    return {"store": str(BASE.relative_to(ROOT)), "bytes": w["bytes"], **w["counts"], "boards": len(w["boards"]),
            "parts": len(w["parts"]), "manufacturers": len(w["manufacturers"]), "distributors": len(w["distributors"]),
            "customers": len(w["customers"]), "procs": FLEET.procs}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/api/world":
            return self._json(world_info())
        if url.path == "/api/run":
            return self._run(urllib.parse.parse_qs(url.query))
        if url.path == "/api/export":
            return self._export(urllib.parse.parse_qs(url.query))
        rel = "index.html" if url.path in ("/", "") else url.path.lstrip("/")
        f = (VIEWER / rel).resolve()
        if VIEWER.resolve() not in f.parents or not f.is_file():
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", TYPES.get(f.suffix, "application/octet-stream"))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(f.read_bytes())

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _run(self, q):
        if not RUN_LOCK.acquire(blocking=False):
            return self._json({"error": "A rehearsal is already running."}, 409)
        try:
            n = max(10, min(int(q.get("n", ["200"])[0]), 1000))
            pace = max(0.0, min(float(q.get("pace", ["1.4"])[0]), 5.0))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            if commit.COMPANY.exists():
                commit.COMPANY.unlink()  # every demo starts from the committed base world
            self._send({"type": "start", "n": n, "world": world_info()})
            t0, forks, fork_seconds = time.perf_counter(), 0, 0.0
            PLANS.clear()
            for ev in loop.run(FLEET, n=n, pace=pace):
                if ev["type"] == "plan":
                    PLANS[ev["round"]] = ev["plan"]
                if ev["type"] == "fork":
                    forks += 1
                elif ev["type"] == "rehearsal":
                    fork_seconds += ev["seconds"]
                self._send(ev)
            self._send({"type": "end", "forks": forks, "fork_seconds": round(fork_seconds, 2),
                        "total_seconds": round(time.perf_counter() - t0, 1), "procs": FLEET.procs})
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser closed the page mid-run
        except Exception as e:
            traceback.print_exc()
            try:
                self._send({"type": "error", "message": f"{type(e).__name__}: {e}"})
            except OSError:
                pass
        finally:
            RUN_LOCK.release()

    def _export(self, q):
        try:
            rnd, wid = int(q.get("round", [""])[0]), int(q.get("id", [""])[0])
        except ValueError:
            return self._json({"error": "round and id must be numbers"}, 400)
        if rnd not in PLANS or not 0 <= wid < 1000:
            return self._json({"error": "No such world in the latest run."}, 404)
        EXPORTS.mkdir(parents=True, exist_ok=True)
        out = EXPORTS / f"round{rnd}_world{wid:03d}.rl"
        r = export_world(PLANS[rnd], wid, out, seed=DEFAULT_SEED, world=FLEET.world)
        return self._json({"file": str(out.relative_to(ROOT)), "ok": r["ok"], "events": r["events"]})

    def _send(self, ev):
        self.wfile.write(b"data: " + json.dumps(ev, default=str).encode() + b"\n\n")
        self.wfile.flush()


def main():
    global FLEET
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--cli", action="store_true", help="print the run to the terminal instead of serving the viewer")
    ap.add_argument("--procs", type=int, default=None, help="worker processes (default: up to 12)")
    args = ap.parse_args()
    if args.cli:
        sys.argv = sys.argv[:1]
        return loop.main()
    print("Starting the fleet (spawning worker processes)...", flush=True)
    FLEET = Fleet(procs=args.procs)
    FLEET.run(loop.plans.empty_plan(), n=FLEET.procs)  # warm every worker before the first rehearsal
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Rehearsal Fleet is running at {url}  ({FLEET.procs} worker processes, world {BASE.relative_to(ROOT)})")
    print("Press Ctrl+C to stop.", flush=True)
    if not args.no_browser and not os.environ.get("RF_NO_BROWSER"):
        threading.Timer(0.6, webbrowser.open, args=(url,)).start()
    interrupted = False
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        interrupted = True
    finally:
        server.server_close()
        FLEET.close(terminate=interrupted)


if __name__ == "__main__":
    main()
