"""Email a finished report from the referee's own Gmail account (tasks T33, T34).

    python -m referee_report_agent.mailer           # sign in once; see docs/gmail-setup.md
    python -m referee_report_agent.mailer --check   # test the connection; sends nothing

The only permission asked for is to send: the bot cannot read, search or delete any mail.
"""

import base64
import logging
import os
import sys
from email.message import EmailMessage
from pathlib import Path

import requests
from google.auth.exceptions import GoogleAuthError, RefreshError, TransportError
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from .leagues import LeagueConfig, Route
from .report import MisconductReport
from .settings import Settings, get_settings

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/gmail.send"]
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
TIMEOUT_SECONDS = 60


class MailError(Exception):
    """The email was not sent, or we cannot tell. Safe to log: no addresses or report content.

    `problem` is a key of `diagnosis.PROBLEMS`, which says how to fix it.
    """

    def __init__(self, problem: str, message: str):
        super().__init__(message)
        self.problem = problem


def compose(config: LeagueConfig, report: MisconductReport, route: Route, pdf: bytes, filename: str) -> EmailMessage:
    """The player is named only in the attachment, because subjects show up in notifications and lists."""
    game = f"Game {report.game_number}" if report.game_number else f"{report.home_team} vs {report.away_team}"
    subject = " - ".join(part for part in ("Misconduct report", report.league, game, report.match_date) if part)
    message = EmailMessage()
    message["Subject"] = " ".join(f"{'[TEST] ' if config.test_recipient else ''}{subject}".split())
    message["To"] = ", ".join(route.to)
    if route.cc:
        message["Cc"] = ", ".join(route.cc)
    lines = [
        "Hello,",
        "",
        "Please find attached my misconduct report for this match:",
        "",
        f"League: {report.league}",
        *([f"Game number: {report.game_number}"] if report.game_number else []),
        f"Date: {report.match_date}",
        f"Teams: {report.home_team} (home) vs {report.away_team} (away)",
        "",
        "Regards,",
        config.referee.name,
    ]
    message.set_content("\n".join(lines))
    message.add_attachment(pdf, maintype="application", subtype="pdf", filename=filename)
    return message


class GmailSender:
    def __init__(self, token_file: Path):
        self._token_file = token_file

    @property
    def connected(self) -> bool:
        return self._token_file.exists()

    def send(self, message: EmailMessage) -> str:
        """Send once and return Gmail's message ID. Never retried here: a retry could send the report twice."""
        session = AuthorizedSession(self._credentials())
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        try:
            response = session.post(SEND_URL, json={"raw": raw}, timeout=TIMEOUT_SECONDS)
        except RefreshError as e:
            raise MailError("gmail_signin", "Google no longer accepts the sign-in") from e
        except requests.exceptions.ConnectTimeout as e:
            raise MailError("gmail_network", "could not reach Gmail: ConnectTimeout") from e
        except (requests.exceptions.RequestException, GoogleAuthError) as e:
            # The connection may have dropped after Gmail accepted the message.
            raise MailError("mail_unsure", f"no answer from Gmail: {type(e).__name__}") from e
        if response.status_code == 401:
            raise MailError("gmail_signin", "Gmail returned 401")
        if not response.ok:
            raise MailError("gmail_error", f"Gmail returned {response.status_code} {_reason(response)}".strip())
        return response.json()["id"]

    def check(self) -> str:
        """Test the sign-in and the Gmail API without sending anything. Returns "connected" or a problem code.

        It renews the sign-in, then asks Gmail to send a request with no email in it. Gmail must refuse that with
        400; any other answer says what is wrong (sign-in withdrawn, Gmail API turned off, no connection).
        """
        if not self.connected:
            return "no_gmail"
        try:
            session = AuthorizedSession(self._credentials(renew=True))
            response = session.post(SEND_URL, json={}, timeout=TIMEOUT_SECONDS)  # nothing to send
        except MailError as e:
            return e.problem
        except RefreshError:
            return "gmail_signin"
        except (requests.exceptions.RequestException, GoogleAuthError):
            return "gmail_network"
        if response.status_code == 400:
            return "connected"
        if response.status_code == 401 or "insufficient" in response.text.lower():
            return "gmail_signin"
        if response.status_code == 403 and (
            "SERVICE_DISABLED" in response.text or "accessNotConfigured" in response.text
        ):
            return "gmail_api_off"
        log.warning("Gmail check: unexpected answer %s %s", response.status_code, _reason(response))
        return "gmail_error"

    def _credentials(self, *, renew: bool = False) -> Credentials:
        """A valid sign-in, renewed if needed. Everything here happens before anything is sent."""
        try:
            credentials = Credentials.from_authorized_user_file(str(self._token_file), SCOPES)
            if renew or not credentials.valid:
                credentials.refresh(Request())
                save_token(credentials, self._token_file)
        except (OSError, ValueError, RefreshError) as e:  # no file, not a token file, or withdrawn/expired
            raise MailError("gmail_signin", f"the Gmail sign-in is not usable: {type(e).__name__}") from e
        except TransportError as e:
            raise MailError("gmail_network", "could not reach Google to renew the sign-in") from e
        return credentials


def _reason(response: requests.Response) -> str:
    try:
        return str(response.json()["error"]["status"])
    except (ValueError, KeyError, TypeError):
        return ""


def save_token(credentials: Credentials, token_file: Path) -> None:
    """Written whole and then renamed, because the bot and the dashboard may both renew it."""
    token_file.parent.mkdir(parents=True, exist_ok=True)
    temporary = token_file.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(credentials.to_json(), encoding="utf-8")
    temporary.replace(token_file)


def sign_in(settings: Settings) -> None:
    """Open Google's consent page in the browser and keep the resulting permission in the token file."""
    if not settings.gmail_credentials_file.exists():
        sys.exit(f"{settings.gmail_credentials_file} not found. Follow docs/gmail-setup.md to create it.")
    flow = InstalledAppFlow.from_client_secrets_file(str(settings.gmail_credentials_file), SCOPES)
    save_token(flow.run_local_server(port=0), settings.gmail_token_file)
    print("Gmail is connected. Restart the bot if it is running.")


if __name__ == "__main__":
    if "--check" in sys.argv:
        result = GmailSender(get_settings().gmail_token_file).check()
        print("Gmail is connected." if result == "connected" else f"Gmail is not ready: {result}")
        sys.exit(result != "connected")
    sign_in(get_settings())
