
import json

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
    found = 0

    for metadata in calendars:

        calendar = client.get_calendar(
            metadata["alias_code"]
        )

        logger.info(
            "Checking calendar: %s",
            metadata["name"],
        )

        events = client.get_events(calendar)

        for event in events:

            title = str(event.get("title") or "")

            if "padellen" in title.lower():

                found += 1

                diagnostic = {
                    key: value
                    for key, value in event.items()
                    if any(
                        word in key.lower()
                        for word in (
                            "recurr",
                            "repeat",
                            "rrule",
                            "start",
                            "end",
                            "all_day",
                        )
                    )
                }

                logger.info(
                    "PADEL DIAGNOSTIC:\n%s",
                    json.dumps(
                        diagnostic,
                        indent=2,
                        ensure_ascii=False,
                        default=str,
                    ),
                )

                logger.info(
                    "Available fields: %s",
                    sorted(event.keys()),
                )

    logger.info(
        "Matching events found: %d",
        found,
    )

    logger.info(
        "Diagnostic complete. No Google Calendar changes."
    )
