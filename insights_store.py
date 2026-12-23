"""Server-side REST storage and purpose-specific IP pseudonyms."""
import hmac
import ipaddress
import os

import requests


def command(*args):
    url = os.environ["UPSTASH_REDIS_REST_URL"]
    if not url.startswith("https://"):
        raise ValueError
    response = requests.post(
        url, json=args, timeout=(1, 2), allow_redirects=False,
        headers={"Authorization": "Bearer " + os.environ["UPSTASH_REDIS_REST_TOKEN"]},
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
    address = ipaddress.ip_address(raw)
    return hmac.digest(secret("IP_HASH_KEY"), purpose.encode() + address.packed, "sha256").hex()
