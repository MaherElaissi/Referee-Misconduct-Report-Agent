"""Activity store, diagnosis and the dashboard page."""

import logging
import socket
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from pydantic import ValidationError

from referee_report_agent import dashboard, diagnosis
from referee_report_agent.activity import ActivityLogHandler, ActivityStore, RedactingFormatter, Status, now
from referee_report_agent.connections import record, state_key
from referee_report_agent.dashboard import HOST, Server, check_gmail, make_handler, open_server, render
from referee_report_agent.diagnosis import PROBLEMS, open_issues
from referee_report_agent.settings import Settings


@pytest.fixture
def store(tmp_path):
    return ActivityStore(tmp_path / "activity.db")


@pytest.fixture
def running(store, monkeypatch):
    monkeypatch.setattr(diagnosis, "_last_change", lambda: datetime.now(UTC) - timedelta(days=1))
    store.set_state("started", now())
    store.set_state("heartbeat", now())
    return store


@pytest.fixture
def settings(tmp_path):
    leagues = tmp_path / "leagues.yaml"
    leagues.write_text("not: valid", encoding="utf-8")
    return Settings(
        _env_file=None,
        telegram_bot_token="123:fake",
        allowed_telegram_user_ids=[1],
        gemini_api_key="fake",
        leagues_file=leagues,
    )


def add(store, status, problem=None, **fields) -> None:
    sheet = store.add_submission(user_id=1, file_type=".jpg", size_bytes=2048, compressed=False)
    store.update(sheet, status=status, problem=problem, **fields)


def blocking(store, settings) -> list[str]:
    titles = {problem.title: code for code, problem in PROBLEMS.items()}
    return [titles[i.problem.title] for i in open_issues(store, settings) if i.severity == "blocking"]


# --- diagnosis ---


def test_healthy_bot_has_nothing_blocking(running, settings):
    add(running, Status.READ)
    assert blocking(running, settings) == []


def test_stopped_bot_is_blocking(store, settings):
    assert blocking(store, settings) == ["bot_stopped"]
    store.set_state("heartbeat", (datetime.now(UTC) - timedelta(minutes=5)).isoformat())
    assert blocking(store, settings) == ["bot_stopped"]


def test_rejected_token_is_named(store, settings):
    store.add_log("ERROR", "bot", "bot not started: InvalidToken, Telegram rejected the bot token")
    assert blocking(store, settings) == ["telegram_token"]


def test_reading_problem_stays_open_until_a_sheet_is_read(running, settings):
    add(running, Status.FAILED, "gemini_busy", detail="Gemini returned 503 UNAVAILABLE")
    add(running, Status.FAILED, "gemini_busy", detail="Gemini returned 503 UNAVAILABLE")
    add(running, Status.REFUSED, "unsupported_file")  # a bad file says nothing about Gemini
    assert blocking(running, settings) == ["gemini_busy"]
    assert "last 2 sheets failed" in open_issues(running, settings)[0].detail
    add(running, Status.READ)
    assert blocking(running, settings) == []


def test_two_copies_are_detected(running, settings):
    running.add_log("ERROR", "telegram", "polling\ntelegram.error.Conflict: terminated by other getUpdates request")
    assert blocking(running, settings) == ["two_copies"]


def test_change_after_start_asks_for_a_restart(running, settings, monkeypatch):
    monkeypatch.setattr(diagnosis, "_last_change", lambda: datetime.now(UTC) + timedelta(seconds=1))
    assert PROBLEMS["restart_needed"] in [issue.problem for issue in open_issues(running, settings)]


def test_missing_settings_are_listed(running, tmp_path):
    empty = Settings(_env_file=None, leagues_file=tmp_path / "none.yaml")
    assert blocking(running, empty) == ["no_token", "no_users", "no_gemini_key"]


def test_invalid_env_value_is_named_but_not_shown(running):
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, allowed_telegram_user_ids="my-secret")
    [issue] = [i for i in open_issues(running, error.value) if i.problem is PROBLEMS["bad_env"]]
    assert issue.detail == "ALLOWED_TELEGRAM_USER_IDS"


def test_restart_closes_sheets_left_in_progress(store):
    add(store, Status.READING)
    store.mark_interrupted()
    assert (store.submissions()[0]["status"], store.submissions()[0]["problem"]) == (Status.FAILED, "interrupted")


# --- log ---


def test_secrets_never_reach_the_stored_log(store):
    handler = ActivityLogHandler(store)
    handler.setFormatter(RedactingFormatter("%(message)s", ["123:fake", ""]))
    try:
        raise RuntimeError("The token `123:fake` was rejected")
    except RuntimeError as e:
        handler.emit(logging.LogRecord("x", logging.ERROR, "", 0, "bad 123:fake", (), (type(e), e, e.__traceback__)))
    [line] = store.logs()
    assert "123:fake" not in line["message"] and line["message"].count("[secret]") >= 2


# --- page ---


def test_page_shows_sheets_log_and_fixes(running, settings):
    add(running, Status.READ, players=30, cautions=2, send_offs=1, doubtful=["send_offs[0].minute"])
    add(running, Status.FAILED, "gemini_busy", detail="<b>503</b>")
    running.add_log("WARNING", "bot", "<script>alert(1)</script>\nmore")
    page = render(running, settings)
    assert "30 players, 2 cautions, 1 send-offs" in page and "send_offs[0].minute" in page
    assert PROBLEMS["gemini_busy"].title in page
    assert "<script>alert" not in page and "<b>503" not in page


def test_empty_page_renders(store, settings):
    assert "No gamesheets yet" in render(store, settings)


def test_server_answers_this_computer_only(store, settings):
    server = Server((HOST, 0), None)
    port = server.server_address[1]
    server.RequestHandlerClass = make_handler(store, port, lambda: settings)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for path in ("/", "/style.css", "/app.js"):
            assert urlopen(f"http://{HOST}:{port}{path}").status == 200
        with pytest.raises(HTTPError, match="404"):
            urlopen(f"http://{HOST}:{port}/../.env")
        with pytest.raises(HTTPError, match="403"):
            urlopen(Request(f"http://{HOST}:{port}/", headers={"Host": "evil.example"}))
    finally:
        server.shutdown()
        server.server_close()


def test_port_used_by_another_program_is_skipped(store):
    other = ThreadingHTTPServer((HOST, 0), SimpleHTTPRequestHandler)  # like another project's dashboard
    threading.Thread(target=other.serve_forever, daemon=True).start()
    taken = other.server_address[1]
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        free = probe.getsockname()[1]
    server, url = open_server(store, [taken, free])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert url == f"http://{HOST}:{free}/"
        assert open_server(store, [taken, free]) == (None, url)  # a second start finds the first
    finally:
        for running_server in (server, other):
            running_server.shutdown()
            running_server.server_close()


# --- Gmail ---


def test_gmail_tile_and_issues(running, settings, monkeypatch):
    sender = SimpleNamespace(check=lambda: "gmail_api_off")
    assert check_gmail(running, sender) == "gmail_api_off"
    page = render(running, settings)
    assert "Problem" in page and PROBLEMS["gmail_api_off"].title in page
    running.set_state("mail_problem", "gmail_network")
    sender.check = lambda: "connected"
    check_gmail(running, sender)
    page = render(running, settings)
    assert "Connected" in page and "checked just now" in page
    assert running.state("mail_problem") == ""  # a working connection settles an old sending error
    assert blocking(running, settings) == []


def test_unsure_send_is_not_cleared_by_a_check(running, settings):
    running.set_state("mail_problem", "mail_unsure")
    check_gmail(running, SimpleNamespace(check=lambda: "connected"))
    assert blocking(running, settings) == ["mail_unsure"]


def test_not_signed_in_is_a_warning_not_a_block(running, settings, tmp_path):
    check_gmail(running, SimpleNamespace(check=lambda: "no_gmail"))
    assert "Not connected" in render(running, settings)
    assert blocking(running, settings.model_copy(update={"gmail_token_file": tmp_path / "none.json"})) == []


def test_watcher_checks_again_when_the_sign_in_appears(store, tmp_path, monkeypatch):
    results = iter(["no_gmail", "connected"])
    monkeypatch.setattr(dashboard.GmailSender, "check", lambda self: next(results))
    monkeypatch.setattr(dashboard, "GMAIL_WATCH_SECONDS", 0.01)
    stop, token = threading.Event(), tmp_path / "token.json"
    watcher = threading.Thread(target=dashboard.watch_gmail, args=(store, token, stop))
    watcher.start()
    try:
        wait_for(lambda: (store.state(state_key("gmail")) or "").startswith("no_gmail"))
        token.write_text("{}", encoding="utf-8")
        wait_for(lambda: (store.state(state_key("gmail")) or "").startswith("connected"))
    finally:
        stop.set()
        watcher.join()


def wait_for(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


# --- Check connections button ---


def test_connections_table_shows_each_service(running, settings):
    record(running, "telegram", "connected", "@test_bot")
    record(running, "gemini:gemini-3.8-flash", "gemini_key", "Gemini answered 400 INVALID_ARGUMENT")
    record(running, "gemini:gemini-3.6-flash", "gemini_model", "Gemini answered 404 NOT_FOUND")
    page = render(running, settings)
    assert "@test_bot" in page and "Gemini, main model gemini-3.8-flash" in page
    assert "Gemini, backup gemini-3.5-flash-lite" in page and "Not checked yet" in page
    assert blocking(running, settings) == ["gemini_key"]  # a broken backup is worth fixing, not blocking
    titles = [issue.problem.title for issue in open_issues(running, settings)]
    assert PROBLEMS["gemini_model"].title in titles
    record(running, "gemini:gemini-3.6-flash", "gemini_key", "Gemini answered 400 INVALID_ARGUMENT")
    [key] = [i for i in open_issues(running, settings) if i.problem is PROBLEMS["gemini_key"]]
    assert "main model gemini-3.8-flash, Gemini, backup gemini-3.6-flash" in key.detail  # one issue, not two


def test_button_runs_the_checks_only_when_pressed_by_this_page(store, settings, monkeypatch):
    calls = []
    monkeypatch.setattr(dashboard, "check_all", lambda s, current: calls.append(current))
    server = Server((HOST, 0), None)
    port = server.server_address[1]
    server.RequestHandlerClass = make_handler(store, port, lambda: settings)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://{HOST}:{port}/check"
    try:
        assert urlopen(Request(url, method="POST", headers={dashboard.BUTTON_HEADER: "1"})).status == 204
        refused = [
            {},  # a form on another website cannot add the header
            {dashboard.BUTTON_HEADER: "1", "Origin": "https://evil.example"},
            {dashboard.BUTTON_HEADER: "1", "Host": "evil.example"},
        ]
        for headers in refused:
            with pytest.raises(HTTPError, match="403"):
                urlopen(Request(url, method="POST", headers=headers))
        assert len(calls) == 1
    finally:
        server.shutdown()
        server.server_close()
