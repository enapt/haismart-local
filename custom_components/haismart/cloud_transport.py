"""HTTP transport for the cloud client, backed by Home Assistant's shared httpx client.

The extractor's own default transport would otherwise construct an ``httpx.AsyncClient`` itself, and
building a client loads the CA bundle from disk — blocking I/O that HA detects and reports
("blocking call to load_verify_locations inside the event loop"). HA already owns a client whose
SSL context was created off-loop at startup, so we hand that to the library instead: no blocking
call, and cloud requests share HA's connection pool and settings.

Every place that talks to Haier's REST API (config flow sign-in, the coordinator's token refresh)
must pass ``transport=async_cloud_transport(hass)``. The localKey gateway fetch is unaffected — it
runs in an executor already.
"""
from __future__ import annotations

import asyncio
import logging

from .vendor.haismart_extractor.cloud import Transport, httpx_transport
from homeassistant.core import HomeAssistant, callback

_LOGGER = logging.getLogger(__name__)

_KEY_SERVICE_LOCK = "haismart_key_service_lock"


@callback
def key_service_lock(hass: HomeAssistant) -> asyncio.Lock:
    """The lock held around every use of an account that Haier may answer only one of at a time.

    Entries added from one account share its CLIENTID and refreshToken, so Haier sees a single
    terminal however many appliances there are. Keys can rotate together, and refreshes that
    overlapped then timed out without a reply. Haier's own app keeps one gateway session per
    terminal and shares one token refresh; each fetch here opens its own session under the same
    client ID, and two at once is what the app never does. Whether the second session or the newer
    token is what silences the first is not known, so minting a token, fetching the key with it and
    storing a new sign-in on the entries all take turns.

    Not reentrant: never call one holder from another. Whoever waited for it reads the entry
    afterwards, and writes into what the entry holds then: the holder may have changed both.
    """
    return hass.data.setdefault(_KEY_SERVICE_LOCK, asyncio.Lock())


@callback
def async_cloud_transport(hass: HomeAssistant) -> Transport | None:
    """A Transport over HA's shared httpx client, or ``None`` to let the library use its own.

    ``None`` is a safe fallback rather than an error: the library builds its client off-loop too, so
    the only loss is HA's pooling/settings. Returning it keeps an unexpected HA-internal change from
    breaking sign-in outright.
    """
    try:
        from homeassistant.helpers.httpx_client import get_async_client
    except ImportError:  # pragma: no cover - helper has existed for many releases
        _LOGGER.debug("HA httpx helper unavailable; using the library's own client")
        return None
    return httpx_transport(get_async_client(hass))
