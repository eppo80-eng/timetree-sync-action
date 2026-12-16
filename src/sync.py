
from config import Config
from gcalendar import GoogleCalendarClient
from logger import logger
from models import Event
from timetree import TimeTree

EXPECTED_CALENDAR_COUNT = 3

ENABLE_DELETIONS = False
MAX_DELETIONS_PER_RUN = 10
MAX_DELETION_PERCENT = 5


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
            str(event.id): event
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

    if len(source_events) != EXPECTED_CALENDAR_COUNT:
        raise RuntimeError(
            "Unexpected unique calendar count."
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

        if google_event.get("recurringEventId"):
            continue

        if google_event.get("status") == "cancelled":
            continue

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

            key = (calendar_code, event_id)

            matches = google_event_map.get(key, [])

            if not matches and event_id in legacy_event_map:

                owners = [
                    code
                    for code, items in source_events.items()
                    if event_id in items
                ]

                if owners == [calendar_code]:
                    matches = legacy_event_map.pop(event_id)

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

            except Exception as exc:  # noqa: BLE001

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

    deletion_candidates = []
    safety_reasons = []

    if failed_count:
        safety_reasons.append(
            "One or more events failed to synchronize."
        )

    for calendar_code, events in source_events.items():

        calendar_name = calendar_names[calendar_code]

        if not events:
            safety_reasons.append(
                f"Empty source calendar: {calendar_name}"
            )

        managed_count = 0
        calendar_candidates = []

        for key, matches in google_event_map.items():

            owner_code, event_id = key

            if owner_code != calendar_code:
                continue

            managed_count += len(matches)

            if event_id not in events:

                for google_event in matches:

                    calendar_candidates.append(
                        (calendar_code, google_event)
                    )

        candidate_count = len(calendar_candidates)

        deletion_percent = (
            candidate_count / managed_count * 100
            if managed_count
            else 0
        )

        logger.info(
            "Deletion check %s: managed=%d candidates=%d",
            calendar_name,
            managed_count,
            candidate_count,
        )

        if deletion_percent > MAX_DELETION_PERCENT:
            safety_reasons.append(
                f"Deletion percentage too high: {calendar_name}"
            )

        deletion_candidates.extend(calendar_candidates)

    candidate_count = len(deletion_candidates)

    if candidate_count > MAX_DELETIONS_PER_RUN:
        safety_reasons.append(
            "Maximum deletions per run exceeded."
        )

    logger.info(
        "Deletion candidates: %d",
        candidate_count,
    )

    for calendar_code, google_event in deletion_candidates:

        logger.info(
            "Deletion candidate: calendar=%s event_id=%s recurring=%s",
            calendar_names[calendar_code],
            google_event["id"],
            bool(google_event.get("recurrence")),
        )

    if safety_reasons:

        for reason in safety_reasons:
            logger.warning(
                "Deletion safety block: %s",
                reason,
            )

    if not ENABLE_DELETIONS:

        logger.info(
            "DRY RUN: deletions disabled. Would delete %d events.",
            candidate_count,
        )

    elif safety_reasons:

        logger.error(
            "Deletions blocked for safety."
        )

    else:

        for calendar_code, google_event in deletion_candidates:

            google.delete_event(
                Config.GOOGLE_CALENDAR_ID,
                google_event["id"],
            )

            deleted_count += 1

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

    if ENABLE_DELETIONS and safety_reasons:
        raise RuntimeError(
            "Deletions blocked by safety checks."
        )
