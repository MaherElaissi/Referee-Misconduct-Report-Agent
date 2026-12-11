"""Check config/leagues.yaml and that every league's form PDF is in forms/.

Usage: python scripts/check_config.py
"""

import sys

from referee_report_agent.leagues import load_leagues
from referee_report_agent.settings import get_settings


def main() -> int:
    settings = get_settings()
    config = load_leagues(settings.leagues_file)
    problems = 0
    for key, league in config.leagues.items():
        form = config.form_path(key, settings.forms_dir)
        status = "ok" if form.exists() else "MISSING FORM"
        problems += not form.exists()
        print(f"{key:10} {status:12} {league.deadline_hours:>3}h  to={', '.join(league.to)}  form={form.name}")
    print(f"official abuse: {config.official_abuse.deadline_hours}h  to={', '.join(config.official_abuse.to)}")
    if config.test_recipient:
        print(f"TEST MODE: every report goes only to {config.test_recipient}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
