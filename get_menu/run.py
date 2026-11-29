#!/usr/bin/env -S uv run
# /// script
# dependencies = ["httpx"]
# ///

"""Return a Treatwell venue's bookable services, grouped as the venue lists them."""

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import treatwell_api


def main() -> None:
    """Fetch the venue menu and print the treatments with their options."""
    params = json.load(sys.stdin)
    with treatwell_api.anonymous_client() as client:
        menu = treatwell_api.request(
            client, "GET", f"/api/v1/venue/{params['venue_id']}/menu"
        )
    json.dump(summarise(menu), sys.stdout, ensure_ascii=False)


def summarise(menu: dict[str, Any]) -> dict[str, Any]:
    """Keep the bookable options and drop descriptions and highlight repeats.

    Only menuGroups is walked: highlights are a hand-picked selection of items
    that also appear in a group, so using them would list some services twice.
    """
    groups = []
    for group in menu.get("menuGroups") or []:
        treatments = [
            summarise_treatment(item["data"])
            for item in group.get("menuItems") or []
            if item.get("type") == "treatment"
        ]
        if treatments:
            groups.append({"name": group.get("name", ""), "treatments": treatments})
    return {"groups": groups}


def summarise_treatment(treatment: dict[str, Any]) -> dict[str, Any]:
    """Return a service's ID, name and every variant that can be booked."""
    options = [
        summarise_option(option_group, option)
        for option_group in treatment.get("optionGroups") or []
        for option in option_group.get("options") or []
    ]
    return {
        "menu_item_id": treatment["id"],
        "name": treatment["name"],
        "options": options,
    }


def summarise_option(
    option_group: dict[str, Any], option: dict[str, Any]
) -> dict[str, Any]:
    """Return one bookable variant, with its price, duration and staff."""
    price_range = option["priceRange"]
    option_summary: dict[str, Any] = {
        "option_id": option["id"],
        "name": option["name"],
        "duration_minutes": option["durationMinutes"],
        "price": float(price_range["minSalePriceAmount"]),
    }

    # The group name is the variant ("60 minutes", "Bikini line") and repeats
    # the option name for most venues, so only send it when it adds something.
    if option_group.get("name") != option["name"]:
        option_summary["variant"] = option_group.get("name")

    # A range means the listed price is the cheapest version of this option,
    # which matters when the assistant is asked whether something fits a budget.
    if price_range.get("range"):
        option_summary["price_is_from"] = True

    if option.get("employees"):
        option_summary["employees"] = option["employees"]

    return option_summary


main()
