from config import Config
from gcalendar import GoogleCalendarClient
from logger import logger
from models import Event
from timetree import TimeTree


EXPECTED_CALENDAR_COUNT = 3
ENABLE_DELETIONS = False


def _private_properties(google_event):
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
            "Unexpected calendar count. Sync stopped for safety."
        )

    source_events = {}
    calendar_names = {}

    for metadata in calendars:

        calendar_code = metadata["alias_code"]
        calendar_name = metadata["name"]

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

        recurring_count = sum(
            bool(event.recurrences)
            for event in events.values()
        )

        logger.info(
            "Calendar %s: %d events, %d recurring series",
            calendar_name,
            len(events),
            recurring_count,
        )

    logger.info(
        "Total TimeTree events: %d",
        sum(len(events) for events in source_events.values()),
    )

    google = GoogleCalendarClient()

    logger.info("Connected to Google Calendar")

    google_events = google.list_events(
        Config.GOOGLE_CALENDAR_ID
    )

    google_event_map = {}
    legacy_event_map = {}

    for google_event in google_events:

        props = _private_properties(google_event)

        timetree_id = props.get("timetree_id")
        sync_source = props.get("sync_source")
        calendar_code = props.get("timetree_calendar_code")

        if not timetree_id:
            continue

        if (
            sync_source == Event.SYNC_SOURCE
            and calendar_code in source_events
        ):
            key = (calendar_code, str(timetree_id))

            google_event_map.setdefault(
                key, []
            ).append(google_event)

        elif (
            sync_source is None
            and calendar_code is None
        ):
            legacy_event_map.setdefault(
                str(timetree_id), []
            ).append(google_event)

    created_count = 0
    updated_count = 0
    skipped_count = 0
    deleted_count = 0
    recurring_count = 0
    failed_count = 0

    for calendar_code, events in source_events.items():

        calendar_name = calendar_names[calendar_code]

        logger.info(
            "Synchronizing calendar: %s",
            calendar_name,
        )

        for event_id, event in events.items():

            key = (calendar_code, str(event_id))

            matches = google_event_map.get(key, [])

            if not matches and str(event_id) in legacy_event_map:

                owners = [
                    code
                    for code, items in source_events.items()
                    if event_id in items
                ]

                if owners == [calendar_code]:
                    matches = legacy_event_map.pop(
                        str(event_id)
                    )

            try:

                if event.recurrences:
                    recurring_count += 1

                payload = event.to_google(calendar_code)

                if not matches:

                    google.create_event(
                        Config.GOOGLE_CALENDAR_ID,
                        payload,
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
                        payload,
                    )

                    updated_count += 1

                else:
                    skipped_count += 1

            except Exception as exc:

                failed_count += 1

                logger.error(
                    "Event sync failed in calendar %s: %s",
                    calendar_name,
                    type(exc).__name__,
                )

                response = getattr(exc, "resp", None)

                if response is not None:
                    logger.error(
                        "HTTP status: %s",
                        getattr(response, "status", "unknown"),
                    )

    logger.info(
        "Safety mode: deletions disabled"
    )

    logger.info(
        "Recurring series processed: %d",
        recurring_count,
    )

    logger.info(
        "Sync complete: created=%d updated=%d "
        "deleted=%d skipped=%d failed=%d",
        created_count,
        updated_count,
        deleted_count,
        skipped_count,
        failed_count,
    )

    if failed_count:
        raise RuntimeError(
            f"{failed_count} events failed to synchronize."
        )
