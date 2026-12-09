# ASA misconduct PDF: field map (task T06)

Form: `forms/asa_misconduct_2026.pdf` (ASA "Misconduct Report fillable 2026"), 2 pages, Letter size, 43 fields.
Generated with `python scripts/list_pdf_fields.py forms/asa_misconduct_2026.pdf`; the meaning of each
generically named field was found from its position on the page.

Every checkbox is on `/Yes`, off `/Off`. Text fields have no length limit set.

## Page 1

### Game

| PDF field | Meaning |
| --- | --- |
| `League` | League |
| `Age Group` | Age group |
| `Division` | Division |
| `Date` | Game date |
| `Start Time` | Kick-off time |
| `End Time` | End time |
| `Venue` | Venue |
| `Home` | Home team |
| `Away` | Away team |

### Dismissed individual

| PDF field | Meaning |
| --- | --- |
| `Check Box1` | Player |
| `Check Box2` | Team official |
| `Check Box3` | Spectator |
| `Name` | Name |
| `ID  or Position Title` | Registration ID, or position title for a team official (note: **two spaces** after `ID`) |
| `Team affiliation` | Team |

### When the incident took place

| PDF field | Meaning |
| --- | --- |
| `Check Box4` | BEFORE the match |
| `Check Box5` | AFTER the match |
| `Check Box6` | DURING the match |

### Reason for dismissal

| PDF field | Meaning |
| --- | --- |
| `Check Box7` | Serious foul play |
| `Check Box8` | Violent conduct (also team officials) |
| `Check Box9` | Biting or spitting (also team officials) |
| `Check Box10` | DOGSO by deliberate handball |
| `Check Box11` | DOGSO by an offence punishable by a free kick |
| `Check Box12` | Offensive, insulting or abusive language and/or actions (also team officials) |
| `Check Box13` | Second caution in the same match (also team officials) |
| `Check Box14` | Boarding (indoor only) |
| `Check Box15` | Other team-official sending-off offence, must be described on page 2 |

### Behaviour after the dismissal

| PDF field | Meaning |
| --- | --- |
| `Check Box16` | Left the field without further incident |
| `Check Box17` | Did not leave immediately, kept disputing the decision |
| `Check Box18` | Committed additional misconduct (describe in report) |
| `Check Box19` | Returned at the end of the game (describe in report) |

## Page 2

| PDF field | Meaning |
| --- | --- |
| `minutes into the game and was as follows` | Minute of the incident |
| `Text1` | Narrative (large box, about 548 x 267 pt) |
| `undefined` | Team defending the **left** half of the pitch diagram |
| `Team Defending This Side` | Team defending the **right** half |
| `undefined_2` | Small box inside the left goal area of the diagram; purpose unclear, leave empty |
| `undefined_3` | Small box inside the right goal area; purpose unclear, leave empty |
| `Referees Name Print` | Referee's name |
| `Name of official who prepared report` | Name of whoever prepared the report (typed signature) |
| `Date_2` | Report date |
| `Assistant Referee 1 Print` | AR1 |
| `Assistant Referee 2 Print` | AR2 |
| `4th Official Print` | Fourth official |

## Notes for the build

- The form has one dismissed person per report, so a game with two send-offs needs two PDFs.
- There is no field for the incident's position on the pitch. If it matters, describe it in `Text1`.
- The form's printed note: abuse or threats against an official must reach ASA within 72 hours (3 working days);
  APDL reports within 48 hours of the end of the game.
- Long narratives need handling (task T23): `Text1` is the only free-text field.
