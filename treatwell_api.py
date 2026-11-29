"""Shared HTTP client and helpers for the Treatwell Greece tools.

Tools live in subdirectories and run with their own directory as the working
directory, so each of them adds the plugin root to sys.path before importing
this module:

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import treatwell_api

Keeping the client here instead of copying it into every tool means a change on
Treatwell's side only needs fixing once. The module deliberately does not use
httpx's cookie jar: the plugin gets a browser's whole Cookie header, and the
CSRF token must be the raw (still percent-encoded) ITKT value, so the header is
passed through untouched.
"""

import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

BASE_URL = "https://www.treatwell.gr"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

# The plugin runner kills a tool after 30 seconds, so fail with a readable
# timeout before being killed with no output.
TIMEOUT_SECONDS = 20

COOKIE_NAMES = ("ITKT", "ATKT", "growthbook_id", "tw_user_id")

# Checkout errors carry a machine-readable reason next to a human message.
# The messages below spell out what each reason means for this plugin, since
# Treatwell's own text is often terse or in a payment-flow context.
CHECKOUT_REASON_EXPLANATIONS = {
    "appointment_not_available": "That appointment time is no longer available, choose another time",
    "requested_date_in_past": "The requested date is in the past, choose a date in the future",
    "venue_requires_prepayment": (
        "This venue requires payment in advance, and the plugin only supports "
        "paying at the venue, so book this appointment on treatwell.gr instead"
    ),
    "too_many_future_pay_at_venue_orders": (
        "Treatwell limits how many future pay-at-venue bookings one account can "
        "have (around three), cancel an existing booking or pay online to book another"
    ),
    "blocked_by_venue": "The venue has blocked this account from booking",
    "otp_token_not_provided": (
        "Treatwell wants phone verification (an SMS code) for this booking, which "
        "the plugin does not support, book this one on treatwell.gr in a browser"
    ),
    "otp_token_invalid": (
        "Treatwell wants phone verification (an SMS code) for this booking, which "
        "the plugin does not support, book this one on treatwell.gr in a browser"
    ),
    "otp_token_expired": (
        "Treatwell wants phone verification (an SMS code) for this booking, which "
        "the plugin does not support, book this one on treatwell.gr in a browser"
    ),
    "turnstile_verification_error": (
        "Treatwell requires this account to solve a CAPTCHA at checkout, which the "
        "plugin cannot do, book this one on treatwell.gr in a browser"
    ),
}


def fail(message: str) -> None:
    """Report a user-facing error and exit non-zero, since the runner uses stderr."""
    print(message, file=sys.stderr)
    sys.exit(1)


def anonymous_client() -> httpx.Client:
    """Return a client for the public venue endpoints, which need no login."""
    return httpx.Client(
        base_url=BASE_URL,
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT_SECONDS,
    )


def load_cookies() -> tuple[dict[str, str], str]:
    """Read the browser Cookie header from config.json, keeping only what Treatwell needs.

    Returns the kept cookies and the raw ITKT value, which callers send as the
    X-CSRF-TOKEN header on POSTs. It must stay percent-encoded, so do not feed
    the value through unquote.
    """
    config = json.loads(Path("../config.json").read_text())
    header = (config.get("cookie") or "").strip().removeprefix("Cookie:").strip()
    if not header:
        fail(
            f"The plugin's 'cookie' setting is missing or empty. Log in at "
            f"{BASE_URL} in a browser and copy the whole Cookie request header "
            "into the plugin's 'cookie' setting."
        )

    values: dict[str, str] = {}
    for part in header.split(";"):
        name, separator, value = part.strip().partition("=")
        if separator and name:
            values[name] = value

    cookies = {name: values[name] for name in COOKIE_NAMES if values.get(name)}
    for name in ("ITKT", "ATKT"):
        if name not in cookies:
            fail(
                f"The Treatwell cookie setting has no {name} value. Log in at "
                f"{BASE_URL} in a browser and save the whole Cookie request "
                "header in the plugin's 'cookie' setting."
            )
    return cookies, cookies["ITKT"]


def authenticated_client() -> tuple[httpx.Client, str]:
    """Return a client carrying the user's browser session, and the CSRF token."""
    cookies, itkt = load_cookies()
    client = anonymous_client()
    client.headers["Cookie"] = "; ".join(
        f"{name}={value}" for name, value in cookies.items()
    )
    return client, itkt


def check_session(client: httpx.Client) -> dict[str, Any]:
    """Return the logged-in account's details, or fail if the cookie expired."""
    information = request(client, "GET", "/api/v1/me/information")
    if information.get("loginStatus") != "account_authenticated":
        fail(
            f"Not logged in to Treatwell. Log in at {BASE_URL} in a browser and "
            "save a fresh Cookie request header in the plugin's 'cookie' setting."
        )
    return information


def request(client: httpx.Client, method: str, path: str, **kwargs: Any) -> Any:
    """Make an API call and return the decoded JSON, exiting with Treatwell's error if it fails."""
    return check_response(client.request(method, path, **kwargs))


def check_response(response: httpx.Response) -> Any:
    """Decode a response, or exit with Treatwell's error if the call failed.

    Split out of request() for callers that look at the status code first, to
    replace one specific failure with a clearer message. The reschedule
    endpoint is the example: Treatwell answers an unknown order token with a
    bare HTTP 404 whose body talks about an internal endpoint, which does not
    tell the user their link expired.
    """
    if not response.is_success:
        fail(
            f"{response.request.method} {response.request.url.path} failed with "
            f"HTTP {response.status_code}: {_describe_error(response)}"
        )
    return response.json()


def menu_item_for_option(menu: dict[str, Any], option_id: str) -> str | None:
    """Return the TR menu item ID whose options include this option, or None.

    The availability endpoint addresses a service by menu item ID while
    get_menu and the user work with option IDs, so this walk is needed
    anywhere an option has to be turned into something bookable. Highlights are
    ignored because they repeat items from menuGroups, where the complete
    option list lives.
    """
    for group in menu.get("menuGroups") or []:
        for item in group.get("menuItems") or []:
            if item.get("type") != "treatment":
                continue
            for option_group in item["data"].get("optionGroups") or []:
                for option in option_group.get("options") or []:
                    if option["id"] == option_id:
                        return item["data"]["id"]
    return None


def order_token(booking: dict[str, Any]) -> str | None:
    """Extract the order token from a booking's cancellationUri query string."""
    uri = booking.get("cancellationUri")
    if not uri:
        return None
    tokens = parse_qs(urlparse(uri).query).get("token")
    return tokens[0] if tokens else None


def _describe_error(response: httpx.Response) -> str:
    """Turn an error response into a line that names Treatwell's own explanation."""
    try:
        body = response.json()
    except ValueError:
        # Gateways and CDNs answer with HTML when the site itself is down, which
        # must still produce a readable error instead of a JSON traceback.
        text = response.text.strip()
        return text[:500] if text else "(empty response body)"

    path = response.request.url.path
    if not isinstance(body, dict):
        return json.dumps(body, ensure_ascii=False)[:500]

    if path.startswith("/checkout-api"):
        return _describe_checkout_error(body)
    if path.startswith("/api/v1"):
        messages = [
            error["message"]
            for error in body.get("errors") or []
            if isinstance(error, dict) and error.get("message")
        ]
        if messages:
            return "; ".join(messages)
    name = body.get("name")
    message = body.get("message")
    if name and message:
        return f"{name}: {message}"
    if message:
        return str(message)
    return json.dumps(body, ensure_ascii=False)[:500]


def _describe_checkout_error(body: dict[str, Any]) -> str:
    reason = body.get("reason")
    explanation = CHECKOUT_REASON_EXPLANATIONS.get(reason)
    if explanation is None:
        explanation = "Treatwell rejected the request"
        if reason:
            explanation += f" with reason '{reason}'"

    details = [explanation]
    if reason and reason in CHECKOUT_REASON_EXPLANATIONS:
        details.append(f"reason '{reason}'")
    if body.get("message"):
        details.append(f"Treatwell said: {body['message']}")
    return "; ".join(details)
