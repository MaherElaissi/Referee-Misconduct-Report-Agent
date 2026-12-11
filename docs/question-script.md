# Question script

The bot asks only what the gamesheet cannot answer, one question at a time, with buttons wherever the answer is a fixed list. Values the AI read with high confidence become a single "Is this right?" confirmation.

## A. Match details

| # | Question | Answer type | Asked when | Report field |
| --- | --- | --- | --- | --- |
| A1 | Which league is this for? | Buttons: EMSA Community, EMSA Premier, EDSA, ACAC, Other | Always (sets recipient and deadline) | League |
| A2 | Game number, date and venue: is this right? | Confirm / Edit | Always | Game #, Date, Venue |
| A3 | Age group and division? | Buttons from sheet, or text | Not on sheet | Age group, Division |
| A4 | Home and away teams: is this right? | Confirm / Edit | Always | Home, Away |

## B. Who was dismissed

| # | Question | Answer type | Asked when | Report field |
| --- | --- | --- | --- | --- |
| B1 | Who was sent off? | Buttons: Player, Team official, Substitute, Spectator | Always | Dismissed individual |
| B2 | Is this the player: name, jersey #, ID #, team? | Confirm / Edit | AI found a red card | Name, ID #, Team |
| B3 | Please type the player's registration ID. | Text, format-checked | ID illegible or models disagree | ID # |
| B4 | Name and role of the official? | Text | Team official dismissed | Name, Team |

## C. The incident

| # | Question | Answer type | Asked when | Report field |
| --- | --- | --- | --- | --- |
| C1 | When did it happen? | Buttons: Before, 1st half, Half-time, 2nd half, After the match | Always | Timing |
| C2 | What minute? | Number | During play | Narrative |
| C3 | Reason for the send-off? | Buttons (IFAB Law 12): Serious foul play, Violent conduct, Spitting/biting, DOGSO handball, DOGSO foul, Offensive/insulting/abusive language or gestures, Second caution | Always | Reason checkbox |
| C4 | Second caution: minute and reason of each yellow? | Buttons (7 caution reasons) + number | C3 = Second caution | Narrative |
| C5 | Describe what happened in 2-3 sentences. | Text or voice note | Always | Narrative |
| C6 | Exact words or gestures used? Quote them as said. | Text | Language/gestures, or abuse | Narrative (ASA requires exact words) |
| C7 | Was anyone injured? | Yes / No + text | SFP or violent conduct | Narrative |
| C8 | Where were you, and was your view clear? | Text (optional) | SFP, VC, DOGSO | Narrative |

## D. After the dismissal

| # | Question | Answer type | Asked when | Report field |
| --- | --- | --- | --- | --- |
| D1 | How did they leave the field? | Buttons: Left immediately, Left after delay, Refused to leave | Always | Conduct after dismissal |
| D2 | Any further misconduct after the card? | Yes / No + text | Always | Conduct after dismissal |
| D3 | Was a match official abused or threatened? | Yes / No | Always | Adds ASA, 72-hour route |
| D4 | Did the match continue or was it abandoned? | Buttons: Completed, Abandoned (minute) | Always | Narrative |

## E. Officials and sign-off

| # | Question | Answer type | Asked when | Report field |
| --- | --- | --- | --- | --- |
| E1 | Assistant referees and 4th official? | Confirm saved names / Edit | Always | Officials |
| E2 | Here's the report. Send, Edit or Cancel? | Buttons | Always, last | Signature (typed name), send |

## As built

`src/referee_report_agent/conversation.py` is the reference. It differs from the tables above where the 2026 form or a phone screen asked for it:

- A2 to A4 are one card with a button to change each field. Only a missing date, team, game number, age group or division is asked separately.
- B1 and B2: the red cards found on the sheet are offered first. A name or ID missing from the card entry is looked up on the roster by jersey number, and the referee confirms it.
- C3 has the nine reasons on the 2026 form. "Other team-official offence" is only offered for non-players.
- C5 offers a ready-made description when `config/narrative_templates.yaml` has one for the chosen reason (boarding so far). The teams, and the minute or how the contact was judged, are filled in; the referee taps "Use this text" or types their own. A template that uses `{contact}` first asks: careless, reckless or serious foul play.
- D1 and D2 use the form's four choices, and more than one can be ticked. Details are asked for further misconduct or coming back at the end.
- E3 has a separate button to get the PDF without emailing it.
- After a report is approved, another dismissal from the same game can be reported without repeating the match details.
- The pitch diagram and "team defending this side" on page 2 are left empty.
