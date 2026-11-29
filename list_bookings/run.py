#!/usr/bin/env -S uv run
# /// script
# dependencies = ["httpx"]
# ///

"""List the logged-in account's Treatwell Greece bookings."""

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import treatwell_api


def main() -> None:
    """Fetch the compact bookings list and print one entry per booking."""
    params = json.load(sys.stdin)
    past = bool(params.get("past", False))

    client, _ = treatwell_api.authenticated_client()
    with client:
        treatwell_api.check_session(client)
        data = treatwell_api.request(
            client, "GET", "/account-api/api/v1/me/orders/compact"
        )
    json.dump(summarise(data, past), sys.stdout, ensure_ascii=False)


def summarise(data: dict[str, Any], past: bool) -> dict[str, Any]:
    """Return one entry per booking, with its services nested inside.

    The order token acts on the whole booking, so services must stay grouped;
    flattening them into one row per service would suggest each has its own
    token. The order-level status is always "complete", so the appointment
    status from each service is the one that says whether the booking stands.
    """
    bookings = []
    key = "pastBookings" if past else "upcomingBookings"
    for booking in data.get(key) or []:
        items = booking["items"]
        venue = items[0]["data"]["venue"]
        summary: dict[str, Any] = {
            "reference": booking["reference"],
            "venue_id": venue["id"],
            "venue": venue["name"],
            "price": booking["totalPrice"],
            "is_manageable": booking["isManageable"],
            "services": [summarise_service(item) for item in items],
        }
        # Past bookings cannot be cancelled or moved, so their tokens would only
        # invite the assistant to try.
        if not past:
            token = treatwell_api.order_token(booking)
            if token:
                summary["order_token"] = token
        bookings.append(summary)
    return {"bookings": bookings}


def summarise_service(item: dict[str, Any]) -> dict[str, Any]:
    """Return one booked service's time, status and staff member."""
    appointment = item["data"]["appointment"]
    service: dict[str, Any] = {
        "service": item["name"],
        "start": appointment["startDateTime"],
        "end": appointment["endDateTime"],
        "status": appointment["status"],
    }
    employee = (appointment.get("employee") or {}).get("name")
    if employee:
        service["employee"] = employee
    return service


main()
