"""Gmail sending, with the network replaced. No email leaves this machine."""

import base64
import json
from datetime import UTC, datetime, timedelta
from email import message_from_bytes, policy
from unittest.mock import Mock

import pytest
import requests
from google.auth.exceptions import RefreshError, TransportError
from google.oauth2.credentials import Credentials

from referee_report_agent.conversation import Interview
from referee_report_agent.diagnosis import PROBLEMS
from referee_report_agent.mailer import SCOPES, SEND_URL, GmailSender, MailError, compose, sign_in
from referee_report_agent.settings import Settings
from test_conversation import ANSWERS, CONFIG, Chat, sheet


@pytest.fixture
def token(tmp_path):
    """A signed-in token file."""
    path = tmp_path / "token.json"
    write_token(path, hours=1)
    return path


def write_token(path, hours):
    expiry = (datetime.now(UTC) + timedelta(hours=hours)).replace(tzinfo=None)
    credentials = Credentials(
        "access",
        refresh_token="refresh",
        token_uri="x",
        client_id="id",
        client_secret="s",
        scopes=SCOPES,
        expiry=expiry,
    )
    path.write_text(credentials.to_json(), encoding="utf-8")


def message(config=CONFIG):
    chat = Chat(sheet())
    chat.interview = Interview(config)
    chat.run(ANSWERS)
    [route] = chat.interview.routes(chat.draft)
    return compose(config, chat.interview.report(chat.draft), route, b"%PDF-1.7 data", "Report - Testy.pdf")


def answer(monkeypatch, status=200, body=None, error=None) -> Mock:
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body or {}).encode()
    request = Mock(return_value=response, side_effect=error)
    monkeypatch.setattr(requests.Session, "request", request)
    return request


def test_sends_the_report_through_gmail(token, monkeypatch):
    request = answer(monkeypatch, body={"id": "abc"})
    assert GmailSender(token).send(message()) == "abc"
    request.assert_called_once()
    assert SEND_URL in request.call_args.args
    sent = message_from_bytes(base64.urlsafe_b64decode(request.call_args.kwargs["json"]["raw"]), policy=policy.default)
    assert (sent["To"], sent["Cc"]) == ("discipline@edsa.test", "rita@club.test")
    [pdf] = sent.iter_attachments()
    assert pdf.get_content() == b"%PDF-1.7 data" and pdf.get_filename() == "Report - Testy.pdf"


def test_player_is_named_only_in_the_attachment():
    email = message()
    body = email.get_body().get_content()
    assert "McTestface" not in email["Subject"] + body and "Rita Referee" in body


def test_line_break_read_off_the_sheet_cannot_add_a_header():
    gamesheet = sheet()
    gamesheet.match.home_team.value = "Testers\r\nBcc: x@evil.test"
    chat = Chat(gamesheet)
    chat.run({**ANSWERS, "game_number": ("_skip",)})
    [route] = chat.interview.routes(chat.draft)
    email = compose(CONFIG, chat.interview.report(chat.draft), route, b"", "r.pdf")
    assert email["Bcc"] is None and "\n" not in email["Subject"]


@pytest.mark.parametrize(
    ("status", "body", "error", "problem"),
    [
        (401, {}, None, "gmail_signin"),
        (403, {"error": {"status": "PERMISSION_DENIED"}}, None, "gmail_error"),
        (500, {}, None, "gmail_error"),
        (0, {}, requests.exceptions.ConnectTimeout(), "gmail_network"),
        (0, {}, requests.exceptions.ReadTimeout(), "mail_unsure"),  # may have been sent
    ],
)
def test_failures_are_explained(token, monkeypatch, status, body, error, problem):
    monkeypatch.setattr(Credentials, "refresh", Mock(side_effect=RefreshError("no")))
    answer(monkeypatch, status, body, error)
    with pytest.raises(MailError) as failure:
        GmailSender(token).send(message())
    assert failure.value.problem == problem and PROBLEMS[problem].reply
    assert "edsa" not in str(failure.value)


@pytest.mark.parametrize(
    ("error", "problem"), [(RefreshError("expired"), "gmail_signin"), (TransportError("offline"), "gmail_network")]
)
def test_expired_sign_in_sends_nothing(token, monkeypatch, error, problem):
    write_token(token, hours=-1)
    request = answer(monkeypatch)
    monkeypatch.setattr(Credentials, "refresh", Mock(side_effect=error))
    with pytest.raises(MailError) as failure:
        GmailSender(token).send(message())
    assert failure.value.problem == problem
    request.assert_not_called()


def test_damaged_or_missing_token(tmp_path):
    sender = GmailSender(tmp_path / "token.json")
    assert not sender.connected
    (tmp_path / "token.json").write_text("{", encoding="utf-8")
    with pytest.raises(MailError) as failure:
        sender.send(message())
    assert failure.value.problem == "gmail_signin"


def test_sign_in_explains_a_missing_credentials_file(tmp_path):
    with pytest.raises(SystemExit, match="gmail-setup.md"):
        sign_in(Settings(_env_file=None, gmail_credentials_file=tmp_path / "credentials.json"))


def test_only_the_send_permission_is_requested():
    assert SCOPES == ["https://www.googleapis.com/auth/gmail.send"]


# --- connection check: never sends ---


@pytest.mark.parametrize(
    ("status", "body", "result"),
    [
        (400, {"error": {"status": "INVALID_ARGUMENT"}}, "connected"),
        (401, {}, "gmail_signin"),
        (403, {"error": {"message": "Request had insufficient authentication scopes."}}, "gmail_signin"),
        (403, {"error": {"status": "PERMISSION_DENIED", "details": [{"reason": "SERVICE_DISABLED"}]}}, "gmail_api_off"),
        (500, {}, "gmail_error"),
    ],
)
def test_check_reads_gmails_answer(token, monkeypatch, status, body, result):
    monkeypatch.setattr(Credentials, "refresh", Mock())  # renewing works
    request = answer(monkeypatch, status, body)
    assert GmailSender(token).check() == result
    assert request.call_args.kwargs["json"] == {}  # no message, so nothing can be sent


def test_check_renews_the_sign_in_first(token, monkeypatch):
    monkeypatch.setattr(Credentials, "refresh", Mock(side_effect=RefreshError("revoked")))
    request = answer(monkeypatch, 400)
    assert GmailSender(token).check() == "gmail_signin"
    request.assert_not_called()


def test_check_without_connection(token, monkeypatch):
    monkeypatch.setattr(Credentials, "refresh", Mock())
    answer(monkeypatch, error=requests.exceptions.ConnectionError())
    assert GmailSender(token).check() == "gmail_network"


def test_check_without_sign_in(tmp_path):
    assert GmailSender(tmp_path / "token.json").check() == "no_gmail"
