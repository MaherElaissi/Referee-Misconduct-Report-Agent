# Architecture

```mermaid
flowchart LR
    R[Referee on Telegram] -- gamesheet file --> B[Bot service<br/>python-telegram-bot]
    B -- image --> AI[Vision AI<br/>Gemini reads, Claude checks]
    AI -- JSON --> V[Validation<br/>ID format, 2nd caution, roster]
    V --> Q[Question loop<br/>buttons, one at a time]
    Q --> P[PDF fill + preview<br/>pypdf]
    P -- PNG preview --> S{Referee taps Send?}
    S -- Edit --> Q
    S -- Cancel --> D[Draft saved]
    S -- Send --> G[Gmail API<br/>from referee, CC referee]
    G --> L[League inbox<br/>from leagues.yaml]
    G -. logged .-> A[(Audit store<br/>photo, JSON, PDF hash, message ID)]
```

## Components

| Component | Module (planned) | Responsibility |
| --- | --- | --- |
| Channel | `src/referee_report_agent/telegram_bot.py` | Receive files, ask questions, show preview, allow-list |
| Extraction | `preprocessing.py`, `extraction.py` | Preprocess image, call vision model, return validated schema |
| Schema | `models.py` | Pydantic models with value/confidence/illegible/source per field |
| Validation | `validation.py` | Rules that turn doubts into questions |
| Conversation | `conversation.py`, `report_chat.py` | What to ask next and the resulting report; showing it in Telegram |
| PDF | `pdf.py` | Map, fill, flatten, preview |
| Email | `mailer.py` | Gmail API send, SMTP fallback |
| Routing | `leagues.py` | Recipients, deadlines, form per league |
| Dashboard | `activity.py`, `diagnosis.py`, `dashboard.py` | Record each sheet's outcome and the log, explain what is blocking, local web page |
| Audit | `audit.py` | SQLite records, file storage, retention |

Keep the core channel-agnostic: `image -> confirmed JSON -> PDF -> email`, so WhatsApp or a web form can be added later without a rewrite.

## Rules that are enforced in code

- No email without an explicit Send on the final preview.
- The AI may return null; it never fills a value it cannot read.
- Only allow-listed Telegram user IDs are served.
- The webhook replies immediately; AI, PDF and email run in a background task.

Full design: the "Referee Misconduct Report Bot: High-Level Design" doc.
