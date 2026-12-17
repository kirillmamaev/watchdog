"""Entry point: python -m mamaev_watchdog"""

import logging
import os
import sys

from telegram.error import InvalidToken

from mamaev_watchdog.bot import build_application
from mamaev_watchdog.camera import CameraManager
from mamaev_watchdog.config import ConfigError, load_config

POLL_TIMEOUT_S = 30


def main() -> int:
    try:
        config = load_config(os.environ)
    except ConfigError as error:
        print(f"Config error: {error}", file=sys.stderr)
        return 2

    # journald adds timestamps, so the format leaves them out.
    logging.basicConfig(level=config.log_level, format="%(levelname)s %(name)s: %(message)s")
    # httpx logs request URLs, which contain the bot token, and python-telegram-bot logs the
    # API URL (with the token) and full replies at DEBUG. Keep them quiet even at DEBUG.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("telegram").setLevel(
        max(logging.INFO, logging.getLevelName(config.log_level))
    )

    camera = CameraManager(
        config.night_lux_threshold,
        tuning_file=config.camera_tuning,
        night_long_exposure=config.night_long_exposure,
    )
    try:
        # bootstrap_retries=-1 keeps retrying until the network is up at boot.
        build_application(config, camera).run_polling(
            timeout=POLL_TIMEOUT_S,
            allowed_updates=["message", "callback_query"],
            bootstrap_retries=-1,
        )
    except InvalidToken:
        # The library's message contains the token, so don't print it.
        print("Config error: WATCHDOG_BOT_TOKEN was rejected by Telegram", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
