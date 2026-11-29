#!/usr/bin/env -S uv run
# /// script
# dependencies = ["httpx"]
# ///

"""Book a Treatwell Greece appointment, paid at the venue."""

import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import treatwell_api

# The order lookup only runs after a successful booking, and the runner kills
# the tool at 30 seconds. A slow list call must not turn a created booking into
# an error the assistant would retry, so this request gets a much shorter limit
# than the rest and falls back to a note.
BOOKINGS_LOOKUP_TIMEOUT_SECONDS = 5


def main() -> None:
    """Create the booking and print its reference and management token."""
    params = json.load(sys.stdin)
    venue_id = params["venue_id"]
    option_id = params["option_id"]
    booking_date = required_date(params)
    minutes = required_time_minutes(params)
    employee_id = params.get("employee_id")

    client, itkt = treatwell_api.authenticated_client()
    with client:
        account = treatwell_api.check_session(client)
        offer_id = resolve_offer_id(client, venue_id, option_id)
        basket = request_basket(
            client, venue_id, offer_id, option_id, booking_date, minutes, employee_id
        )
        # Everything the caller needs about the appointment is already in the
        # basket, so build it before ordering. Once the order succeeds nothing
        # below may fail: the booking would exist and a failed tool call would
        # make the assistant book again and create a duplicate.
        summary = summarise_basket(basket)
        order = place_order(
            client,
            itkt,
            account,
            venue_id,
            offer_id,
            option_id,
            booking_date,
            minutes,
            employee_id,
            basket,
        )
        if order is None:
            summary["reference"] = None
            summary["order_token"] = None
            summary["note"] = (
                "Treatwell accepted the order but did not confirm the appointment "
                "normally. Call list_bookings to check whether the booking was "
                "created before trying again, and do not book again blindly."
            )
        else:
            add_management_token(client, summary, order)
    json.dump(summary, sys.stdout, ensure_ascii=False)


def required_date(params: dict[str, Any]) -> str:
    """Return the date, after checking it is a plain YYYY-MM-DD date."""
    value = params.get("date")
    if not value:
        treatwell_api.fail("date is required, as YYYY-MM-DD.")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        treatwell_api.fail(f"date '{value}' is not a YYYY-MM-DD date.")


def required_time_minutes(params: dict[str, Any]) -> int:
    """Return the time as minutes since midnight, which is what checkout wants."""
    value = params.get("time")
    if not value:
        treatwell_api.fail("time is required, as HH:MM.")
    try:
        parsed = datetime.strptime(value, "%H:%M")
    except ValueError:
        treatwell_api.fail(f"time '{value}' is not an HH:MM time.")
    return parsed.hour * 60 + parsed.minute


def resolve_offer_id(client: httpx.Client, venue_id: int, option_id: str) -> int:
    """Turn the option the user chose into the offer ID that checkout expects.

    Checkout addresses the service by its numeric offer ID, while get_menu and
    the user work with option IDs, and an option ID alone does not say which
    service it belongs to. The numeric ID is the TR menu item ID without its
    prefix.
    """
    menu = treatwell_api.request(client, "GET", f"/api/v1/venue/{venue_id}/menu")
    menu_item_id = treatwell_api.menu_item_for_option(menu, option_id)
    if menu_item_id is None:
        treatwell_api.fail(
            f"Option {option_id} is not in the menu for venue {venue_id}. Call "
            f"get_menu with venue_id {venue_id} to get valid option IDs."
        )
    return int(menu_item_id.removeprefix("TR"))


def item_body(
    offer_id: int, option_id: str, employee_id: int | None, fulfillment_key: str
) -> dict[str, Any]:
    """Build one checkout item; the basket and the order use different key names."""
    item: dict[str, Any] = {
        "offerId": offer_id,
        "options": [{"optionId": int(option_id)}],
        fulfillment_key: "APPOINTMENT",
    }
    if employee_id is not None:
        item["employeeId"] = employee_id
    return item


def request_basket(
    client: httpx.Client,
    venue_id: int,
    offer_id: int,
    option_id: str,
    booking_date: str,
    minutes: int,
    employee_id: int | None,
) -> dict[str, Any]:
    """Ask Treatwell to price the appointment, and refuse venues that want prepayment."""
    basket = treatwell_api.request(
        client,
        "POST",
        "/checkout-api/basket",
        json={
            "date": booking_date,
            "time": minutes,
            "venueId": venue_id,
            "items": [item_body(offer_id, option_id, employee_id, "fulfillmentType")],
        },
    )
    # The plugin has no way to take a card payment, so a venue that does not
    # offer pay-at-venue can only be booked on the website.
    if "PAY_AT_VENUE" not in (basket.get("paymentMethods") or []):
        treatwell_api.fail(
            "This venue requires payment in advance, and the plugin only supports "
            "paying at the venue, so book this appointment on treatwell.gr instead."
        )
    return basket


def summarise_basket(basket: dict[str, Any]) -> dict[str, Any]:
    """Return the appointment details the assistant should relay to the user."""
    offer = basket["offers"][0]
    employee = offer.get("employee") or {}
    return {
        "service": offer["name"],
        "start": basket["startDateTime"],
        "employee": employee.get("name"),
        "price": float(basket["outstandingAmount"]),
        "currency": basket["currencyCode"],
    }


def place_order(
    client: httpx.Client,
    itkt: str,
    account: dict[str, Any],
    venue_id: int,
    offer_id: int,
    option_id: str,
    booking_date: str,
    minutes: int,
    employee_id: int | None,
    basket: dict[str, Any],
) -> dict[str, Any] | None:
    """Place the order, returning None if Treatwell accepted it without confirming normally.

    A 201 means the order exists, so the caller must still report success even
    when the body is unreadable or describes a payment or verification flow the
    plugin cannot finish. Failing the tool after a 201 would make the assistant
    book again and create a duplicate.
    """
    try:
        response = client.request(
            "POST",
            "/checkout-api/order",
            # The website sends both headers. The CSRF token is the raw (still
            # percent-encoded) ITKT value. "control" is the Turnstile group of the
            # user's own browser; another group could demand a CAPTCHA.
            headers={"X-CSRF-TOKEN": itkt, "x-turnstile-experiment-outcome": "control"},
            json={
                "name": f"{account['firstName']} {account['lastName']}",
                "email": account["email"],
                "telephone": account["intlPhoneNumber"],
                "paymentMethod": "PAY_AT_VENUE",
                "expectedTotalPrice": {
                    "amount": basket["amountBeforeDiscount"],
                    "currencyCode": basket["currencyCode"],
                },
                "allowMarketing": {"treatwell": False, "venue": False},
                "date": booking_date,
                "time": minutes,
                "venueId": venue_id,
                "items": [item_body(offer_id, option_id, employee_id, "fulfillment")],
                "appointmentNotes": "",
            },
        )
    except httpx.RequestError as error:
        treatwell_api.fail(
            f"The order request failed with {type(error).__name__}, so the "
            "appointment may have been created. Call list_bookings to check "
            "before retrying, and do not book again blindly."
        )
    if not response.is_success:
        treatwell_api.check_response(response)
    # Check the status before reading the body: a 201 that cannot be decoded is
    # still a created order, not a failure.
    if response.status_code != 201:
        return None
    try:
        order = response.json()
    except ValueError:
        return None
    if not isinstance(order, dict):
        return None
    if order.get("nextActionType") != "SHOW_ORDER_CONFIRMATION":
        return None
    return order


def add_management_token(
    client: httpx.Client, summary: dict[str, Any], order: dict[str, Any]
) -> None:
    """Fill in the booking reference and the token that cancel and reschedule accept.

    The orderToken in the order response is not a management token: cancel and
    reschedule both answer it with 404 "not valid" (tested live). The token that
    works is in the booking's cancellationUri in the bookings list. Its part
    before the first '.' is 'o' plus the booking reference, which is how the new
    booking is found in that list.

    This runs after Treatwell has created the appointment, so it must not fail
    the tool: a failed call would look like a failed booking and make the
    assistant book again. A missing token only costs the caller a
    list_bookings call.
    """
    summary["reference"] = None
    summary["order_token"] = None
    try:
        order_token_value = order["orderToken"]
        reference = order_token_value.split(".", 1)[0].removeprefix("o")
        summary["reference"] = reference
        summary["order_token"] = find_listed_token(client, reference)
        if summary["order_token"] is None:
            summary["note"] = (
                "The appointment was created, but its order token is not available "
                "yet. Call list_bookings to get it before cancelling or rescheduling."
            )
    except Exception:
        summary["note"] = (
            "The appointment was created, but its reference could not be read. "
            "Call list_bookings to find it."
        )


def find_listed_token(client: httpx.Client, reference: str) -> str | None:
    """Return the new booking's cancellation token, or None if the list lacks it."""
    response = client.get(
        "/account-api/api/v1/me/orders/compact",
        timeout=BOOKINGS_LOOKUP_TIMEOUT_SECONDS,
    )
    if not response.is_success:
        return None
    for booking in response.json().get("upcomingBookings") or []:
        if str(booking.get("reference")) == str(reference):
            return treatwell_api.order_token(booking)
    return None


main()
