"""Private dashboard. Never place the template or its scripts in public assets."""
import secrets


def serve(request, entry):
    nonce = secrets.token_urlsafe(24)
    # entry has already been restricted to a slash and 48 lowercase hex digits.
    body = PAGE.replace("@NONCE@", nonce).replace("@ENTRY@", entry).encode()
    request.send_response(200)
    request._private_headers()
    request.send_header("Content-Type", "text/html; charset=utf-8")
    request.send_header("Content-Length", str(len(body)))
    request.send_header("X-Robots-Tag", "noindex, nofollow, noarchive")
    request.send_header("X-Content-Type-Options", "nosniff")
    request.send_header("X-Frame-Options", "DENY")
    request.send_header("Content-Security-Policy",
                        "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
                        "form-action 'none'; connect-src 'self'; "
                        f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'")
    request.end_headers()
    request.wfile.write(body)


PAGE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Converter activity</title>
<style nonce="@NONCE@">
* { box-sizing:border-box }
body { color-scheme:dark; margin:0; background:#0c130e; color:#f4f0dc; font:16px/1.5 system-ui,sans-serif }
main { max-width:760px; margin:auto; padding:clamp(16px,5vw,44px) }
header, .row { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap }
h1,h2,strong { color:#e2b85d; line-height:1.2; margin:.6em 0 }
h1 { font-size:1.65rem } h2 { font-size:1.2rem }
button,select { padding:10px 16px; font:inherit; color:inherit; border:1px solid #66855c;
  border-radius:6px; background:#223127; cursor:pointer; min-height:44px }
button:focus-visible,select:focus-visible { outline:3px solid #f8da7c }
#exclude { background:#9ac578; color:#0c130e; font-weight:700 }
.panel { margin:20px 0; padding:18px; background:#162019; border:1px solid #3f573f; border-radius:10px }
p, time { color:#bcc9b3; margin:.5em 0 }
#cards { display:grid; grid-template-columns:1fr 1fr; gap:12px; margin:16px 0 }
strong { display:block; font-size:1.9rem; overflow-wrap:anywhere }
article { padding:14px 0; border-top:1px solid #3f573f }
article p { white-space:pre-wrap; overflow-wrap:anywhere; color:#f4f0dc }
time { font-size:.85rem }
</style></head>
<body><main>
<header><h1>Converter activity</h1><button id="logout">Sign out</button></header>
<p role="status" id="status">Loading…</p>
<section id="report" hidden>
<div class="panel">
<div class="row"><b id="deviceStatus"></b><button id="exclude">Exclude this PC</button></div>
<p>Applies to visits and conversions in this browser for up to a year. Repeat in any other browser you use.</p>
</div>
<div class="panel">
<div class="row"><label for="period">Activity (UTC)</label>
<select id="period"><option value="1">Today</option><option value="7">Last 7 days</option>
<option value="30">Last 30 days</option><option value="0">All time</option></select></div>
<div id="cards"><div><strong id="visits"></strong>Visits</div><div><strong id="images"></strong>Images processed</div></div>
<p>Each IP counts once per ten minutes. Shared or changing addresses affect this estimate.</p>
</div>
<h2>Private feedback</h2><p>Latest 500 comments, newest first</p><div id="inbox"></div>
</section></main>
<script nonce="@NONCE@">
history.replaceState(null, "", "@ENTRY@");
const $ = id => document.getElementById(id);
let timer, generation = 0;
const post = action => fetch("/api/convert?insights=" + action, {
  method:"POST", headers:{"Content-Type":"application/json"}, body:"{}",
  redirect:"error", keepalive:action === "logout"
});
function clearPage(message) {
  generation++;
  clearTimeout(timer);
  $("report")?.remove();
  $("status").textContent = message;
}
$("logout").onclick = async () => {
  clearPage("Signing out…");
  try {
    const response = await post("logout");
    if (!response.ok && response.status !== 404) throw new Error();
    location.replace("/");
  } catch {
    $("status").textContent = "Sign-out could not be confirmed. Try again.";
  }
};
window.addEventListener("pagehide", () => clearPage("Reload to continue."));
async function load() {
  const current = ++generation;
  const status = $("status");
  try {
    const response = await post("owner");
    const result = await response.json();
    if (current !== generation) return;
    if (!response.ok || !result.seconds) throw new Error();
    clearTimeout(timer);
    timer = setTimeout(() => clearPage("Session expired. Open your sign-in bookmark again."), result.seconds * 1000);
    const period = $("period");
    period.onchange = () => {
      const days = Number(period.value);
      for (const key of ["visits", "images"]) {
        const series = result[key];
        const count = days ? Object.keys(series).filter(k => k !== "total").sort().reverse()
          .slice(0, days).reduce((n, date) => n + series[date], 0) : series.total;
        $(key).textContent = count.toLocaleString();
      }
    };
    period.onchange();
    $("inbox").textContent = result.comments.length ? "" : "No comments yet.";
    for (const comment of result.comments) {
      const item = document.createElement("article");
      const date = document.createElement("time");
      date.textContent = new Date(comment.date).toLocaleString();
      const text = document.createElement("p");
      text.textContent = comment.text;
      item.append(date, text);
      $("inbox").append(item);
    }
    $("deviceStatus").textContent = result.excluded ? "This PC is excluded" : "This PC is counted";
    const button = $("exclude");
    button.textContent = result.excluded ? "Count this PC again" : "Exclude this PC";
    button.disabled = false;
    button.onclick = async () => {
      button.disabled = true;
      try {
        const update = await post(result.excluded ? "revoke" : "exclude");
        if (!update.ok) throw new Error();
        if (generation === current) await load();
      } catch {
        if (generation === current) {
          status.textContent = "Change could not be confirmed. Reload to check.";
          button.disabled = false;
        }
      }
    };
    $("report").hidden = false;
    status.textContent = "";
  } catch {
    if (generation === current) clearPage("Access unavailable. Reload to try again.");
  }
}
load();
</script></body></html>"""
