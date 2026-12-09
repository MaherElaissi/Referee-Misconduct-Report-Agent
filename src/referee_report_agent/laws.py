"""IFAB Law 12 reasons and how they map onto the ASA misconduct PDF (tasks T28, T21).

Send-off reasons follow the 2026 ASA form, which adds boarding (indoor) and "other team-official offence"
to the seven Law 12 send-off offences. Field names are documented in docs/asa-pdf-fields.md.
"""

from enum import StrEnum


class SendOffReason(StrEnum):
    SERIOUS_FOUL_PLAY = "serious_foul_play"
    VIOLENT_CONDUCT = "violent_conduct"
    BITING_OR_SPITTING = "biting_or_spitting"
    DOGSO_HANDBALL = "dogso_handball"
    DOGSO_FREE_KICK_OFFENCE = "dogso_free_kick_offence"
    OFFENSIVE_LANGUAGE_OR_ACTIONS = "offensive_language_or_actions"
    SECOND_CAUTION = "second_caution"
    BOARDING = "boarding"  # indoor only
    OTHER_TEAM_OFFICIAL_OFFENCE = "other_team_official_offence"  # must be described in the narrative


class CautionReason(StrEnum):
    DELAYING_RESTART = "delaying_restart"
    DISSENT = "dissent"
    ENTERING_OR_LEAVING_WITHOUT_PERMISSION = "entering_or_leaving_without_permission"
    FAILING_TO_RESPECT_DISTANCE = "failing_to_respect_distance"
    PERSISTENT_OFFENCES = "persistent_offences"
    UNSPORTING_BEHAVIOUR = "unsporting_behaviour"
    REVIEW_AREA_OR_TV_SIGNAL = "review_area_or_tv_signal"


SEND_OFF_LABELS: dict[SendOffReason, str] = {
    SendOffReason.SERIOUS_FOUL_PLAY: "Serious foul play",
    SendOffReason.VIOLENT_CONDUCT: "Violent conduct",
    SendOffReason.BITING_OR_SPITTING: "Biting or spitting",
    SendOffReason.DOGSO_HANDBALL: "DOGSO - handball",
    SendOffReason.DOGSO_FREE_KICK_OFFENCE: "DOGSO - foul",
    SendOffReason.OFFENSIVE_LANGUAGE_OR_ACTIONS: "Offensive, insulting or abusive language/actions",
    SendOffReason.SECOND_CAUTION: "Second caution",
    SendOffReason.BOARDING: "Boarding (indoor)",
    SendOffReason.OTHER_TEAM_OFFICIAL_OFFENCE: "Other team-official offence",
}

CAUTION_LABELS: dict[CautionReason, str] = {
    CautionReason.DELAYING_RESTART: "Delaying the restart",
    CautionReason.DISSENT: "Dissent by word or action",
    CautionReason.ENTERING_OR_LEAVING_WITHOUT_PERMISSION: "Entering/leaving without permission",
    CautionReason.FAILING_TO_RESPECT_DISTANCE: "Failing to respect the required distance",
    CautionReason.PERSISTENT_OFFENCES: "Persistent offences",
    CautionReason.UNSPORTING_BEHAVIOUR: "Unsporting behaviour",
    CautionReason.REVIEW_AREA_OR_TV_SIGNAL: "Entering review area / excessive TV signal",
}

# ASA 2026 form, page 1: "The dismissal was for the following reason".
SEND_OFF_PDF_CHECKBOX: dict[SendOffReason, str] = {
    SendOffReason.SERIOUS_FOUL_PLAY: "Check Box7",
    SendOffReason.VIOLENT_CONDUCT: "Check Box8",
    SendOffReason.BITING_OR_SPITTING: "Check Box9",
    SendOffReason.DOGSO_HANDBALL: "Check Box10",
    SendOffReason.DOGSO_FREE_KICK_OFFENCE: "Check Box11",
    SendOffReason.OFFENSIVE_LANGUAGE_OR_ACTIONS: "Check Box12",
    SendOffReason.SECOND_CAUTION: "Check Box13",
    SendOffReason.BOARDING: "Check Box14",
    SendOffReason.OTHER_TEAM_OFFICIAL_OFFENCE: "Check Box15",
}
