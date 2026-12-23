"""Private counters and feedback. Only scalar metadata enters this module."""
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet, MultiFernet

import owner_auth
from insights_store import command, fingerprint


# Reserve and increment together, even across concurrent function instances.
COUNT = """
if redis.call('SET', KEYS[1], '1', 'EX', ARGV[1], 'NX') then
    redis.call('HINCRBY', KEYS[2], ARGV[2], 1)
    redis.call('HINCRBY', KEYS[2], 'total', 1)
end
return 1
"""
FEEDBACK = """
if not redis.call('SET', KEYS[1], '1', 'EX', 600, 'NX') then return 0 end
redis.call('LPUSH', KEYS[2], ARGV[1])
redis.call('LTRIM', KEYS[2], 0, 499)
return 1
"""


def count(metric, identity, ttl):
    day = datetime.now(timezone.utc).date().isoformat()
    command("EVAL", COUNT, 2, f"art:{metric}:{identity}", f"art:{metric}", ttl, day)


def converted(request):
    event_id = request.headers.get("Idempotency-Key", "")
    if not os.getenv("UPSTASH_REDIS_REST_URL"):
        return
    identity = (event_id.lower() if re.fullmatch(r"[0-9a-fA-F-]{36}", event_id)
                else uuid.uuid4().hex)
    for _ in range(2):
        try:
            if not owner_auth.excluded(request):
                count("images", identity, 86400)
            return
        except Exception:
            # Never turn a successful conversion into an error on a storage outage.
            continue


def feedback_cipher():
    # First key encrypts new feedback. Older keys can remain available during rotation.
    return MultiFernet([Fernet(key.strip()) for key in os.environ["FEEDBACK_KEYS"].split(",")])


def dashboard():
    today = datetime.now(timezone.utc).date()
    fields = ["total"] + [(today - timedelta(days=i)).isoformat() for i in range(30)]
    result = {}
    for metric in ("visits", "images"):
        values = command("HMGET", "art:" + metric, *fields)
        result[metric] = dict(zip(fields, map(lambda n: int(n or 0), values)))
    cipher = feedback_cipher()
    result["comments"] = [
        json.loads(cipher.decrypt(row.encode())) for row in command("LRANGE", "art:inbox", 0, 499)
    ]
    return result


def handle(request, action):
    if request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
        return 403, {}
    if request.headers.get("Content-Type") != "application/json":
        return 415, {}
    try:
        size = int(request.headers.get("Content-Length", "0"))
        if not 0 < size <= 6144:
            return 413, {}
        data = json.loads(request.rfile.read(size).decode())
        if not isinstance(data, dict):
            return 400, {}
    except (ValueError, RecursionError):
        return 400, {}
    try:
        if action in ("owner", "logout", "exclude", "revoke"):
            return owner_auth.private_action(request, action, dashboard)
        if action == "visit":
            if not owner_auth.excluded(request):
                count("visits", fingerprint(request, action), 600)
            return 200, {}
        if action != "feedback":
            return 404, {}
        comment = data.get("comment")
        if (not isinstance(comment, str) or not comment.strip() or len(comment) > 1000
                or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", comment)):
            return 400, {}
        content = {"date": datetime.now(timezone.utc).isoformat(), "text": comment.strip()}
        row = feedback_cipher().encrypt(json.dumps(content, ensure_ascii=False).encode()).decode()
        accepted = command("EVAL", FEEDBACK, 2, "art:limit:" + fingerprint(request, action),
                           "art:inbox", row)
        return (200 if accepted else 429), {}
    except Exception:
        return 503, {}
