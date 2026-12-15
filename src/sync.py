
from config import Config
from gcalendar import GoogleCalendarClient
from logger import logger
from models import Event
from timetree import TimeTree


# Keep deletions disabled until all calendars are verified.
ENABLE_DELETIONS = False
EXPECTED_CALENDAR_COUNT = 3


def _private_properties(google_event: dict) -> dict:
    return google_event.get(
        "extendedProperties", {}
    ).get("private", {})


def sync():
    client = TimeTree()

    client.login(
        Config.TIMETREE_EMAIL,
        Config.TIMETREE_PASSWORD,
    )

    calendars = client.get_calendars()

    logger.info(
        "Found %d active TimeTree calendars",
        len(calendars),
    )

    if len(calendars) != EXPECTED_CALENDAR_COUNT:
        raise RuntimeError(
            "Unexpected number of TimeTree calendars. "
            "Sync stopped for safety."
        )

    source_events = {}
    calendar_names = {}

    for metadata in calendars:

        calendar_code = metadata["alias_code"]

        calendar_name = (
            metadata.get("name")
            or metadata.get("title")
            or calendar_code
        )

        calendar_names[calendar_code] = calendar_name

        logger.info(
            "Reading TimeTree calendar: %s",
            calendar_name,
        )

        calendar = client.get_calendar(calendar_code)

        raw_events = client.get_events(calendar)

        events = {
            event.id: event
            for event in (
                Event.from_timetree(raw)
                for raw in raw_events
            )
        }

        source_events[calendar_code] = events

        logger.info(
            "Calendar %s: %d events",
            calendar_name,
            len(events),
        )

    logger.info(
        "Total TimeTree events: %d",
        sum(len(events) for events in source_events.values()),
    )

    google = GoogleCalendarClient()

    logger.info("Connected to Google Calendar")

    google_events = google.list_events(
        Config.GOOGLE_CALENDAR_ID,
    )

    google_event_map = {}
    legacy_event_map = {}

    for google_event in google_events:

        props = _private_properties(google_event)

        timetree_id = props.get("timetree_id")

        if not timetree_id:
            continue

        sync_source = props.get("sync_source")

        calendar_code = props.get(
            "timetree_calendar_code"
        )

        if (
            sync_source == Event.SYNC_SOURCE
            and calendar_code in source_events
        ):
            key = (calendar_code, timetree_id)

            google_event_map.setdefault(
                key, []
            ).append(google_event)

        elif (
            sync_source is None
            and calendar_code is None
        ):
            legacy_event_map.setdefault(
                timetree_id, []
            ).append(google_event)

    created_count = 0
    updated_count = 0
    deleted_count = 0
    skipped_count = 0

    for calendar_code, events in source_events.items():

        calendar_name = calendar_names[calendar_code]

        logger.info(
            "Synchronizing calendar: %s",
            calendar_name,
        )

        for event_id, event in events.items():

            key = (calendar_code, event_id)

            matches = google_event_map.get(key, [])

            if not matches and event_id in legacy_event_map:

                owners = [
                    code
                    for code, items in source_events.items()
                    if event_id in items
                ]

                if owners == [calendar_code]:
                    matches = legacy_event_map.pop(
                        event_id
                    )

            if not matches:

                google.create_event(
                    Config.GOOGLE_CALENDAR_ID,
                    event.to_google(calendar_code),
                )

                created_count += 1
                continue

            google_event = matches[0]
            props = _private_properties(google_event)

            needs_marker_migration = (
                props.get("sync_source")
                != Event.SYNC_SOURCE
                or props.get("timetree_calendar_code")
                != calendar_code
            )

            if (
                needs_marker_migration
                or not event.equals_google(
                    google_event,
                    calendar_code,
                )
            ):

                google.update_event(
                    Config.GOOGLE_CALENDAR_ID,
                    google_event["id"],
                    event.to_google(calendar_code),
                )

                updated_count += 1

            else:
                skipped_count += 1

            if ENABLE_DELETIONS:

                for duplicate in matches[1:]:

                    google.delete_event(
                        Config.GOOGLE_CALENDAR_ID,
                        duplicate["id"],
                    )

                    deleted_count += 1

    if ENABLE_DELETIONS:

        for key, matches in google_event_map.items():

            calendar_code, event_id = key

            if event_id in source_events[calendar_code]:
                continue

            if not source_events[calendar_code]:
                logger.warning(
                    "Empty source calendar; deletion skipped"
                )
                continue

            for google_event in matches:

                google.delete_event(
                    Config.GOOGLE_CALENDAR_ID,
                    google_event["id"],
                )

                deleted_count += 1

    else:
        logger.info(
            "Safety mode: deletions disabled"
        )

    logger.info(
        "Sync complete: created=%d updated=%d "
        "deleted=%d skipped=%d",
        created_count,
        updated_count,
        deleted_count,
        skipped_count,
    )
