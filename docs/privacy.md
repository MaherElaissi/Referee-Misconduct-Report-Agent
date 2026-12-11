# Privacy

Gamesheets name minors and show registration IDs. Treat all of it as protected data.

- Paid AI tiers only; no free tier that may use inputs to improve products.
- Send the AI only the gamesheet image.
- AI processing happens in the US; files are stored in a Canadian region. Tell the leagues (task T04).
- Only allow-listed Telegram user IDs are served.
- Reports in progress are saved in `data/drafts/` and deleted when finished, dropped or replaced.
- Retention: photos and raw JSON 90 days; PDFs until season end or as leagues require.
- Secrets live in `.env` locally and a secret manager in the cloud; never in Git.
- Real gamesheets and generated PDFs are never committed (`.gitignore`).

League answers on AI processing and retention: _to be filled in (T03, T04)._
