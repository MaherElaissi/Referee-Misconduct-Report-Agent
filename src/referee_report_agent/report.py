"""A confirmed misconduct report: one dismissed person, every value settled by the referee.

The conversation builds this from the AI's `Gamesheet` plus the referee's answers; the PDF is filled from it.
Unlike `Gamesheet`, nothing here is uncertain: empty means "not applicable" or "not known", never "unread".
"""

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, Field, model_validator

from .laws import SendOffReason


class DismissedPerson(StrEnum):
    PLAYER = "player"  # includes substitutes
    TEAM_OFFICIAL = "team_official"
    SPECTATOR = "spectator"


class Timing(StrEnum):
    BEFORE = "before"
    DURING = "during"
    AFTER = "after"


class AfterDismissal(StrEnum):
    LEFT_WITHOUT_INCIDENT = "left_without_incident"
    KEPT_DISPUTING = "kept_disputing"
    FURTHER_MISCONDUCT = "further_misconduct"
    RETURNED_AT_END = "returned_at_end"


class MisconductReport(BaseModel):
    # Game
    league: str
    age_group: str = ""
    division: str = ""
    game_number: str = ""
    match_date: str
    start_time: str = ""
    end_time: str = ""
    venue: str = ""
    home_team: str
    away_team: str

    # Dismissed individual
    dismissed: DismissedPerson
    name: str
    id_or_position: str = Field("", description="Registration ID for a player, position title for an official")
    team: str = ""

    # Incident
    timing: Timing
    minute: int | None = Field(None, ge=0, le=150)
    reason: SendOffReason
    after_dismissal: list[AfterDismissal] = Field(min_length=1)
    narrative: str = Field(min_length=1)
    team_defending_left: str = ""
    team_defending_right: str = ""

    # Officials and sign-off
    referee: str
    prepared_by: str
    report_date: date = Field(default_factory=date.today)
    assistant_referee_1: str = ""
    assistant_referee_2: str = ""
    fourth_official: str = ""

    @model_validator(mode="after")
    def _consistent(self) -> "MisconductReport":
        if self.minute is not None and self.timing is not Timing.DURING:
            raise ValueError("a minute only applies to an incident during the match")
        if self.reason is SendOffReason.OTHER_TEAM_OFFICIAL_OFFENCE and self.dismissed is DismissedPerson.PLAYER:
            raise ValueError("'other team-official offence' cannot be used for a player")
        if AfterDismissal.LEFT_WITHOUT_INCIDENT in self.after_dismissal and len(self.after_dismissal) > 1:
            raise ValueError("'left without incident' cannot be combined with other after-dismissal conduct")
        return self
