"""League routing: who receives each report, which form, and the deadline (config/leagues.yaml)."""

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _check_emails(addresses: list[str]) -> list[str]:
    for address in addresses:
        if not _EMAIL.match(address):
            raise ValueError(f"not an email address: {address!r}")
        if address.lower().startswith("todo") or address.lower().endswith("@example.com"):
            raise ValueError(f"placeholder address still in config: {address!r}")
    return addresses


class Referee(BaseModel):
    name: str = Field(min_length=1)
    email_cc: str

    @field_validator("email_cc")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        return _check_emails([value])[0]


class Route(BaseModel):
    to: list[str] = Field(min_length=1)
    cc: list[str] = Field(default_factory=list)
    deadline_hours: int = Field(gt=0)

    @field_validator("to", "cc")
    @classmethod
    def _valid_emails(cls, value: list[str]) -> list[str]:
        return _check_emails(value)


class League(Route):
    display: str
    form: str = Field(pattern=r"^[a-z0-9_]+$")


class LeagueConfig(BaseModel):
    referee: Referee
    test_recipient: str | None = None  # while set, reports go only here
    leagues: dict[str, League] = Field(min_length=1)
    official_abuse: Route

    @field_validator("test_recipient")
    @classmethod
    def _valid_test_recipient(cls, value: str | None) -> str | None:
        return _check_emails([value])[0] if value else None

    def routes(self, key: str, *, official_abused: bool = False) -> list[Route]:
        """Who a report goes to: the league, and ASA as well if an official was abused or threatened.
        The referee is always copied.

        The only place that decides recipients, so a test address can never be bypassed.
        """
        routes: list[Route] = [self.league(key)]
        if official_abused:
            routes.append(self.official_abuse)
        if self.test_recipient:
            return [Route(to=[self.test_recipient], deadline_hours=min(r.deadline_hours for r in routes))]
        me = self.referee.email_cc
        return [r.model_copy(update={"cc": list(dict.fromkeys([*r.cc, me]))}) for r in routes]

    def league(self, key: str) -> League:
        try:
            return self.leagues[key]
        except KeyError:
            raise KeyError(f"unknown league {key!r}; known: {', '.join(self.leagues)}") from None

    def form_path(self, key: str, forms_dir: Path) -> Path:
        return forms_dir / f"{self.league(key).form}.pdf"


def load_leagues(path: Path) -> LeagueConfig:
    with path.open(encoding="utf-8") as f:
        return LeagueConfig.model_validate(yaml.safe_load(f))
