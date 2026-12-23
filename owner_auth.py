"""Owner-only GitHub OAuth with PKCE. No GitHub token goes to the browser or Redis."""
import base64
import hashlib
import hmac
import os
import re
import secrets
from http.cookies import SimpleCookie
from urllib.parse import urlencode, urlsplit

import requests

from insights_store import command, secret

OWNER_ID = 150487691  # Numeric owner of parm2006/terraria-pixel-converter
ORIGIN = "https://terraria-pixel-art-converter.vercel.app"
SESSION = "__Host-art-session"
FLOW = "__Host-art-flow"
DEVICE = "__Host-art-exclude"
SESSION_SECONDS = 600
DEVICE_SECONDS = 365 * 86400
LIMIT = """
local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('EXPIRE', KEYS[1], 600) end
return n
"""


def origin():
    value = os.getenv("OWNER_ORIGIN", ORIGIN)
    parsed = urlsplit(value)
    if not parsed.hostname or parsed.scheme != "https" or value != "https://" + parsed.netloc:
        raise ValueError
    return value


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def read_cookie(request, name):
    cookie = SimpleCookie()
    try:
        cookie.load(request.headers.get("Cookie", ""))
    except Exception:
        return ""
    value = cookie[name].value if name in cookie else ""
    return value if re.fullmatch("[0-9a-f]{64}", value) else ""


def set_cookie(request, name, value, seconds):
    # Only the OAuth handshake must survive a top-level redirect back from GitHub.
    policy = "Lax" if name == FLOW else "Strict"
    request.response_cookies.append(
        f"{name}={value}; Path=/; Max-Age={seconds}; HttpOnly; Secure; SameSite={policy}"
    )


def begin(request):
    client = os.environ["OWNER_GITHUB_CLIENT_ID"]
    if not client or not os.environ["OWNER_GITHUB_CLIENT_SECRET"]:
        raise ValueError
    if command("EVAL", LIMIT, 1, "art:auth-limit") > 30:
        return 429, {}
    nonce = secrets.token_hex(32)
    state = secrets.token_hex(32)
    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    command("SET", "art:flow:" + digest(nonce + state), verifier, "EX", 300)
    set_cookie(request, FLOW, nonce, 300)
    query = urlencode({
        "client_id": client, "redirect_uri": origin() + "/api/convert",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        "scope": "", "allow_signup": "false", "prompt": "select_account",
    })
    return 200, {"url": "https://github.com/login/oauth/authorize?" + query}


def github_id(code, verifier):
    response = requests.post(
        "https://github.com/login/oauth/access_token",
        data={"client_id": os.environ["OWNER_GITHUB_CLIENT_ID"],
              "client_secret": os.environ["OWNER_GITHUB_CLIENT_SECRET"],
              "code": code, "code_verifier": verifier, "redirect_uri": origin() + "/api/convert"},
        headers={"Accept": "application/json"}, timeout=6, allow_redirects=False,
    )
    response.raise_for_status()
    grant = response.json()
    if grant.get("scope") or not grant.get("access_token"):
        raise ValueError
    user = requests.get(
        "https://api.github.com/user", timeout=6, allow_redirects=False,
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": "Bearer " + grant["access_token"]},
    )
    user.raise_for_status()
    return user.json()["id"]


def session_address(token):
    mac = hmac.digest(secret("IP_HASH_KEY"), b"owner-session:" + token.encode(), "sha256")
    return "art:session:" + mac.hex()


def finish(request, params):
    if request.headers.get("Host") != urlsplit(origin()).netloc:
        return False
    nonce = read_cookie(request, FLOW)
    state = params.get("state", [""])[0]
    code = params.get("code", [""])[0]
    if not nonce or not re.fullmatch("[0-9a-f]{64}", state) or not 1 <= len(code) <= 512:
        return False
    verifier = command("GETDEL", "art:flow:" + digest(nonce + state))
    if not verifier:
        return False
    set_cookie(request, FLOW, "", 0)
    if github_id(code, verifier) != OWNER_ID:
        return False
    return new_session(request)


def new_session(request):
    # Separate random values: a public-facing route and an HttpOnly credential.
    token = secrets.token_hex(32)
    route = "/" + secrets.token_hex(24)
    command("SET", session_address(token), f"{OWNER_ID}:{route}", "EX", SESSION_SECONDS)
    set_cookie(request, SESSION, token, SESSION_SECONDS)
    return route


def session_key(request):
    token = read_cookie(request, SESSION)
    return session_address(token) if token else None


def private_path():
    raw = os.environ.get("OWNER_PATH", "admin-panel")
    value = raw.strip().lstrip("/")
    return "/" + value if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value) else None


def valid_host(request):
    return request.headers.get("Host") == urlsplit(origin()).netloc


def active_route(request):
    key = session_key(request)
    if not key:
        return None
    value = command("GET", key)
    if not value or not re.fullmatch(rf"{OWNER_ID}:/[0-9a-f]{{48}}", value):
        return None
    return value.split(":", 1)[1]


def excluded(request):
    token = read_cookie(request, DEVICE)
    return bool(token and command("EXISTS", "art:exclude:" + digest(token)))


def private_action(request, action, dashboard, data=None, clear_day=None):
    # Anonymous requests match the behavior of unknown actions.
    if not private_path() or not valid_host(request) or not active_route(request):
        return 404, {}
    if request.headers.get("Origin") != origin():
        return 403, {}
    if action == "logout":
        set_cookie(request, SESSION, "", 0)
        command("DEL", session_key(request))
        return 200, {}
    if action == "owner":
        result = dashboard()
        result["excluded"] = excluded(request)
        result["seconds"] = max(0, command("TTL", session_key(request)))
        return 200, result
    if action == "clear_day":
        day = (data or {}).get("day", "")
        if not clear_day or not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            return 400, {}
        try:
            clear_day(day)
        except ValueError:
            return 400, {}
        return 200, {}
    if action == "exclude":
        if not excluded(request):
            token = secrets.token_hex(32)
            command("SET", "art:exclude:" + digest(token), "1", "EX", DEVICE_SECONDS)
            set_cookie(request, DEVICE, token, DEVICE_SECONDS)
    elif action == "revoke":
        token = read_cookie(request, DEVICE)
        if token:
            command("DEL", "art:exclude:" + digest(token))
        set_cookie(request, DEVICE, "", 0)
    else:
        return 404, {}
    return 200, {}
