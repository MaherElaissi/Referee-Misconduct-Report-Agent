"""What gets read off a gamesheet (task T18).

Every value the AI reads is wrapped in a `Reading`: the value (or None), how sure the reader is, whether the
writing was illegible, and who supplied it. The AI must leave a value None rather than guess; the bot then
asks the referee, and the referee's answer replaces the reading with `source="referee"`.

Values are kept as the text written on the sheet (dates, times, IDs, jersey numbers); parsing and format
checks belong to validation (T29), so a misread never fails extraction outright.
"""

from enum import StrEnum

from pydantic import BaseModel, Field, model_validator

from .laws import CautionReason, SendOffReason


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Source(StrEnum):
    AI = "ai"
    REFEREE = "referee"


class Team(StrEnum):
    HOME = "home"
    AWAY = "away"


class Reading[T](BaseModel):
    value: T | None = None
    confidence: Confidence = Confidence.LOW
    illegible: bool = False
    source: Source = Source.AI

    @model_validator(mode="after")
    def _illegible_means_no_value(self) -> "Reading[T]":
        if self.illegible and self.value is not None:
            raise ValueError("an illegible reading must not carry a value; leave it null instead of guessing")
        return self

    @property
    def needs_referee(self) -> bool:
        """True when the bot must ask (or have the referee confirm) instead of trusting the AI."""
        if self.source is Source.REFEREE:
            return False
        return self.value is None or self.illegible or self.confidence is not Confidence.HIGH

    @classmethod
    def from_referee(cls, value: T) -> "Reading[T]":
        return cls(value=value, confidence=Confidence.HIGH, source=Source.REFEREE)


class MatchDetails(BaseModel):
    league: Reading[str] = Field(default_factory=Reading[str], description="League as written on the sheet")
    game_number: Reading[str] = Field(default_factory=Reading[str])
    date: Reading[str] = Field(default_factory=Reading[str], description="As written, e.g. 2026-06-08")
    start_time: Reading[str] = Field(default_factory=Reading[str])
    end_time: Reading[str] = Field(default_factory=Reading[str])
    venue: Reading[str] = Field(default_factory=Reading[str])
    age_group: Reading[str] = Field(default_factory=Reading[str])
    division: Reading[str] = Field(default_factory=Reading[str])
    home_team: Reading[str] = Field(default_factory=Reading[str])
    away_team: Reading[str] = Field(default_factory=Reading[str])


class Player(BaseModel):
    team: Team
    jersey_number: Reading[str] = Field(default_factory=Reading[str])
    name: Reading[str] = Field(default_factory=Reading[str])
    registration_id: Reading[str] = Field(default_factory=Reading[str])


class Caution(BaseModel):
    player: Player
    minute: Reading[int] = Field(default_factory=Reading[int])
    reason: Reading[CautionReason] = Field(default_factory=Reading[CautionReason])


class SendOff(BaseModel):
    player: Player
    minute: Reading[int] = Field(default_factory=Reading[int])
    reason: Reading[SendOffReason] = Field(default_factory=Reading[SendOffReason])


class MatchOfficials(BaseModel):
    referee: Reading[str] = Field(default_factory=Reading[str])
    assistant_referee_1: Reading[str] = Field(default_factory=Reading[str])
    assistant_referee_2: Reading[str] = Field(default_factory=Reading[str])
    fourth_official: Reading[str] = Field(default_factory=Reading[str])


class Gamesheet(BaseModel):
    """Everything the AI read from one gamesheet."""

    match: MatchDetails = Field(default_factory=MatchDetails)
    players: list[Player] = Field(default_factory=list, description="Roster rows, both teams")
    cautions: list[Caution] = Field(default_factory=list)
    send_offs: list[SendOff] = Field(default_factory=list)
    officials: MatchOfficials = Field(default_factory=MatchOfficials)

    def doubtful(self) -> list[str]:
        """Paths of readings the referee must answer or confirm, e.g. "send_offs[0].player.registration_id"."""
        return [path for path, reading in _readings(self, "") if reading.needs_referee]


def _readings(obj: object, prefix: str):
    if isinstance(obj, Reading):
        yield prefix, obj
    elif isinstance(obj, BaseModel):
        for name in type(obj).model_fields:
            yield from _readings(getattr(obj, name), f"{prefix}.{name}" if prefix else name)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            yield from _readings(item, f"{prefix}[{i}]")
