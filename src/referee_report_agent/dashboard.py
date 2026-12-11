"""A private web page showing what happened to each gamesheet, the log, and what needs fixing.

    python -m referee_report_agent.dashboard

Served on this computer only and read-only. It runs apart from the bot so that it can say when the bot is down.
"""

import contextlib
import sys
import threading
import webbrowser
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from html import escape
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

from pydantic import ValidationError

from .activity import ActivityStore, Status
from .connections import Result, check_all, last_result, record, services
from .diagnosis import PROBLEMS, Issue, Severity, bot_running, gmail_check, open_issues
from .mailer import GmailSender
from .settings import Settings, get_settings

HOST = "127.0.0.1"
BUTTON_HEADER = "X-Dashboard-Button"
PORTS = range(8791, 8800)  # the first free one is used
APP_HEADER = "X-Referee-Dashboard"  # tells our own dashboard from another program on the same port

STATUS_LABELS = {
    Status.RECEIVED: ("…", "Receiving", "busy"),
    Status.READING: ("…", "Reading", "busy"),
    Status.READ: ("✓", "Read", "good"),
    Status.SAVED: ("!", "Saved, not read", "warning"),
    Status.REFUSED: ("!", "File refused", "warning"),
    Status.FAILED: ("✕", "Failed", "critical"),
}

CSS = """
:root { color-scheme: light dark; --page: #f6f6f5; --card: #fff; --ink: #191919; --ink2: #666; --line: #e7e7e7;
  --good: #0aac23; --warning: #fbb315; --critical: #dc3c3d; --busy: #8a8a8a; }
@media (prefers-color-scheme: dark) { :root { --page: #101010; --card: #191919; --ink: #efefef; --ink2: #9c9c9c;
  --line: #303030; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--ink); font: 15px/1.5 system-ui, "Segoe UI", sans-serif; }
main { max-width: 1080px; margin: 0 auto; padding: 24px 16px 64px; }
header { display: flex; flex-wrap: wrap; gap: 4px 16px; align-items: baseline; justify-content: space-between; }
h1 { font-size: 22px; margin: 0; } h2 { font-size: 16px; margin: 32px 0 8px; }
.muted { color: var(--ink2); } small, .small { font-size: 13px; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 8px; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-top: 16px; }
.tile { padding: 12px 16px; } .tile b { display: block; font-size: 22px; font-weight: 600; }
.tile .badge { white-space: normal; font-size: 18px; } .checked { display: block; font-weight: 400; }
.issue { padding: 12px 16px; margin-bottom: 8px; border-left: 4px solid var(--c); }
.issue p { margin: 4px 0 0; overflow-wrap: anywhere; }
.good { --c: var(--good); } .warning { --c: var(--warning); } .critical { --c: var(--critical); }
.busy { --c: var(--busy); }
.badge { display: inline-flex; gap: 6px; align-items: center; white-space: nowrap; font-weight: 600; }
.badge i { width: 18px; height: 18px; border-radius: 50%; background: var(--c); color: #fff; font: 700 12px/18px
  system-ui; text-align: center; } .badge.warning i { color: #0b0b0b; }
.scroll { overflow-x: auto; } table { width: 100%; border-collapse: collapse; }
th, td { text-align: left; vertical-align: top; padding: 10px 12px; border-bottom: 1px solid var(--line); }
th { font-size: 13px; color: var(--ink2); font-weight: 500; } tr:last-child td { border-bottom: 0; }
td:first-child, td.nowrap { white-space: nowrap; } summary { cursor: pointer; }
.empty { padding: 16px; }
.section { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; margin: 32px 0 8px; }
.section h2 { margin: 0; }
.button { font: inherit; font-size: 14px; font-weight: 600; padding: 6px 14px; border-radius: 6px; cursor: pointer;
  color: var(--ink); background: var(--card); border: 1px solid var(--ink2); }
.button:hover { background: var(--line); } .button:disabled { cursor: progress; opacity: .7; }
.log { max-height: 480px; overflow: auto; font: 13px/1.5 ui-monospace, Consolas, monospace; padding: 8px 0; }
.log > * { padding: 2px 16px; } .log pre { margin: 4px 0 8px; white-space: pre-wrap; overflow-wrap: anywhere; }
.log .ERROR b, .log .CRITICAL b { color: var(--critical); } .log .WARNING { font-weight: 600; }
"""

# Refreshes the page content in place, keeping opened details and the log's scroll position.
JS = """
let busy = false;

async function refresh() {
  const note = document.getElementById("offline");
  try {
    const text = await (await fetch("/")).text();
    const next = new DOMParser().parseFromString(text, "text/html").querySelector("main");
    const main = document.querySelector("main");
    const scroll = main.querySelector(".log")?.scrollTop ?? 0;
    for (const d of main.querySelectorAll("details[open]")) {
      const same = next.querySelector("#" + d.id);
      if (same) same.open = true;
    }
    main.replaceWith(next);
    const log = next.querySelector(".log");
    if (log) log.scrollTop = scroll;
  } catch { if (note) note.hidden = false; }
}

setInterval(() => {
  if (!busy && !document.hidden && !String(getSelection())) refresh();
}, 5000);

document.addEventListener("click", async (event) => {
  const button = event.target.closest("#check");
  if (!button || busy) return;
  busy = true;
  button.disabled = true;
  button.textContent = "Checking…";
  document.getElementById("check-note").textContent = "This takes up to 15 seconds.";
  try {
    const answer = await fetch("/check", { method: "POST", headers: { "X-Dashboard-Button": "1" } });
    if (!answer.ok) throw new Error();
  } catch {
    alert("The check did not run. Is the dashboard window still open?");
  }
  busy = false;
  await refresh();
});
"""


def render(store: ActivityStore, settings: Settings | ValidationError, at: datetime | None = None) -> str:
    at = at or datetime.now(UTC)
    sheets = store.submissions()
    body = "".join(
        [
            f"<header><h1>Referee Report Bot</h1><span class='muted small'>Updated {_time(at.isoformat())}, "
            "refreshes every 5 seconds</span></header>"
            "<p id='offline' class='issue card critical' hidden>The dashboard has stopped, so this page is out of "
            "date. Start it again from the desktop.</p>",
            _tiles(sheets, bot_running(store, at), gmail_check(store), at),
            "<h2>What needs fixing</h2>",
            _issues(open_issues(store, settings, at)),
            _connections(store, settings, at),
            "<h2>Gamesheets received</h2>",
            _sheets(sheets),
            "<h2>Log</h2>",
            _log(store.logs()),
        ]
    )
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'><title>Referee Report Bot</title>"
        "<link rel='stylesheet' href='/style.css'><script src='/app.js' defer></script></head>"
        f"<body><main>{body}</main></body></html>"
    )


def _ago(when: datetime, at: datetime) -> str:
    minutes = max(0, int((at - when).total_seconds() // 60))
    return "just now" if minutes == 0 else f"{minutes} min ago" if minutes < 120 else _time(when.isoformat())


def _check_badge(check: Result | None) -> str:
    if check is None:
        return _badge("…", "Not checked yet", "busy")
    if check.ok:
        return _badge("✓", "Connected", "good")
    if check.result in ("no_gmail", "no_token", "no_gemini_key"):
        return _badge("!", "Not set up", "warning")
    return _badge("✕", "Problem", "critical")


def _gmail_badge(check: Result | None, at: datetime) -> str:
    if check is None:
        return _check_badge(None)
    badge = _check_badge(check).replace("Not set up", "Not connected")
    return f"{badge}<span class='muted small checked'>checked {_ago(check.at, at)}</span>"


def _connections(store: ActivityStore, settings: Settings | ValidationError, at: datetime) -> str:
    head = (
        "<div class='section'><h2>Connections</h2><button id='check' class='button' type='button'>"
        "Check connections</button><span id='check-note' class='muted small' role='status'></span></div>"
    )
    if not isinstance(settings, Settings):
        return head + "<div class='card empty muted'>Fix the settings in .env first (see above).</div>"
    rows = []
    for service in services(settings):
        check = last_result(store, service.key)
        if check and not check.ok:
            problem = PROBLEMS.get(check.result)
            what = escape(problem.title if problem else check.result)
            what += f"<br><span class='muted small'>{escape(check.detail)}</span>" if check.detail else ""
        else:
            what = escape(check.detail) if check else ""
        when = _ago(check.at, at) if check else ""
        rows.append(
            f"<tr><td>{escape(service.label)}</td><td>{_check_badge(check)}</td><td>{what}</td>"
            f"<td class='nowrap muted small'>{when}</td></tr>"
        )
    table = (
        "<div class='card scroll'><table><thead><tr><th>Service</th><th>Status</th><th>Details</th><th>Checked</th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
        "<p class='muted small'>Checks send no messages and read no sheets. Gmail is also checked every 10 minutes.</p>"
    )
    return head + table


def _tiles(sheets: list[dict], running: bool, gmail: Result | None, at: datetime) -> str:
    bot = _badge("✓", "Running", "good") if running else _badge("✕", "Stopped", "critical")
    read = sum(s["status"] == Status.READ for s in sheets)
    not_read = sum(s["status"] in (Status.FAILED, Status.REFUSED, Status.SAVED) for s in sheets)
    cost = sum(s["cost_usd"] or 0 for s in sheets)
    tiles = [
        ("Bot", bot),
        ("Gmail", _gmail_badge(gmail, at)),
        ("Sheets received", len(sheets)),
        ("Read", read),
        ("Not read", not_read),
    ]
    tiles.append(("Gemini cost", f"US${cost:.2f}" if cost == 0 or cost >= 0.01 else "under US$0.01"))
    cells = "".join(f"<div class='card tile'><span class='muted small'>{k}</span><b>{v}</b></div>" for k, v in tiles)
    note = "<p class='muted small'>Counts cover the last 100 sheets.</p>" if len(sheets) >= 100 else ""
    return f"<div class='tiles'>{cells}</div>{note}"


def _issues(issues: list[Issue]) -> str:
    if not issues:
        return f"<div class='card issue good'>{_badge('✓', 'Nothing is blocking the bot', 'good')}</div>"
    parts = []
    for issue in issues:
        blocking = issue.severity is Severity.BLOCKING
        badge = _badge("✕", "Blocking", "critical") if blocking else _badge("!", "Worth fixing", "warning")
        detail = f"<p class='muted small'>{escape(issue.detail)}</p>" if issue.detail else ""
        parts.append(
            f"<div class='card issue {'critical' if blocking else 'warning'}'>{badge} &nbsp;"
            f"<strong>{escape(issue.problem.title)}</strong>"
            f"<p>{escape(issue.problem.fix)}</p>{detail}</div>"
        )
    return "".join(parts)


def _sheets(sheets: list[dict]) -> str:
    if not sheets:
        return "<div class='card empty muted'>No gamesheets yet. Send one to the bot and it will appear here.</div>"
    rows = "".join(
        f"<tr><td>{_time(s['received_at'])}</td><td>{s['user_id']}</td><td class='nowrap'>{_file(s)}</td>"
        f"<td>{_badge(*STATUS_LABELS[Status(s['status'])])}</td><td>{_result(s)}</td>"
        f"<td class='nowrap'>{_duration(s)}</td></tr>"
        for s in sheets
    )
    head = "<tr><th>Received</th><th>Telegram user</th><th>File</th><th>Status</th><th>What happened</th><th>Took</th>"
    return f"<div class='card scroll'><table><thead>{head}</tr></thead><tbody>{rows}</tbody></table></div>"


def _file(s: dict) -> str:
    size = f", {s['size_bytes'] / 1024:,.0f} KB" if s["size_bytes"] else ""
    lines = [escape(s["file_type"]) + size]
    if s["width"]:
        pages = f", {s['pages']} pages" if s["pages"] > 1 else ""
        lines.append(f"{s['width']} × {s['height']}{pages}")
    if s["compressed"]:
        lines.append("compressed by Telegram")
    elif s["low_resolution"]:
        lines.append("low resolution")
    return lines[0] + "".join(f"<br><span class='muted small'>{line}</span>" for line in lines[1:])


def _result(s: dict) -> str:
    if s["problem"]:
        problem = PROBLEMS.get(s["problem"], PROBLEMS["bug"])
        detail = f"<br><span class='muted small'>{escape(s['detail'])}</span>" if s["detail"] else ""
        return f"{escape(problem.title)}{detail}"
    if s["status"] != Status.READ:
        return ""
    found = f"{s['players']} players, {s['cautions']} cautions, {s['send_offs']} send-offs"
    if s["model"]:
        found += f"<br><span class='muted small'>by {escape(s['model'])}</span>"
    if s["report"]:
        found += f"<br>Report: {escape(s['report'])}"
    if not s["doubtful"]:
        return f"{found}<br><span class='muted small'>No values to confirm</span>"
    paths = "<br>".join(escape(path) for path in s["doubtful"])
    return (
        f"{found}<details id='sheet-{s['id']}' class='small muted'><summary>{len(s['doubtful'])} values to confirm"
        f"</summary>{paths}</details>"
    )


def _duration(s: dict) -> str:
    if not s["finished_at"] or s["problem"] == "interrupted":
        return ""
    took = datetime.fromisoformat(s["finished_at"]) - datetime.fromisoformat(s["received_at"])
    return f"{took.total_seconds():.0f} s"


def _log(lines: list[dict]) -> str:
    if not lines:
        return "<div class='card empty muted'>The log is empty. It fills up once the bot runs.</div>"
    parts = []
    for line in lines:
        first, _, rest = line["message"].partition("\n")
        head = f"{_time(line['at'])} <b>{line['level']}</b> {escape(first)}"
        if rest:
            parts.append(
                f"<details id='log-{line['id']}' class='{line['level']}'><summary>{head}</summary>"
                f"<pre>{escape(rest)}</pre></details>"
            )
        else:
            parts.append(f"<div class='{line['level']}'>{head}</div>")
    return f"<div class='card log'>{''.join(parts)}</div><p class='muted small'>Newest first, last 200 lines.</p>"


def _badge(icon: str, label: str, kind: str) -> str:
    return f"<span class='badge {kind}'><i aria-hidden='true'>{icon}</i>{label}</span>"


def _time(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone().strftime("%b %d, %H:%M:%S")


# --- server ---


def load_settings() -> Settings | ValidationError:
    try:
        return get_settings()
    except ValidationError as e:
        return e


def make_handler(store: ActivityStore, port: int, settings=load_settings) -> type[BaseHTTPRequestHandler]:
    allowed_hosts = {f"{HOST}:{port}", f"localhost:{port}"}
    checking = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.headers.get("Host") not in allowed_hosts:  # stops other websites reaching it by DNS tricks
                self.send_error(403)
            elif self.path == "/":
                self._send("text/html", render(store, settings()))  # settings are re-read, so fixes show at once
            elif self.path == "/style.css":
                self._send("text/css", CSS)
            elif self.path == "/app.js":
                self._send("text/javascript", JS)
            else:
                self.send_error(404)

        def do_POST(self) -> None:
            """The Check connections button. Only this page can press it: other sites cannot set the header."""
            origin = self.headers.get("Origin")
            if (
                self.path != "/check"
                or self.headers.get("Host") not in allowed_hosts
                or self.headers.get(BUTTON_HEADER) != "1"
                or (origin and origin.removeprefix("http://") not in allowed_hosts)
            ):
                self.send_error(403)
                return
            current = settings()
            if isinstance(current, Settings):
                with checking:  # one check at a time, however often the button is pressed
                    check_all(store, current)
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        def _send(self, content_type: str, text: str) -> None:
            data = text.encode()
            self.send_response(200)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header(APP_HEADER, "1")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args) -> None:
            pass

    return Handler


GMAIL_CHECK_EVERY = timedelta(minutes=10)
GMAIL_WATCH_SECONDS = 15


def check_gmail(store: ActivityStore, sender: GmailSender) -> str:
    """Run one connection check and record it. A working connection also clears an old sending problem."""
    result = sender.check()
    record(store, "gmail", result)
    if result == "connected" and store.state("mail_problem") in ("gmail_signin", "gmail_network", "gmail_error"):
        store.set_state("mail_problem", "")  # not "mail_unsure": only the Sent folder can settle that one
    return result


def watch_gmail(store: ActivityStore, token_file: Path, stop: threading.Event) -> None:
    """Check at start, every 10 minutes, and as soon as the sign-in file appears or changes."""
    sender, last_check, last_token = GmailSender(token_file), None, None
    while not stop.is_set():
        token = token_file.stat().st_mtime if token_file.exists() else None
        due = last_check is None or datetime.now(UTC) - last_check >= GMAIL_CHECK_EVERY
        if due or token != last_token:
            check_gmail(store, sender)
            last_check = datetime.now(UTC)
            last_token = token_file.stat().st_mtime if token_file.exists() else None  # a renewal rewrites it
        stop.wait(GMAIL_WATCH_SECONDS)


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows, reuse would let two dashboards share the port
    daemon_threads = True


def is_our_dashboard(url: str) -> bool:
    try:
        with urlopen(url + "style.css", timeout=2) as response:
            return APP_HEADER in response.headers
    except (OSError, HTTPException):
        return False


def open_server(store: ActivityStore, ports: Iterable[int] = PORTS) -> tuple[Server | None, str]:
    """The server and its address. The server is None when our dashboard is already running at that address."""
    for port in ports:
        url = f"http://{HOST}:{port}/"
        try:
            return Server((HOST, port), make_handler(store, port)), url
        except OSError:
            if is_our_dashboard(url):
                return None, url
    raise SystemExit("No free port for the dashboard: ports 8791 to 8799 are all in use.")


def main() -> None:
    settings = load_settings()
    data_dir = settings.data_dir if isinstance(settings, Settings) else Path("./data")
    store = ActivityStore(data_dir / "activity.db")
    server, url = open_server(store)
    if server is None:
        print(f"The dashboard is already open: {url}")
        webbrowser.open(url)
        return
    print(f"Dashboard: {url}\nKeep this window open; close it to stop the dashboard.")
    token_file = settings.gmail_token_file if isinstance(settings, Settings) else Path("secrets/token.json")
    stop = threading.Event()
    threading.Thread(target=watch_gmail, args=(store, token_file, stop), daemon=True).start()
    if isinstance(settings, Settings):  # Gmail is checked by the watcher; this covers the rest once at start
        threading.Thread(target=check_all, args=(store, settings), daemon=True).start()
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()


if __name__ == "__main__":
    main()
