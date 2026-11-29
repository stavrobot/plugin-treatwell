#!/usr/bin/env -S uv run
# /// script
# dependencies = ["httpx"]
# ///

"""Cancel a Treatwell Greece booking."""

import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import treatwell_api


def main() -> None:
    """Cancel the booking behind an order token and print its new status."""
    params = json.load(sys.stdin)
    order_token = required_order_token(params)

    client, itkt = treatwell_api.authenticated_client()
    with client:
        treatwell_api.check_session(client)
        order = treatwell_api.request(
            client,
            "POST",
            f"/api/v1/me/order/{quote(order_token, safe='')}/cancel",
            headers={"X-CSRF-TOKEN": itkt},
            json={"reasonCode": "CCM"},
        )
    json.dump(
        {"reference": order["reference"], "status": order["status"]},
        sys.stdout,
        ensure_ascii=False,
    )


def required_order_token(params: dict[str, Any]) -> str:
    """Return the token, after checking the caller actually passed one."""
    token = params.get("order_token")
    if not token:
        treatwell_api.fail("order_token is required. Call list_bookings to get it.")
    return token


main()
