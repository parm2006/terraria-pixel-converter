"""Server-side REST storage and purpose-specific IP pseudonyms."""
import hmac
import ipaddress
import os

import requests


def redis_url():
    return os.getenv("UPSTASH_REDIS_REST_URL") or os.getenv("KV_REST_API_URL") or ""


def redis_token():
    return os.getenv("UPSTASH_REDIS_REST_TOKEN") or os.getenv("KV_REST_API_TOKEN") or ""


def command(*args):
    url = redis_url()
    token = redis_token()
    if not url.startswith("https://") or not token:
        raise ValueError
    response = requests.post(
        url, json=args, timeout=(1, 2), allow_redirects=False,
        headers={"Authorization": "Bearer " + token},
    )
    response.raise_for_status()
    return response.json()["result"]


def secret(name):
    value = os.environ[name].encode()
    if len(value) < 32:
        raise ValueError
    return value


def fingerprint(request, purpose):
    raw = (request.headers.get("x-vercel-forwarded-for", "")
           if os.getenv("VERCEL") == "1" else request.client_address[0])
    address = ipaddress.ip_address(raw.split(",", 1)[0].strip())
    return hmac.digest(secret("IP_HASH_KEY"), purpose.encode() + address.packed, "sha256").hex()
