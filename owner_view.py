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
main { max-width:820px; margin:auto; padding:clamp(16px,5vw,44px) }
header, .row { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap }
h1,h2,strong { color:#e2b85d; line-height:1.2; margin:.6em 0 }
h1 { font-size:1.65rem } h2 { font-size:1.2rem }
button,select { padding:10px 16px; font:inherit; color:inherit; border:1px solid #66855c;
  border-radius:6px; background:#223127; cursor:pointer; min-height:44px }
button:focus-visible,select:focus-visible { outline:3px solid #f8da7c }
#exclude { background:#9ac578; color:#0c130e; font-weight:700 }
.panel { margin:20px 0; padding:18px; background:#162019; border:1px solid #3f573f; border-radius:10px }
p, time { color:#bcc9b3; margin:.5em 0 }
#cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin:16px 0 }
.card { padding:12px 14px; background:#101812; border:1px solid #2f4331; border-radius:8px }
.card strong { display:block; font-size:1.9rem; margin:0 0 4px; overflow-wrap:anywhere }
.card small { color:#9fb296; font-size:.82rem }
.day-table { width:100%; border-collapse:collapse; margin-top:14px; font-size:.92rem }
.day-table th, .day-table td { padding:9px 8px; border-bottom:1px solid #2b3c2d; text-align:left; vertical-align:middle }
.day-table th { color:#9fb296; font-size:.75rem; text-transform:uppercase; letter-spacing:.05em }
.day-table .num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap }
.day-table tr.is-today td { background:#1c291f; font-weight:700 }
.day-table tr.is-quiet { opacity:.55 }
.today-tag { display:inline-block; margin-left:8px; padding:1px 6px; border-radius:4px;
  background:#e2b85d; color:#0c130e; font-size:.7rem; font-weight:800; vertical-align:middle }
.bar-cell { width:30% }
.act-cell { text-align:right; width:74px }
.clear-day { padding:5px 10px; min-height:32px; font-size:.78rem; color:#f39a88; border-color:#704039; background:#261716 }
.clear-day:hover:not(:disabled) { background:#381e1c }
.clear-day:disabled { opacity:.45; cursor:wait }
progress.day-bar { width:100%; height:8px; appearance:none; border:0; border-radius:4px; background:#233225; display:block }
progress.day-bar::-webkit-progress-bar { background:#233225; border-radius:4px }
progress.day-bar::-webkit-progress-value { background:#9ac578; border-radius:4px }
progress.day-bar::-moz-progress-bar { background:#9ac578; border-radius:4px }
progress.day-bar.images-bar::-webkit-progress-value { background:#e2b85d }
progress.day-bar.images-bar::-moz-progress-bar { background:#e2b85d }
.bars { display:grid; gap:4px }
article { padding:14px 0; border-top:1px solid #3f573f }
.comment-meta { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap }
.stars { color:#e2b85d; letter-spacing:1px; font-weight:700 }
article p { white-space:pre-wrap; overflow-wrap:anywhere; color:#f4f0dc }
article p.muted { color:#9fb296; font-style:italic }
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
<div class="row">
  <div><label for="period"><b>Activity by day (UTC)</b></label><p id="todayHint"></p></div>
  <select id="period"><option value="1">Today</option><option value="7" selected>Last 7 days</option>
  <option value="30">Last 30 days</option><option value="0">All time</option></select>
</div>
<div id="cards">
  <div class="card"><strong id="visits"></strong>Visits</div>
  <div class="card"><strong id="images"></strong>Images processed</div>
  <div class="card"><strong id="avgRating">—</strong><small id="ratingCount">Anonymous ratings</small></div>
</div>
<table class="day-table" aria-label="Daily visits and images processed">
  <thead><tr><th>Day (UTC)</th><th class="num">Visits</th><th class="num">Images</th><th class="bar-cell">Activity</th><th class="act-cell"></th></tr></thead>
  <tbody id="dayRows"></tbody>
</table>
<p>Every page load and successful conversion counts immediately. No visitor IP addresses are stored.</p>
</div>
<h2>Private feedback</h2><p>Latest 500 anonymous ratings and comments, newest first</p><div id="inbox"></div>
</section></main>
<script nonce="@NONCE@">
history.replaceState(null, "", "@ENTRY@");
const $ = id => document.getElementById(id);
let timer, generation = 0;
const post = (action, body = {}) => fetch("/api/convert?insights=" + action, {
  method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body),
  redirect:"error", keepalive:action === "logout"
});
function clearPage(message) {
  generation++;
  clearTimeout(timer);
  $("report")?.remove();
  $("status").textContent = message;
}
function formatUtcDay(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString(undefined, {
    weekday:"short", month:"short", day:"numeric", timeZone:"UTC"
  });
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
    timer = setTimeout(() => clearPage("Session expired. Open /admin-panel again."), result.seconds * 1000);

    const allDays = (result.days && result.days.length)
      ? result.days
      : Object.keys(result.visits).filter(k => k !== "total").sort().reverse();
    const todayIso = result.today || allDays[0] || "";
    $("todayHint").textContent = todayIso ? `Today is ${formatUtcDay(todayIso)} (${todayIso} UTC)` : "";

    const rated = result.comments.filter(c => Number.isInteger(c.rating) && c.rating >= 1 && c.rating <= 5);
    if (rated.length) {
      const avg = rated.reduce((sum, c) => sum + c.rating, 0) / rated.length;
      $("avgRating").textContent = `${avg.toFixed(1)} ★`;
      $("ratingCount").textContent = `${rated.length} anonymous rating${rated.length === 1 ? "" : "s"}`;
    } else {
      $("avgRating").textContent = "—";
      $("ratingCount").textContent = "No ratings yet";
    }

    const period = $("period");
    period.onchange = () => {
      const days = Number(period.value);
      const shownDays = days ? allDays.slice(0, days) : allDays;
      for (const key of ["visits", "images"]) {
        const series = result[key];
        const count = days ? shownDays.reduce((n, date) => n + (series[date] || 0), 0) : series.total;
        $(key).textContent = count.toLocaleString();
      }
      const peak = Math.max(1, ...shownDays.map(d => Math.max(result.visits[d] || 0, result.images[d] || 0)));
      const tbody = $("dayRows");
      tbody.replaceChildren();
      for (const date of shownDays) {
        const v = result.visits[date] || 0;
        const img = result.images[date] || 0;
        const tr = document.createElement("tr");
        if (date === todayIso) tr.classList.add("is-today");
        else if (v === 0 && img === 0) tr.classList.add("is-quiet");

        const dayTd = document.createElement("td");
        dayTd.textContent = formatUtcDay(date);
        if (date === todayIso) {
          const tag = document.createElement("span");
          tag.className = "today-tag";
          tag.textContent = "TODAY";
          dayTd.append(tag);
        }

        const visitTd = document.createElement("td");
        visitTd.className = "num";
        visitTd.textContent = v.toLocaleString();

        const imgTd = document.createElement("td");
        imgTd.className = "num";
        imgTd.textContent = img.toLocaleString();

        const barTd = document.createElement("td");
        barTd.className = "bar-cell";
        const bars = document.createElement("div");
        bars.className = "bars";
        const vBar = document.createElement("progress");
        vBar.className = "day-bar";
        vBar.max = peak;
        vBar.value = v;
        vBar.title = `${v} visits`;
        const iBar = document.createElement("progress");
        iBar.className = "day-bar images-bar";
        iBar.max = peak;
        iBar.value = img;
        iBar.title = `${img} images`;
        bars.append(vBar, iBar);
        barTd.append(bars);

        const actTd = document.createElement("td");
        actTd.className = "act-cell";
        if (v > 0 || img > 0) {
          const clearBtn = document.createElement("button");
          clearBtn.type = "button";
          clearBtn.className = "clear-day";
          clearBtn.textContent = "Clear";
          clearBtn.setAttribute("aria-label", `Clear metrics for ${date}`);
          clearBtn.onclick = async () => {
            if (!confirm(`Clear ${v} visit(s) and ${img} image(s) for ${formatUtcDay(date)} (${date})? This also subtracts them from All time.`)) return;
            clearBtn.disabled = true;
            try {
              const update = await post("clear_day", { day: date });
              if (!update.ok) throw new Error();
              if (generation === current) await load();
            } catch {
              if (generation === current) {
                status.textContent = "Could not clear that day. Reload to check.";
                clearBtn.disabled = false;
              }
            }
          };
          actTd.append(clearBtn);
        }

        tr.append(dayTd, visitTd, imgTd, barTd, actTd);
        tbody.append(tr);
      }
    };
    period.onchange();

    $("inbox").textContent = result.comments.length ? "" : "No feedback yet.";
    for (const comment of result.comments) {
      const item = document.createElement("article");
      const meta = document.createElement("div");
      meta.className = "comment-meta";
      const date = document.createElement("time");
      date.textContent = new Date(comment.date).toLocaleString();
      meta.append(date);
      if (Number.isInteger(comment.rating) && comment.rating >= 1 && comment.rating <= 5) {
        const stars = document.createElement("span");
        stars.className = "stars";
        stars.textContent = "★".repeat(comment.rating) + "☆".repeat(5 - comment.rating) + ` (${comment.rating}/5)`;
        meta.append(stars);
      }
      const text = document.createElement("p");
      if (comment.text) {
        text.textContent = comment.text;
      } else {
        text.className = "muted";
        text.textContent = "Rating only (no written comment)";
      }
      item.append(meta, text);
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
