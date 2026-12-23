"""Local-only preview server with in-memory insights storage and mock GitHub OAuth.

Run locally to preview the converter and /admin-panel without Upstash or a GitHub OAuth app:
    python local_preview.py
    python local_preview.py --as-stranger   # Verify non-owner GitHub ID gets 404

Never deployed to Vercel (excluded in .vercelignore).
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import Fernet

import insights
import owner_auth
from api.convert import handler


class MemoryRedis:
    """Minimal in-memory emulator for the Redis commands used by insights & owner_auth."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._strings: dict[str, tuple[str, float | None]] = {}
        self._hashes: dict[str, dict[str, int]] = {}
        self._lists: dict[str, list[str]] = {}

    def _prune(self, key: str) -> None:
        entry = self._strings.get(key)
        if entry is not None and entry[1] is not None and time.monotonic() >= entry[1]:
            del self._strings[key]

    def execute(self, cmd: str, *args):
        op = cmd.upper()
        with self._lock:
            if op == "GET":
                key = str(args[0])
                self._prune(key)
                entry = self._strings.get(key)
                return entry[0] if entry is not None else None
            if op == "GETDEL":
                key = str(args[0])
                self._prune(key)
                entry = self._strings.pop(key, None)
                return entry[0] if entry is not None else None
            if op == "SET":
                key, value = str(args[0]), str(args[1])
                expiry = None
                nx = False
                i = 2
                while i < len(args):
                    token = str(args[i]).upper()
                    if token == "EX":
                        expiry = time.monotonic() + float(args[i + 1])
                        i += 2
                    elif token == "NX":
                        nx = True
                        i += 1
                    else:
                        i += 1
                self._prune(key)
                if nx and key in self._strings:
                    return None
                self._strings[key] = (value, expiry)
                return "OK"
            if op == "DEL":
                removed = 0
                for raw in args:
                    key = str(raw)
                    if key in self._strings:
                        del self._strings[key]
                        removed += 1
                return removed
            if op == "EXISTS":
                key = str(args[0])
                self._prune(key)
                return 1 if key in self._strings else 0
            if op == "TTL":
                key = str(args[0])
                self._prune(key)
                entry = self._strings.get(key)
                if entry is None:
                    return -2
                if entry[1] is None:
                    return -1
                return max(0, int(entry[1] - time.monotonic()))
            if op == "HMGET":
                table = self._hashes.get(str(args[0]), {})
                return [str(table[f]) if f in table else None for f in args[1:]]
            if op == "LRANGE":
                items = self._lists.get(str(args[0]), [])
                start, stop = int(args[1]), int(args[2])
                return items[start : (None if stop < 0 else stop + 1)]
            if op == "EVAL":
                script = str(args[0])
                if "HINCRBY" in script:
                    # insights.COUNT
                    hash_key, day = str(args[2]), str(args[3])
                    table = self._hashes.setdefault(hash_key, {})
                    table[day] = table.get(day, 0) + 1
                    table["total"] = table.get("total", 0) + 1
                    return 1
                if "LPUSH" in script:
                    # insights.FEEDBACK
                    list_key, row = str(args[2]), str(args[3])
                    items = self._lists.setdefault(list_key, [])
                    items.insert(0, row)
                    del items[500:]
                    return 1
                if "HDEL" in script:
                    # insights.CLEAR_DAY
                    day = str(args[4])
                    for hash_key in (str(args[2]), str(args[3])):
                        table = self._hashes.get(hash_key)
                        if table and day in table:
                            removed = int(table.pop(day, 0))
                            if removed > 0:
                                table["total"] = max(0, int(table.get("total", 0)) - removed)
                    return 1
                if "INCR" in script:
                    # owner_auth.LIMIT
                    key = str(args[2])
                    self._prune(key)
                    entry = self._strings.get(key)
                    if entry is None:
                        self._strings[key] = ("1", time.monotonic() + 600)
                        return 1
                    count = int(entry[0]) + 1
                    self._strings[key] = (str(count), entry[1])
                    return count
            raise NotImplementedError(f"Unsupported mock Redis command: {cmd}")

    def seed(self, fernet_key: str) -> None:
        today = datetime.now(timezone.utc).date()
        d1 = (today - timedelta(days=1)).isoformat()
        d2 = (today - timedelta(days=2)).isoformat()
        d4 = (today - timedelta(days=4)).isoformat()
        self._hashes["art:visits"] = {today.isoformat(): 7, d1: 14, d2: 9, d4: 5, "total": 42}
        self._hashes["art:images"] = {today.isoformat(): 4, d1: 8, d2: 5, d4: 2, "total": 19}
        cipher = Fernet(fernet_key.encode())
        samples = [
            {
                "date": datetime.now(timezone.utc).isoformat(),
                "rating": 5,
                "text": "Local preview sample feedback — convert an image on the main page and rate it to see it appear here live.",
            },
            {
                "date": (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat(),
                "rating": 4,
                "text": "",
            },
        ]
        self._lists["art:inbox"] = [cipher.encrypt(json.dumps(s).encode()).decode() for s in samples]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run local preview with simulated GitHub OAuth & Redis.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--path", default="admin-panel", help="Owner path slug (default: admin-panel)")
    parser.add_argument("--as-stranger", action="store_true", help="Simulate signing in as a non-owner GitHub ID")
    args = parser.parse_args()

    base = f"http://{args.host}:{args.port}"
    fernet_key = Fernet.generate_key().decode()
    os.environ["OWNER_PATH"] = args.path
    os.environ["OWNER_GITHUB_CLIENT_ID"] = "local-preview-client"
    os.environ["OWNER_GITHUB_CLIENT_SECRET"] = "local-preview-secret"
    os.environ["IP_HASH_KEY"] = secrets.token_hex(32)
    os.environ["FEEDBACK_KEYS"] = fernet_key
    os.environ["UPSTASH_REDIS_REST_URL"] = "local-preview"
    os.environ["VERCEL"] = "0"

    store = MemoryRedis()
    store.seed(fernet_key)
    simulated_id = 999999999 if args.as_stranger else owner_auth.OWNER_ID

    allowed_hosts = {f"{args.host}:{args.port}"}
    if args.host in ("127.0.0.1", "localhost"):
        allowed_hosts = {f"127.0.0.1:{args.port}", f"localhost:{args.port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}
    current_origin = threading.local()

    def request_origin(request=None) -> str:
        if request is not None:
            host = request.headers.get("Host", "")
            if host in allowed_hosts:
                current_origin.value = f"http://{host}"
        return getattr(current_origin, "value", base)

    class MockGitHubOAuth(BaseHTTPRequestHandler):
        def do_GET(self):
            qs = parse_qs(urlsplit(self.path).query)
            state = qs.get("state", [""])[0]
            redirect_uri = qs.get("redirect_uri", [f"{base}/api/convert"])[0]
            parsed_cb = urlsplit(redirect_uri)
            if f"{parsed_cb.scheme}://{parsed_cb.netloc}" not in allowed_origins:
                redirect_uri = f"{base}/api/convert"
            self.send_response(302)
            self.send_header("Location", f"{redirect_uri}?code=local-preview-code&state={state}")
            self.end_headers()

        def log_message(self, *fmt):
            pass

    oauth_server = ThreadingHTTPServer(("127.0.0.1", 0), MockGitHubOAuth)
    threading.Thread(target=oauth_server.serve_forever, daemon=True).start()
    oauth_url = f"http://127.0.0.1:{oauth_server.server_port}/authorize"

    real_begin = owner_auth.begin

    def preview_begin(request):
        request_origin(request)
        status, payload = real_begin(request)
        if status == 200:
            query = urlsplit(payload["url"]).query
            payload = {"url": f"{oauth_url}?{query}"}
        return status, payload

    def preview_valid_host(request):
        if request.headers.get("Host", "") in allowed_hosts:
            request_origin(request)
            return True
        return False

    owner_auth.origin = lambda: request_origin()
    owner_auth.valid_host = preview_valid_host
    owner_auth.command = store.execute
    owner_auth.begin = preview_begin
    owner_auth.github_id = lambda code, verifier: simulated_id
    insights.command = store.execute

    server = ThreadingHTTPServer((args.host, args.port), handler)
    mode = "non-owner (expects 404)" if args.as_stranger else f"owner GitHub ID {owner_auth.OWNER_ID}"
    print(f"Local preview listening on {base} (and http://localhost:{args.port})", flush=True)
    print(f"Admin panel URL: http://localhost:{args.port}/{args.path.lstrip('/')} (simulated {mode})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        oauth_server.shutdown()


if __name__ == "__main__":
    main()
