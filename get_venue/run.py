#!/usr/bin/env -S uv run
# /// script
# dependencies = ["httpx"]
# ///

"""Return the parts of a Treatwell venue that an assistant needs for booking."""

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import treatwell_api


def main() -> None:
    """Fetch the venue and print a summary of it."""
    params = json.load(sys.stdin)
    with treatwell_api.anonymous_client() as client:
        venue = treatwell_api.request(
            client, "GET", f"/api/v1/venue/{params['venue_id']}"
        )
    json.dump(summarise(venue), sys.stdout, ensure_ascii=False)


def summarise(venue: dict[str, Any]) -> dict[str, Any]:
    """Keep the fields the assistant would mention, and drop the marketing material."""
    summary: dict[str, Any] = {"venue_id": venue["id"], "name": venue["name"]}

    address = venue.get("location", {}).get("address", {})
    if address.get("addressLines"):
        summary["address_lines"] = address["addressLines"]

    phone = venue.get("contact", {}).get("phone")
    if phone:
        summary["phone"] = phone

    # Closed days have no from/to, and echoing nulls for them only adds noise.
    opening_hours = []
    for hours in venue.get("openingHours") or []:
        entry = {"day": hours["dayOfWeek"], "open": hours["open"]}
        if hours["open"]:
            entry["from"] = hours["from"]
            entry["to"] = hours["to"]
        opening_hours.append(entry)
    summary["opening_hours"] = opening_hours

    # Booking needs the numeric ids, while the category groups tell the
    # assistant which specialist to ask for (a massage vs. a facial).
    staff = []
    for employee in venue.get("employees") or []:
        person = {"employee_id": employee["id"], "name": employee["name"]}
        if employee.get("title"):
            person["title"] = employee["title"]
        person["treatment_category_groups"] = [
            group["name"] for group in employee.get("treatmentCategoryGroups") or []
        ]
        staff.append(person)
    summary["staff"] = staff

    return summary


main()
