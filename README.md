# Referee Misconduct Report Agent

A Telegram bot that turns a photo of a soccer gamesheet into a referee-approved misconduct report PDF and emails it to the league.

> Status: **planning**. No application code yet. See [ROADMAP.md](ROADMAP.md) for every step.

## How it works

1. The referee sends the gamesheet to the bot **as a file** (not a compressed photo).
2. A vision model (Gemini 3.8 Flash, checked by Claude) reads it into JSON: game, teams, players, cautions, send-offs. Unreadable values are flagged, never guessed.
3. The bot validates the data (ID format, second-caution logic, roster) and asks only about gaps or doubtful values, one button question at a time. See [docs/question-script.md](docs/question-script.md).
4. It fills and flattens the Alberta Soccer fillable misconduct PDF and shows a preview.
5. **Nothing is sent until the referee taps Send.** The PDF goes from the referee's own Gmail to the league, CC the referee.
6. Every report is logged: photo, extracted and confirmed JSON, PDF hash, Gmail message ID.

See [docs/architecture.md](docs/architecture.md) for the components.

## Stack

| Layer | Choice |
| --- | --- |
| Messaging | Telegram Bot API, python-telegram-bot 22.x |
| Vision AI | Gemini 3.8 Flash (paid tier), Claude Sonnet 5.5 as second reader |
| PDF | pypdf (fill + flatten), pypdfium2 (preview) |
| Email | Gmail API, `gmail.send` scope (SMTP app password fallback) |
| Storage | SQLite + files locally; Cloud Storage/Blob in a Canadian region when deployed |
| Hosting | Laptop (polling) for the MVP, then Cloud Run or Azure Functions |

Expected cost: about US$0-2 per month at 20-40 reports.

## Repository layout

```
docs/            design notes, question script, tasks.yaml (the plan)
config/          leagues.example.yaml, asa_field_map.yaml (later)
forms/           the ASA fillable PDF (download, not committed)
scripts/         roadmap/issue generators, PDF field lister
src/             application code (to come)
tests/           tests; fixtures/gamesheets is gitignored (contains minors' data)
```

## Development setup

```bash
python -m venv .venv
.venv\Scripts\activate                          # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
pre-commit install                              # ruff + a hook that blocks gamesheets, PDFs and secrets
copy .env.example .env                          # then fill in keys (T09-T12)
copy config\leagues.example.yaml config\leagues.yaml   # then fill in (T01-T03)
python scripts/check_config.py                  # checks leagues.yaml and that each form PDF is in forms/
ruff check . && pytest
```

To run the bot on Windows, double-click `scripts\start_bot.cmd` (or a desktop shortcut to it). This opens the dashboard too. To let it email reports, follow [docs/gmail-setup.md](docs/gmail-setup.md) once. Elsewhere: `python -m referee_report_agent`. Run only one copy at a time.

To see what happened to each gamesheet, the log and what needs fixing, double-click `scripts\start_dashboard.cmd` (or run `python -m referee_report_agent.dashboard`) to open a page in your browser. It is only reachable from this computer and shows no player names or IDs.

## Working with the plan

```bash
python scripts/build_roadmap.py                 # regenerate ROADMAP.md from docs/tasks.yaml
python scripts/sync_issues.py OWNER/REPO        # create labels, milestones and issues (needs gh auth)
python scripts/list_pdf_fields.py forms/asa_misconduct_2026.pdf
```

## Privacy

Gamesheets contain minors' names and registration IDs. Never commit real gamesheets, PDFs or `.env`. See [docs/privacy.md](docs/privacy.md).
