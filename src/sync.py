from config import Config
from logger import logger
from timetree import TimeTree


def sync():
    client = TimeTree()

    client.login(
        Config.TIMETREE_EMAIL,
        Config.TIMETREE_PASSWORD,
    )

    calendars = client.get_calendars()

    logger.info("Available TimeTree calendars:")

    for calendar in calendars:
        logger.info(
            "Calendar: %s | code=%s",
            calendar.get("name"),
            calendar.get("alias_code"),
        )

    raise RuntimeError(
        "Calendar list printed above. Use the correct alias_code "
        "for TIMETREE_CALENDAR_CODE."
    )
