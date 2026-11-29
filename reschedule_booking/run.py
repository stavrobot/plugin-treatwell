#!/usr/bin/env -S uv run
# /// script
# dependencies = ["httpx"]
# ///

"""Move a Treatwell Greece booking to another date and time."""

import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import treatwell_api


def main() -> None:
    """Reschedule every service on the booking and print the new start."""
    params = json.load(sys.stdin)
    order_token = required_order_token(params)
    booking_date = required_date(params)
    booking_time = required_time(params)
    employee_id = params.get("employee_id")

    # The management token is enough on its own, so this needs no login cookie.
    with treatwell_api.anonymous_client() as client:
        booking = treatwell_api.request(
            client,
            "GET",
            "/datetime-ui/api/reschedule",
            params={"token": order_token, "startDate": booking_date},
        )
        moved = treatwell_api.request(
            client,
            "POST",
            "/datetime-ui/api/reschedule",
            params={"token": order_token},
            json=reschedule_entries(
                booking["services"], booking_date, booking_time, employee_id
            ),
        )
    json.dump(
        {"start_date": moved["startDate"], "start_time": moved["startTime"]},
        sys.stdout,
        ensure_ascii=False,
    )


def required_order_token(params: dict[str, Any]) -> str:
    """Return the token, after checking the caller actually passed one."""
    token = params.get("order_token")
    if not token:
        treatwell_api.fail("order_token is required. Call list_bookings to get it.")
    return token


def required_date(params: dict[str, Any]) -> str:
    """Return the date, after checking it is a plain YYYY-MM-DD date."""
    value = params.get("date")
    if not value:
        treatwell_api.fail("date is required, as YYYY-MM-DD.")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        treatwell_api.fail(f"date '{value}' is not a YYYY-MM-DD date.")


def required_time(params: dict[str, Any]) -> str:
    """Return the time as HH:MM, which is the format the reschedule API wants."""
    value = params.get("time")
    if not value:
        treatwell_api.fail("time is required, as HH:MM.")
    try:
        return datetime.strptime(value, "%H:%M").strftime("%H:%M")
    except ValueError:
        treatwell_api.fail(f"time '{value}' is not an HH:MM time.")


def reschedule_entries(
    services: list[dict[str, Any]],
    booking_date: str,
    booking_time: str,
    employee_id: int | None,
) -> list[dict[str, Any]]:
    """Build one move per service, since a booking can contain several.

    The token identifies the booking, whose services each carry the menu item
    and option IDs that the availability and reschedule endpoints use.
    """
    entries = []
    for service in services:
        entry: dict[str, Any] = {
            "date": booking_date,
            "time": booking_time,
            "menuItemId": service["id"],
            "optionIds": service["skuIds"],
        }
        if employee_id is not None:
            entry["employeeId"] = {"id": employee_id}
        entries.append(entry)
    return entries


main()
