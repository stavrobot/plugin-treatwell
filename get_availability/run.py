#!/usr/bin/env -S uv run
# /// script
# dependencies = ["httpx"]
# ///

"""Return free start times for a new Treatwell booking, or for moving a booking."""

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import treatwell_api


def main() -> None:
    """Validate the mode, fetch availability and print the free times."""
    params = json.load(sys.stdin)
    start_date = required_start_date(params)
    employee_id = params.get("employee_id")
    order_token = params.get("order_token")
    venue_id = params.get("venue_id")
    option_id = params.get("option_id")

    rescheduling = order_token is not None
    booking = venue_id is not None or option_id is not None
    if rescheduling == booking:
        treatwell_api.fail(
            "Use exactly one mode: venue_id and option_id to find times for a "
            "new booking, or order_token to move an existing booking."
        )
    if booking and (venue_id is None or option_id is None):
        treatwell_api.fail(
            "Finding times for a new booking needs both venue_id and option_id. "
            "Call get_menu with the venue_id to get option IDs."
        )

    with treatwell_api.anonymous_client() as client:
        if rescheduling:
            payload = reschedule_availability(client, order_token, start_date)
        else:
            payload = booking_availability(client, venue_id, option_id, start_date)

    json.dump(summarise(payload, employee_id), sys.stdout, ensure_ascii=False)


def required_start_date(params: dict[str, Any]) -> str:
    """Return the start date, after checking it is a plain YYYY-MM-DD date."""
    start_date = params.get("start_date")
    if not start_date:
        treatwell_api.fail("start_date is required, as YYYY-MM-DD.")
    try:
        date.fromisoformat(start_date)
    except ValueError:
        treatwell_api.fail(f"start_date '{start_date}' is not a YYYY-MM-DD date.")
    return start_date


def booking_availability(
    client: httpx.Client, venue_id: int, option_id: str, start_date: str
) -> dict[str, Any]:
    """Fetch availability for a new booking, looking up the service behind the option.

    Availability is requested per menu item (the service the user sees as a
    treatment) plus the chosen option, but the option ID on its own does not
    say which service it belongs to, hence the menu lookup.
    """
    menu = treatwell_api.request(client, "GET", f"/api/v1/venue/{venue_id}/menu")
    menu_item_id = treatwell_api.menu_item_for_option(menu, option_id)
    if menu_item_id is None:
        treatwell_api.fail(
            f"Option {option_id} is not in the menu for venue {venue_id}. Call "
            f"get_menu with venue_id {venue_id} to get valid option IDs."
        )
    services = [{"menuItemId": menu_item_id, "optionIds": [option_id]}]
    params = {
        "venueId": venue_id,
        "proposedServices": json.dumps(services, separators=(",", ":")),
        "startDate": start_date,
    }
    return treatwell_api.request(
        client, "GET", "/datetime-ui/api/availability", params=params
    )


def reschedule_availability(
    client: httpx.Client, order_token: str, start_date: str
) -> dict[str, Any]:
    """Fetch the times an existing booking can move to, using its order token."""
    response = client.get(
        "/datetime-ui/api/reschedule",
        params={"token": order_token, "startDate": start_date},
    )
    # Treatwell reports an unknown token as a missing internal endpoint, which
    # would read like a plugin bug to the user. It is usually a token from an
    # old link.
    if response.status_code == 404:
        treatwell_api.fail(
            "Treatwell does not recognise this order token, so the booking's "
            "reschedule link is invalid or has expired. Get a fresh token with "
            "list_bookings."
        )
    return treatwell_api.check_response(response)


def summarise(payload: dict[str, Any], employee_id: int | None) -> dict[str, Any]:
    """Return the days that have free times, with who is free at each time."""
    employee_names = {
        employee["id"]: employee["name"]
        for employee in (payload.get("employees") or {}).values()
    }

    days = []
    for day in (payload.get("days") or {}).values():
        times = []
        for slot in day.get("times") or []:
            available = slot["employeeIds"]
            if employee_id is not None and employee_id not in available:
                continue
            times.append(
                {
                    "start_time": slot["startTime"],
                    "employees": [
                        {
                            "employee_id": available_id,
                            "name": employee_names.get(available_id),
                        }
                        for available_id in available
                    ],
                }
            )
        if times:
            days.append({"date": day["date"], "times": times})

    # The covered range is the only way to tell "venue fully booked that day"
    # from "the venue does not take bookings that far ahead yet".
    summary: dict[str, Any] = {
        "first_included_date": payload["firstIncludedDate"],
        "last_included_date": payload["lastIncludedDate"],
        "days": days,
    }
    if employee_id is not None:
        summary["employee_id"] = employee_id
    return summary


main()
