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
    leagues: dict[str, League] = Field(min_length=1)
    official_abuse: Route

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
