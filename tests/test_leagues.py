from pathlib import Path

import pytest
from pydantic import ValidationError

from referee_report_agent.leagues import LeagueConfig, load_leagues

ROOT = Path(__file__).resolve().parents[1]

VALID = """
referee:
  name: "Test Ref"
  email_cc: "ref@test.org"
leagues:
  EMSA:
    display: "EMSA"
    form: asa_misconduct_2026
    to: ["reports@league.org"]
    deadline_hours: 48
official_abuse:
  to: ["abuse@province.org"]
  deadline_hours: 72
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "leagues.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_loads_valid_config(tmp_path):
    config = load_leagues(write(tmp_path, VALID))
    assert config.league("EMSA").deadline_hours == 48
    assert config.league("EMSA").cc == []
    assert config.form_path("EMSA", Path("forms")) == Path("forms/asa_misconduct_2026.pdf")


def test_unknown_league_lists_known_ones(tmp_path):
    config = load_leagues(write(tmp_path, VALID))
    with pytest.raises(KeyError, match="EMSA"):
        config.league("EDSA")


def test_example_config_is_rejected_until_placeholders_are_replaced():
    with pytest.raises(ValidationError, match="placeholder"):
        load_leagues(ROOT / "config" / "leagues.example.yaml")


@pytest.mark.parametrize(
    "old, new, expected",
    [
        ('to: ["reports@league.org"]', 'to: ["not-an-email"]', "not an email"),
        ("deadline_hours: 48", "deadline_hours: 0", "deadline_hours"),
        ("form: asa_misconduct_2026", "form: ASA Misconduct 2026.pdf", "form"),
    ],
)
def test_rejects_bad_values(tmp_path, old, new, expected):
    with pytest.raises(ValidationError, match=expected):
        load_leagues(write(tmp_path, VALID.replace(old, new)))


def test_placeholder_test_recipient_is_rejected():
    route = {"to": ["a@league.test"], "deadline_hours": 48}
    config = {
        "referee": {"name": "R", "email_cc": "r@club.test"},
        "leagues": {"X": {**route, "display": "X", "form": "x"}},
        "official_abuse": route,
    }
    assert LeagueConfig.model_validate(config).test_recipient is None
    with pytest.raises(ValidationError):
        LeagueConfig.model_validate({**config, "test_recipient": "you@example.com"})
