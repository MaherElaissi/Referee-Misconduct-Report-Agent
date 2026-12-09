"""Start the bot: python -m referee_report_agent"""

from .settings import get_settings
from .telegram_bot import run

if __name__ == "__main__":
    run(get_settings())
