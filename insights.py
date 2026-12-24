"""Private counters and anonymous feedback. No visitor IPs or image metadata enter this module."""
import json
import os
import re
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet, MultiFernet

import owner_auth
from insights_store import command, redis_url


# Increment daily UTC counter and all-time total atomically.
COUNT = """
redis.call('HINCRBY', KEYS[1], ARGV[1], 1)
redis.call('HINCRBY', KEYS[1], 'total', 1)
return 1
"""
FEEDBACK = """
redis.call('LPUSH', KEYS[1], ARGV[1])
redis.call('LTRIM', KEYS[1], 0, 499)
return 1
"""
CLEAR_DAY = """
for _, key in ipairs(KEYS) do
    local n = tonumber(redis.call('HGET', key, ARGV[1]) or '0')
    redis.call('HDEL', key, ARGV[1])
    if n > 0 then
        local total = tonumber(redis.call('HGET', key, 'total') or '0')
        local next_total = math.max(0, total - n)
        redis.call('HSET', key, 'total', next_total)
    end
end
return 1
"""


def clear_day(day):
    datetime.strptime(day, "%Y-%m-%d")
    command("EVAL", CLEAR_DAY, 2, "art:visits", "art:images", day)


def count(metric):
    day = datetime.now(timezone.utc).date().isoformat()
    command("EVAL", COUNT, 1, f"art:{metric}", day)


def converted(request):
    if not redis_url():
        return
    for _ in range(2):
        try:
            if not owner_auth.excluded(request):
                count("images")
            return
        except Exception:
            # Never turn a successful conversion into an error on a storage outage.
            continue


def feedback_cipher():
    # First key encrypts new feedback. Older keys can remain available during rotation.
    return MultiFernet([Fernet(key.strip()) for key in os.environ["FEEDBACK_KEYS"].split(",")])


def dashboard():
    today = datetime.now(timezone.utc).date()
    days = [(today - timedelta(days=i)).isoformat() for i in range(30)]
    fields = ["total"] + days
    result = {"today": today.isoformat(), "days": days}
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
        if action in ("owner", "logout", "exclude", "revoke", "clear_day"):
            return owner_auth.private_action(request, action, dashboard, data=data, clear_day=clear_day)
        if action == "visit":
            if not owner_auth.excluded(request):
                count("visits")
            return 200, {}
        if action == "converted":
            if not owner_auth.excluded(request):
                count("images")
            return 200, {}
        if action != "feedback":
            return 404, {}
        raw_rating = data.get("rating")
        rating = None
        if raw_rating is not None:
            if isinstance(raw_rating, bool) or not isinstance(raw_rating, int) or not 1 <= raw_rating <= 5:
                return 400, {}
            rating = raw_rating
        raw_comment = data.get("comment", "")
        if raw_comment is None:
            raw_comment = ""
        if (not isinstance(raw_comment, str) or len(raw_comment) > 1000
                or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", raw_comment)):
            return 400, {}
        comment = raw_comment.strip()
        if rating is None and not comment:
            return 400, {}
        content = {"date": datetime.now(timezone.utc).isoformat(), "text": comment}
        if rating is not None:
            content["rating"] = rating
        row = feedback_cipher().encrypt(json.dumps(content, ensure_ascii=False).encode()).decode()
        command("EVAL", FEEDBACK, 1, "art:inbox", row)
        return 200, {}
    except Exception:
        return 503, {}
