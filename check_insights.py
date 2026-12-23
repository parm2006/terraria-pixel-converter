"""Optional end-to-end test. Simulates GitHub and Redis. Never sends credentials."""
import base64
import hashlib
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import owner_auth

from cryptography.fernet import Fernet
import fakeredis
import requests
from playwright.sync_api import sync_playwright

from api.convert import handler


def check(redis, base, github):
    def post(action, cookie="", **data):
        return requests.post(base + "/api/convert?insights=" + action, json=data, timeout=5,
                             headers={"Origin": base, "Cookie": cookie})

    entry = base + owner_auth.private_path()
    for path in ("/", "/index.html", "/app.js", "/styles.css", "/robots.txt", "/sitemap.xml"):
        public = requests.get(base + path)
        assert public.ok
        for private in ("#owner", "ownerDialog", "dashboard", "Exclude this PC", "Sign in with GitHub",
                        "insights=owner", "insights=login", owner_auth.private_path()):
            assert private.lower() not in public.text.lower(), (path, private)
    for path in ("/admin", "/owner", "/dashboard", "/owner_view.py", "/" + "b"*48):
        assert requests.get(base + path).status_code == 404
    with patch.dict(os.environ, OWNER_PATH=""):
        assert requests.get(entry).status_code == 404
    assert post("owner").status_code == 404
    assert post("login").status_code == 404
    assert post("feedback", comment=" ").status_code == 400
    assert post("feedback", comment="a" * 1001).status_code == 400
    assert post("visit").ok and post("visit").ok
    assert redis.hget("art:visits", "total") == "1"
    key, = redis.keys("art:visits:*")
    assert 580 <= redis.ttl(key) <= 600
    redis.expire(key, 0)
    assert post("visit").ok
    assert redis.hget("art:visits", "total") == "2"
    assert post("feedback", comment="private feedback example").ok
    assert "private feedback example" not in redis.lindex("art:inbox", 0)
    assert all("127.0.0.1" not in key for key in redis.keys("*"))
    with patch.dict(os.environ, VERCEL="1"):
        assert post("visit").status_code == 503  # no trusted header
        assert requests.post(base + "/api/convert?insights=visit", json={},
                             headers={"x-vercel-forwarded-for": "127.0.0.1",
                                      "x-forwarded-for": "192.0.2.1"}).ok
        assert redis.hget("art:visits", "total") == "2"
    assert post("feedback", comment="again").status_code == 429
    url = base + "/api/convert"
    headers = {"Content-Type": "image/png", "Idempotency-Key": "12345678-1234-4321-a123-123456789abc"}
    for _ in range(2):
        response = requests.post(url, headers=headers, data=Path("site/dist/favicon-192x192.png").read_bytes())
        assert response.ok, response.text[:150]
    assert requests.post(url, headers={"Content-Type": "image/png"}, data=b"invalid").status_code == 400
    owner = url + "?insights=owner"
    assert requests.post(owner, json={}, headers={"Origin": "https://evil.invalid"}).status_code == 404
    assert post("exclude").status_code == 404
    assert post("owner", owner_auth.SESSION + "=" + "0"*64).status_code == 404

    def check_locked(link, cookie=""):
        response = requests.get(link, headers={"Cookie":cookie}, allow_redirects=False)
        missing = requests.get(base + "/not-a-real-page")
        assert response.status_code == missing.status_code == 404
        assert response.content == missing.content and not response.cookies
        assert "Location" not in response.headers

    def login(identity):
        start = requests.get(entry, allow_redirects=False)
        assert start.status_code == 303
        assert start.headers["Referrer-Policy"] == "no-referrer"
        assert owner_auth.private_path() not in start.headers["Location"]
        params = parse_qs(urlsplit(start.headers["Location"]).query)
        assert params["code_challenge_method"] == ["S256"]
        assert "scope" not in params
        flow = start.headers["Set-Cookie"].split(";")[0]
        def callback(state, cookie):
            return requests.get(url, params={"state": state, "code": "local-test"},
                                headers={"Cookie": cookie}, allow_redirects=False)
        state = params["state"][0]
        assert callback(state, "").status_code == 404
        assert callback("f"*64, flow).status_code == 404
        github.get.return_value.json.return_value = {"id": identity}
        response = callback(state, flow)
        assert callback(state, flow).status_code == 404
        verifier = github.post.call_args.kwargs["data"]["code_verifier"]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        assert params["code_challenge"] == [challenge]
        if identity != owner_auth.OWNER_ID:
            assert response.status_code == 404
            assert owner_auth.SESSION not in response.cookies
            return
        assert response.ok and "Exclude this PC" in response.text
        assert "no-store" in response.headers["Cache-Control"]
        assert "noindex" in response.headers["X-Robots-Tag"]
        route = re.search(r'history.replaceState\(null, "", "(/[0-9a-f]{48})"\)', response.text)[1]
        assert owner_auth.private_path() not in response.text
        return owner_auth.SESSION + "=" + response.cookies[owner_auth.SESSION], base + route

    login(123)
    cookie, link = login(owner_auth.OWNER_ID)
    check_locked(link)
    assert requests.get(link, headers={"Cookie":cookie}).ok
    response = post("owner", cookie)
    assert "no-store" in response.headers["Cache-Control"]
    data = response.json()
    assert data["images"]["total"] == 1 and data["visits"]["total"] == 2
    assert data["comments"][0]["text"] == "private feedback example"
    assert requests.post(owner, json={}, headers={"Cookie": cookie, "Origin": "https://evil.invalid"}).status_code == 403
    device = post("exclude", cookie).headers["Set-Cookie"].split(";")[0]
    check_locked(link, device)
    both = cookie + "; " + device
    assert post("owner", both).json()["excluded"]
    assert post("exclude", both).ok and len(redis.keys("art:exclude:*")) == 1
    assert post("revoke", both).ok
    assert not post("owner", both).json()["excluded"]
    assert post("logout", cookie).ok
    check_locked(link, cookie)
    old_link = link
    assert post("owner", cookie).status_code == 404
    cookie, link = login(owner_auth.OWNER_ID)
    assert link != old_link
    check_locked(old_link, cookie)
    redis.expire(redis.keys("art:session:*")[0], 0)
    check_locked(link, cookie)
    assert post("owner", cookie).status_code == 404
    print("HTTP checks passed")
    if os.getenv("HTTP_ONLY"):
        return
    redis.flushdb()
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        page = browser.new_page(viewport={"width": 360, "height": 780})
        page.set_default_timeout(12000)
        page.on("pageerror", lambda error: print(error))
        with page.expect_response("**/*insights=visit") as visit:
            page.goto(base)
        assert visit.value.ok
        assert post("visit").ok
        assert redis.hget("art:visits", "total") == "1"
        key, = redis.keys("art:visits:*")
        assert 580 <= redis.ttl(key) <= 600
        redis.expire(key, 0)  # simulate passing the ten-minute boundary
        assert post("visit").ok
        assert redis.hget("art:visits", "total") == "2"

        page.set_input_files("#fileInput", "site/dist/favicon-192x192.png")
        with page.expect_response("**/api/convert?remove_background*") as conversion:
            page.click("#convertButton")
        assert conversion.value.ok, conversion.value.text()[:150]
        req = conversion.value.request
        headers = {"Content-Type": "image/png", "Idempotency-Key": req.headers["idempotency-key"]}
        assert requests.post(req.url, headers=headers, data=Path("site/dist/favicon-192x192.png").read_bytes()).ok
        assert requests.post(req.url, headers={"Content-Type": "image/png"}, data=b"bad").status_code == 400
        assert redis.hget("art:images", "total") == "1"

        page.click('[data-dialog="feedbackDialog"]')
        message = "<b>Mobile suggestion</b>"
        page.fill("#comment", message)
        page.click("#feedbackForm button")
        page.get_by_text("Thanks!", exact=False).wait_for()
        assert post("feedback", comment="duplicate").status_code == 429
        page.keyboard.press("Escape")
        page.goto(base + "/#owner")
        assert page.locator("#ownerDialog, #report, #login").count() == 0
        # Redirect chains cannot be reliably intercepted by page.route.
        # Use a second loopback site to exercise real cross-site cookie behavior.
        class Provider(BaseHTTPRequestHandler):
            def do_GET(self):
                state = parse_qs(urlsplit(self.path).query)["state"][0]
                self.send_response(302)
                self.send_header("Location", url + "?code=test&state=" + state)
                self.end_headers()

            def log_message(self, *args):
                pass

        def sign_in(tab):
            begin = owner_auth.begin
            with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as provider:
                threading.Thread(target=provider.serve_forever, daemon=True).start()
                def start(request):
                    status, payload = begin(request)
                    query = urlsplit(payload["url"]).query
                    return status, {"url": f"http://localhost:{provider.server_port}/?{query}"}

                try:
                    with patch("owner_auth.begin", start):
                        tab.goto(entry)
                        tab.wait_for_selector("#report")
                finally:
                    provider.shutdown()

        def enroll(tab):
            assert tab.url != entry
            visitor = browser.new_page()
            assert visitor.goto(tab.url).status == 404
            assert visitor.locator("body").inner_text() == '{"error":"Not found"}'
            visitor.close()
            tab.reload()
            tab.wait_for_selector("#report")
            tab.get_by_role("button", name="Exclude this PC").click()
            tab.get_by_text("This PC is excluded").wait_for()
            with tab.expect_response("**/*insights=logout"):
                tab.click("#logout")
            tab.wait_for_url(base + "/")
            cookies = {c["name"]: c for c in tab.context.cookies()}
            marker = cookies[owner_auth.DEVICE]
            assert marker["secure"] and marker["httpOnly"] and marker["sameSite"] == "Strict"
            assert owner_auth.SESSION not in cookies
            assert post("owner", owner_auth.DEVICE + "=" + marker["value"]).status_code == 404

        sign_in(page)
        page.get_by_text(message).wait_for()
        assert not page.locator("#inbox b").count()
        page.select_option("#period", "0")
        assert page.inner_text("#visits") == "2" and page.inner_text("#images") == "1"
        enroll(page)
        second = browser.new_page()
        second.set_default_timeout(12000)
        sign_in(second)
        enroll(second)
        assert len(redis.keys("art:exclude:*")) == 2
        redis.delete(*redis.keys("art:visits:*"))
        for tab in (page, second):
            with tab.expect_response("**/*insights=visit") as visit:
                tab.reload()
            assert visit.value.ok
            tab.set_input_files("#fileInput", "site/dist/favicon-192x192.png")
            with tab.expect_response("**/api/convert?remove_background*") as conversion:
                tab.click("#convertButton")
            assert conversion.value.ok
        assert redis.hget("art:visits", "total") == "2"
        assert redis.hget("art:images", "total") == "1"
        assert post("visit").ok  # anonymous, same IP
        assert redis.hget("art:visits", "total") == "3"
        browser.close()


if __name__ == "__main__":
    redis = fakeredis.FakeRedis(decode_responses=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with (
            patch.dict(os.environ, OWNER_PATH=secrets.token_hex(24), FEEDBACK_KEYS=Fernet.generate_key().decode(),
                       OWNER_GITHUB_CLIENT_ID="mock", OWNER_GITHUB_CLIENT_SECRET="mock",
                       VERCEL="0", IP_HASH_KEY=secrets.token_hex(), UPSTASH_REDIS_REST_URL="local"),
            patch("insights.command", redis.execute_command),
            patch("owner_auth.command", redis.execute_command),
            patch("owner_auth.origin", return_value=base),
            patch("owner_auth.requests") as github,
        ):
            github.post.return_value.json.return_value = {"access_token": "mock", "scope": ""}
            check(redis, base, github)
        print("Private insights checks passed")
    finally:
        server.shutdown()
        server.server_close()
        redis.close()
