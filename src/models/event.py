from dataclasses import dataclass, field
from datetime import datetime, timezone, time
from typing import ClassVar
from zoneinfo import ZoneInfo
import re


@dataclass
class Event:
    SYNC_SOURCE: ClassVar[str] = "timetree-sync-action"

    id: str
    title: str
    start: datetime
    end: datetime
    all_day: bool
    location: str | None = None
    description: str | None = None
    recurrences: list[str] = field(default_factory=list)

    @classmethod
    def from_timetree(cls, event: dict):
        start_tz = ZoneInfo(event["start_timezone"])
        end_tz = ZoneInfo(event["end_timezone"])

        return cls(
            id=event["id"],
            title=event["title"],
            start=datetime.fromtimestamp(
                event["start_at"] / 1000,
                tz=start_tz,
            ),
            end=datetime.fromtimestamp(
                event["end_at"] / 1000,
                tz=end_tz,
            ),
            all_day=event["all_day"],
            location=event.get("location") or None,
            description=event.get("note") or None,
            recurrences=event.get("recurrences") or [],
        )

    def _google_recurrences(self) -> list[str]:
        rules = []

        for rule in self.recurrences:

            if not self.all_day and rule.startswith("RRULE:"):

                def convert_until(match):
                    date = datetime.strptime(
                        match.group(1), "%Y%m%d"
                    ).date()

                    until = datetime.combine(
                        date,
                        time(23, 59, 59),
                        tzinfo=self.start.tzinfo,
                    )

                    return "UNTIL=" + until.astimezone(
                        timezone.utc
                    ).strftime("%Y%m%dT%H%M%SZ")

                rule = re.sub(
                    r"UNTIL=(\d{8})(?=;|$)",
                    convert_until,
                    rule,
                )

            rules.append(rule)

        return rules

    @staticmethod
    def _normalize_recurrences(rules):
        normalized = set()

        for rule in rules or []:

            rule = rule.strip()

            if ":" not in rule:
                normalized.add(rule)
                continue

            header, value = rule.split(":", 1)

            header_parts = header.split(";")
            kind = header_parts[0].upper()

            header = ";".join(
                [kind] + sorted(header_parts[1:])
            )

            if kind in ("RRULE", "EXRULE"):

                parts = []

                for part in value.split(";"):

                    if "=" not in part:
                        parts.append(part)
                        continue

                    key, val = part.split("=", 1)
                    key = key.upper()
                    val = val.upper()

                    if key == "INTERVAL" and val == "1":
                        continue

                    if key == "WKST" and val == "MO":
                        continue

                    if "," in val:
                        val = ",".join(
                            sorted(val.split(","))
                        )

                    parts.append(f"{key}={val}")

                normalized.add(
                    header + ":" + ";".join(sorted(parts))
                )

            elif kind in ("EXDATE", "RDATE"):

                for date in value.split(","):
                    normalized.add(
                        header + ":" + date.strip()
                    )

            else:
                normalized.add(rule)

        return normalized

    @staticmethod
    def _normalize_datetime(value):

        if not value:
            return None

        if "date" in value:
            return ("date", value["date"])

        if "dateTime" in value:

            dt = datetime.fromisoformat(
                value["dateTime"].replace("Z", "+00:00")
            )

            if dt.tzinfo is None:

                tz = value.get("timeZone")

                if not tz:
                    return ("raw", value["dateTime"])

                dt = dt.replace(tzinfo=ZoneInfo(tz))

            return (
                "datetime",
                dt.astimezone(timezone.utc).isoformat(),
            )

        return None

    def to_google(self, calendar_code: str) -> dict:

        event = {
            "summary": self.title,
            "extendedProperties": {
                "private": {
                    "sync_source": self.SYNC_SOURCE,
                    "timetree_calendar_code": calendar_code,
                    "timetree_id": self.id,
                }
            },
        }

        if self.all_day:

            event["start"] = {
                "date": self.start.strftime("%Y-%m-%d"),
            }

            event["end"] = {
                "date": self.end.strftime("%Y-%m-%d"),
            }

        else:

            event["start"] = {
                "dateTime": self.start.isoformat(),
                "timeZone": str(self.start.tzinfo),
            }

            event["end"] = {
                "dateTime": self.end.isoformat(),
                "timeZone": str(self.end.tzinfo),
            }

        if self.recurrences:
            event["recurrence"] = self._google_recurrences()

        if self.location:
            event["location"] = self.location

        if self.description:
            event["description"] = self.description

        return event

    def equals_google(
        self,
        google_event: dict,
        calendar_code: str,
    ) -> bool:

        google = self.to_google(calendar_code)

        same_times = (
            self._normalize_datetime(google.get("start"))
            == self._normalize_datetime(
                google_event.get("start")
            )
            and self._normalize_datetime(google.get("end"))
            == self._normalize_datetime(
                google_event.get("end")
            )
        )

        same_timezones = True

        if not self.all_day:

            same_timezones = (
                google["start"].get("timeZone")
                == google_event.get("start", {}).get("timeZone")
                and google["end"].get("timeZone")
                == google_event.get("end", {}).get("timeZone")
            )

        same_recurrences = (
            self._normalize_recurrences(
                google.get("recurrence")
            )
            == self._normalize_recurrences(
                google_event.get("recurrence")
            )
        )

        return (
            google.get("summary")
            == google_event.get("summary")
            and (google.get("location") or "")
            == (google_event.get("location") or "")
            and (google.get("description") or "")
            == (google_event.get("description") or "")
            and same_times
            and same_timezones
            and same_recurrences
        )
