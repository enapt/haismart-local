"""Coordinator edge cases: what a write publishes, and how a failed cycle is classified.

Each of these is a path where the coordinator used to tell Home Assistant something wrong -- an
entity blanked after a write, a hold that never reset, a reauth demanded for a network outage.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import time
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from conftest import make_status_frame
from haismart_extractor import (
    SEA_APP_CREDENTIALS,
    GatewayConnectionError,
    GatewayError,
    LocalKey,
)
from haismart_extractor.cloud import CloudConnectionError, CloudError, HaierCloud
from haismart_hrdp import LocalKeyRotated
from homeassistant.components.water_heater import DOMAIN as WATER_HEATER_DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import UpdateFailed
from test_init import _entry, _setup
from test_water_heater import (
    DUAL_SOURCE,
    ENTITY,
    water_heater,  # noqa: F401 - fixture
)
from test_water_heater import _setup as _setup_water_heater

from custom_components.haismart import discovery
from custom_components.haismart.cloud_transport import key_service_lock
from custom_components.haismart.config_flow import HaismartConfigFlow
from custom_components.haismart.const import (
    CONF_LOCALKEY_VERSION,
    DOMAIN,
    ISSUE_KEY_REFRESH_FAILED,
    ISSUE_STALE_LOCALKEY,
    ROTATION_OUTAGE_GRACE,
)

GATEWAY = "custom_components.haismart.coordinator.get_localkey_via_gateway"
REFRESH = "custom_components.haismart.coordinator.HaierCloud.refresh_token"
SEND = "custom_components.haismart.coordinator.async_send_op"


def _gateway_entry(**extra):
    return _entry(
        cloud_client_id="A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
        access_token="tok-abc",
        **extra,
    )


async def _setup_entry(hass: HomeAssistant, entry):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


# --- what a write publishes -------------------------------------------------------------------


async def test_a_byte_map_write_keeps_the_model_state(
    hass: HomeAssistant, water_heater  # noqa: F811
) -> None:
    """The echo is published as the new state, so it must carry what the poll does.

    Every water-heater and generic entity reads `model_state`; an echo without it took all of them
    to `unknown` after each command, until the next poll.
    """
    entry = await _setup_water_heater(hass)
    water_heater.send.return_value = [DUAL_SOURCE]
    await hass.services.async_call(
        WATER_HEATER_DOMAIN, "set_temperature",
        {ATTR_ENTITY_ID: ENTITY, ATTR_TEMPERATURE: 55}, blocking=True,
    )
    await hass.async_block_till_done()
    assert entry.runtime_data.data.get("model_state"), "the echo dropped the byte-map decode"
    state = hass.states.get(ENTITY)
    # the echo's own reading (DUAL_SOURCE's tank is 50), not the poll's 49 and not unknown
    assert state.attributes["current_temperature"] == 50.0


async def test_a_published_write_ends_the_hold(hass: HomeAssistant, mock_uss) -> None:
    """Fresh data from the unit is the end of a failure run, whichever path brought it."""
    coordinator = (await _setup(hass)).runtime_data
    coordinator._held_cycles, coordinator._held_since = 2, hass.loop.time() - 100
    mock_uss.send.return_value = [make_status_frame()]
    await coordinator.async_send_control({"onOffStatus": 1})
    assert coordinator._held_cycles == 0


# --- a rotated key on the read path -----------------------------------------------------------


async def test_a_rotation_during_a_cloud_outage_retries_rather_than_reauths(
    hass: HomeAssistant, mock_uss
) -> None:
    """A key service that is merely unreachable is not a credential problem.

    It used to be fetched twice (once here, once more by the probe) and then answered with a reauth
    flow -- asking someone to sign in again because their internet blinked.
    """
    coordinator = await _setup_entry(hass, _gateway_entry())
    mock_uss.read.side_effect = LocalKeyRotated(device_version=5, held_version=4)
    with patch(GATEWAY, side_effect=OSError("network unreachable")) as gw:
        with pytest.raises(UpdateFailed):
            await coordinator._async_read_cycle()
    assert gw.call_count == 1, "one fetch per cycle, not a second through the probe"
    assert mock_uss.probe.call_count == 0, "the handshake already said which version it holds"
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_a_broker_that_hangs_up_retries_rather_than_reauths(
    hass: HomeAssistant, mock_uss
) -> None:
    """A dropped MQTT connection is the network, not the account -- same rule as an OSError."""
    coordinator = await _setup_entry(hass, _gateway_entry())
    mock_uss.read.side_effect = LocalKeyRotated(device_version=5, held_version=4)
    with patch(GATEWAY, side_effect=GatewayConnectionError("gateway closed the connection")):
        with pytest.raises(UpdateFailed):
            await coordinator._async_read_cycle()
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_a_rejected_account_still_reauths_after_a_single_fetch(
    hass: HomeAssistant, mock_uss
) -> None:
    coordinator = await _setup_entry(hass, _gateway_entry())
    mock_uss.read.side_effect = LocalKeyRotated(device_version=5, held_version=4)
    with patch(GATEWAY, side_effect=GatewayError("CONNACK rc=4")) as gw:
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._async_read_cycle()
    assert gw.call_count == 1


async def test_a_rotation_with_no_account_reauths(hass: HomeAssistant, mock_uss) -> None:
    coordinator = (await _setup(hass)).runtime_data
    mock_uss.read.side_effect = LocalKeyRotated(device_version=5, held_version=4)
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_read_cycle()


async def test_the_probe_path_also_retries_during_a_cloud_outage(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Same rule when the rotation is found by the probe after empty cycles."""
    coordinator = await _setup_entry(hass, _gateway_entry())
    mock_uss.probe.return_value = 5
    with patch(GATEWAY, side_effect=TimeoutError("timed out")):
        with pytest.raises(UpdateFailed):
            await coordinator._check_localkey_rotation()
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_the_probe_path_reauths_a_rejected_account(hass: HomeAssistant, mock_uss) -> None:
    coordinator = await _setup_entry(hass, _gateway_entry())
    mock_uss.probe.return_value = 5
    with patch(GATEWAY, side_effect=GatewayError("CONNACK rc=4")):
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._check_localkey_rotation()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert not flows or flows[0]["context"]["source"] == SOURCE_REAUTH


async def test_an_unreachable_token_refresh_is_not_blamed_on_the_stale_token(
    hass: HomeAssistant, mock_uss
) -> None:
    """The refresh could not reach Haier, so the gateway was handed yesterday's (expired) token and
    refused it. That refusal is about the token nobody could renew, not the account: retry."""
    coordinator = await _setup_entry(hass, _gateway_entry(refresh_token="rt-durable"))
    mock_uss.read.side_effect = LocalKeyRotated(device_version=5, held_version=4)
    with (
        patch(REFRESH, side_effect=CloudConnectionError("POST uhome: ConnectError")),
        patch(GATEWAY, side_effect=GatewayError("gateway errNo=110001 for dev")),
    ):
        with pytest.raises(UpdateFailed):
            await coordinator._async_read_cycle()
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


@pytest.mark.parametrize(("status", "reauth"), [(503, False), (401, True)])
async def test_a_server_error_on_the_token_refresh_is_an_outage_not_a_refusal(
    hass: HomeAssistant, mock_uss, status: int, reauth: bool
) -> None:
    """FUTURE_WORK 73: a 5xx on the refresh is Haier failing to answer, so the stale token's
    refusal that follows says nothing about the account -- retry. A 4xx is Haier answering."""
    from haismart_extractor.cloud import CloudHTTPError

    coordinator = await _setup_entry(hass, _gateway_entry(refresh_token="rt-durable"))
    mock_uss.read.side_effect = LocalKeyRotated(device_version=5, held_version=4)
    with (
        patch(REFRESH, side_effect=CloudHTTPError(f"refreshToken -> HTTP {status}", status)),
        patch(GATEWAY, side_effect=GatewayError("gateway errNo=110001 for dev")),
    ):
        with pytest.raises(ConfigEntryAuthFailed if reauth else UpdateFailed):
            await coordinator._async_read_cycle()


async def test_an_outage_that_outlasts_the_grace_period_escalates(
    hass: HomeAssistant, mock_uss
) -> None:
    """Retrying quietly forever hid a DNS/firewall block -- or a broker refusing by hanging up --
    behind an AC that was simply unavailable. Past the grace period it escalates."""
    coordinator = await _setup_entry(hass, _gateway_entry())
    mock_uss.read.side_effect = LocalKeyRotated(device_version=5, held_version=4)
    with patch(GATEWAY, side_effect=OSError("network unreachable")):
        with pytest.raises(UpdateFailed):
            await coordinator._async_read_cycle()
        coordinator._outage_since = hass.loop.time() - ROTATION_OUTAGE_GRACE - 1
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._async_read_cycle()


async def test_a_healed_refresh_ends_the_outage_run(hass: HomeAssistant, mock_uss) -> None:
    coordinator = await _setup_entry(hass, _gateway_entry())
    coordinator._outage_since = hass.loop.time() - ROTATION_OUTAGE_GRACE - 1
    with patch(GATEWAY, return_value=LocalKey(key="0123456789abcdef0123456789abcdef", version=5)):
        assert await coordinator._async_gateway_refresh()
    assert coordinator._outage_since is None


async def test_no_probe_without_a_held_version(hass: HomeAssistant, mock_uss) -> None:
    """With no version to compare against, the probe's answer decides nothing: skip the session."""
    coordinator = await _setup_entry(hass, _entry(**{CONF_LOCALKEY_VERSION: None}))
    coordinator.localkey_version = None
    mock_uss.probe.reset_mock()
    await coordinator._check_localkey_rotation()
    assert mock_uss.probe.call_count == 0


# --- a garbled read ---------------------------------------------------------------------------


async def test_a_decode_error_is_a_missed_cycle_not_a_crash(
    hass: HomeAssistant, mock_uss
) -> None:
    """uSS decoding raises ValueError (a failed MD5, a short message). A miss like any other:
    held, counted, a reason to look for the unit elsewhere -- not an unexpected-error traceback."""
    coordinator = (await _setup(hass)).runtime_data
    mock_uss.read.side_effect = ValueError("biz integrity (MD5) check failed")
    await coordinator.async_refresh()
    assert coordinator.last_update_success, "the previous reading stands in"
    assert coordinator._held_cycles == 1
    assert mock_uss.rediscover.await_count == 1


# --- bounded network sweeps -------------------------------------------------------------------


async def test_a_hung_arp_scan_is_no_answer(monkeypatch) -> None:
    class _Hangs:
        async def async_discover(self):
            await asyncio.sleep(3600)

    import sys
    from types import SimpleNamespace

    # aiodiscover ships with HA's `dhcp` component and need not be installed here.
    monkeypatch.setitem(sys.modules, "aiodiscover", SimpleNamespace(DiscoverHosts=_Hangs))
    monkeypatch.setattr(discovery, "ARP_TIMEOUT", 0.01)
    async with asyncio.timeout(5):          # the bound is under test, so fail rather than hang
        assert await discovery.async_resolve_host_arp("A1B2C3D4E5F6") is None


async def test_a_slow_rules_fetch_does_not_hold_up_setup(hass: HomeAssistant, mock_uss) -> None:
    """The awaited top-up is an improvement; an unreachable cloud must not stall startup for it."""
    import custom_components.haismart as integration
    from custom_components.haismart.coordinator import HaismartCoordinator

    async def _hangs(self):
        await asyncio.sleep(3600)

    entry = _entry()
    entry.add_to_hass(hass)
    with (
        patch.object(integration, "MODEL_RULES_TIMEOUT", 0.01),
        patch.object(HaismartCoordinator, "needs_invisible_topup", True),
        patch.object(HaismartCoordinator, "async_fetch_model_rules", _hangs),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


async def test_the_outage_clock_outlives_a_setup_retry(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """A rotation found by the FIRST refresh fails setup, and Home Assistant retries setup with a
    new coordinator. A grace clock kept on the coordinator restarted with each one, so a lasting
    DNS or firewall block retried setup indefinitely and never reached the repair or the reauth."""
    entry = _gateway_entry()
    entry.add_to_hass(hass)
    mock_uss.read.side_effect = LocalKeyRotated(device_version=5, held_version=4)
    with patch(GATEWAY, side_effect=OSError("network unreachable")):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_RETRY
        assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)

        freezer.tick(timedelta(seconds=ROTATION_OUTAGE_GRACE + 1))
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]


async def test_a_refused_command_rekey_leaves_the_outage_clock_alone(
    hass: HomeAssistant, mock_uss
) -> None:
    """Only the poll moves the clock. A command's refused re-key used to end the run, so the next
    unreachable poll started a fresh grace period while the repair was already showing."""
    coordinator = await _setup_entry(hass, _gateway_entry())
    since = hass.loop.time() - 60
    coordinator._outage_since = since
    with (
        patch(SEND, new=AsyncMock(side_effect=LocalKeyRotated(device_version=5, held_version=4))),
        patch(GATEWAY, side_effect=GatewayError("CONNACK rc=4")),
        pytest.raises(HomeAssistantError),
    ):
        await coordinator.async_send_control({"onOffStatus": 1})
    assert coordinator._outage_since == since


async def test_a_command_during_an_outage_reads_the_polls_clock(
    hass: HomeAssistant, mock_uss
) -> None:
    """Past the grace period the poll has already escalated; a command must not hide the repair."""
    coordinator = await _setup_entry(hass, _gateway_entry())
    coordinator._outage_since = hass.loop.time() - ROTATION_OUTAGE_GRACE - 1
    with (
        patch(SEND, new=AsyncMock(side_effect=LocalKeyRotated(device_version=5, held_version=4))),
        patch(GATEWAY, side_effect=OSError("network unreachable")),
        pytest.raises(HomeAssistantError),
    ):
        await coordinator.async_send_control({"onOffStatus": 1})
    issues = ir.async_get(hass)
    assert any(
        issues.async_get_issue(DOMAIN, coordinator._issue_id(key))
        for key in (ISSUE_STALE_LOCALKEY, ISSUE_KEY_REFRESH_FAILED)
    )


async def test_a_decoded_read_ends_the_outage_run(hass: HomeAssistant, mock_uss) -> None:
    """A stale key cannot decrypt a report, so a decoded one means no rotation is unhealed. Ends a
    run left behind by an escalation, so a later rotation starts with its own grace period."""
    coordinator = await _setup_entry(hass, _gateway_entry())
    coordinator._outage_since = hass.loop.time() - ROTATION_OUTAGE_GRACE - 1
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator._outage_since is None


# --- several appliances whose keys rotate together ----------------------------------------------


class _OneRequestAtATime:
    """A model of the suspected collision: Haier answers a terminal's latest request only.

    Every entry added from one account carries the same CLIENTID and refreshToken, so to Haier they
    are one terminal. Here a newer token or a newer request silences the one before it, which is a
    hypothesis: it reproduces the timeouts seen when keys rotate together, not Haier's own code.
    """

    def __init__(self) -> None:
        self.uses = 0
        self._minted = self._asked = ""
        self._tokens = (f"tok-{n}" for n in itertools.count())

    async def refresh_token(self, _token):
        self.uses += 1
        self._minted = mine = next(self._tokens)
        await asyncio.sleep(0.01)
        return SimpleNamespace(access_token=mine, refresh_token="", client_id="", identify="")

    def fetch(self, creds, device_id, *, timeout):
        # A plain function, not a Mock: the test harness runs a Mock inline, so nothing overlaps.
        self.uses += 1
        self._asked = device_id
        time.sleep(0.08)
        if creds.access_token != self._minted or device_id != self._asked:
            raise GatewayError(f"no localKey response within {timeout}s for {device_id}")
        return LocalKey(key="0123456789abcdef0123456789abcdef", version=5)


async def test_keys_that_rotate_together_are_all_re_fetched(hass: HomeAssistant, mock_uss) -> None:
    coordinators = []
    for n in range(4):
        entry = _gateway_entry(refresh_token="rt-durable", device_id=f"A1B2C3D4E50{n}")
        coordinators.append(await _setup_entry(hass, entry))
    haier = _OneRequestAtATime()
    with patch(REFRESH, side_effect=haier.refresh_token), patch(GATEWAY, haier.fetch):
        healed = await asyncio.gather(*(c._async_gateway_refresh() for c in coordinators))
    assert healed == [True] * 4


async def test_a_reauth_does_not_overtake_another_appliances_refresh(
    hass: HomeAssistant, mock_uss
) -> None:
    refreshing = await _setup_entry(
        hass, _gateway_entry(refresh_token="rt-durable", device_id="A1B2C3D4E501")
    )
    stuck = _gateway_entry(refresh_token="rt-durable", device_id="A1B2C3D4E502")
    await _setup_entry(hass, stuck)
    haier = _OneRequestAtATime()
    flow = "custom_components.haismart.config_flow"
    with (
        patch(REFRESH, side_effect=haier.refresh_token),
        patch(GATEWAY, haier.fetch),
        patch(f"{flow}.HaierCloud.refresh_token", side_effect=haier.refresh_token),
        patch(f"{flow}.get_localkey_via_gateway", haier.fetch),
    ):
        refresh = hass.async_create_task(refreshing._async_gateway_refresh())
        await asyncio.sleep(0)
        stuck.async_start_reauth(hass)
        assert await refresh
        await hass.async_block_till_done()
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert stuck.data[CONF_LOCALKEY_VERSION] == 5


@pytest.mark.parametrize("path", ["reauth_cloud", "reconfigure_cloud", "login"])
async def test_a_refresh_does_not_undo_a_sign_in(hass: HomeAssistant, mock_uss, path: str) -> None:
    """A sign-in replaces the account's credentials on every entry. A refresh running meanwhile
    must not write the ones it started with back over them."""
    neighbour = _gateway_entry(refresh_token="rt-old", device_id="A1B2C3D4E501")
    coordinator = await _setup_entry(hass, neighbour)
    # Signing in from "reconfigure" is offered only to an appliance that has no account yet.
    account = {} if path == "reconfigure_cloud" else {"refresh_token": "rt-old"}
    mine = _gateway_entry(device_id="A1B2C3D4E502", **account)
    await _setup_entry(hass, mine)
    flow = "custom_components.haismart.config_flow"
    refreshes = []

    async def slow_refresh(_token):
        await asyncio.sleep(0.05)
        return SimpleNamespace(access_token="tok-refreshed", refresh_token="", identify="")

    async def list_devices():
        refreshes.append(hass.async_create_task(coordinator._async_gateway_refresh()))
        await asyncio.sleep(0.01)
        return [
            SimpleNamespace(device_id=f"A1B2C3D4E50{n}", name=f"AC {n}", model="", uplus_id="",
                            prod_no="", device_type="", online=True)
            for n in (1, 2, 3)
        ]

    signed_in = SimpleNamespace(access_token="tok-new", list_devices_v2=list_devices)
    issued = SimpleNamespace(refresh_token="rt-new", access_token="tok-new", client_id="C" * 32,
                             raw={"zoneInfo": "66"}, identify="1")
    key = LocalKey(key="0123456789abcdef0123456789abcdef", version=5)
    flows = hass.config_entries.flow
    with (
        patch(REFRESH, side_effect=slow_refresh),
        patch(GATEWAY, return_value=key),
        patch(f"{flow}.HaierCloud.login", return_value=(signed_in, issued)),
        patch(f"{flow}._async_fetch_localkey", return_value=(key.key, key.version)),
    ):
        if path == "login":
            menu = await flows.async_init(DOMAIN, context={"source": "user"})
        elif path == "reconfigure_cloud":
            menu = await mine.start_reconfigure_flow(hass)
        else:
            with patch(f"{flow}.HaierCloud.refresh_token",
                       side_effect=CloudConnectionError("down")):
                mine.async_start_reauth(hass)
                await hass.async_block_till_done()
            menu = flows.async_progress_by_handler(DOMAIN)[0]
        await flows.async_configure(menu["flow_id"], {"next_step_id": path})
        await flows.async_configure(
            menu["flow_id"], {"username": "a@example.com", "password": "pw", "zone_info": "66"}
        )
        assert refreshes, "the refresh never overlapped the sign-in"
        assert all(await asyncio.gather(*refreshes))
        await hass.async_block_till_done()
    assert neighbour.data["refresh_token"] == "rt-new"
    assert neighbour.data["cloud_client_id"] == "C" * 32


_OTHER = "A1B2C3D4E502"


def _flow(hass: HomeAssistant) -> HaismartConfigFlow:
    flow = HaismartConfigFlow()
    flow.hass = hass
    flow.context = {}
    flow._discovered = {"device_id": _OTHER, "host": "192.168.1.51"}
    flow._cloud_data = {
        "refresh_token": "rt-durable", "access_token": "tok-abc",
        "cloud_client_id": "A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4", "zone_info": "66",
    }
    flow._async_finish_or_ask_host = AsyncMock()
    return flow


@pytest.mark.parametrize(
    "other",
    [
        lambda hass, _: _flow(hass).async_step_account(),
        lambda hass, _: _flow(hass)._async_adopt_stored_account(_OTHER),
        lambda hass, _: _flow(hass)._async_setup_cloud_device(_OTHER, None),
        lambda hass, _: _flow(hass).async_step_key_retry(),
        lambda hass, _: _flow(hass)._async_region_product_code("AS25"),
        lambda _, coordinator: coordinator.async_fresh_shadow(),
        lambda _, coordinator: coordinator.async_topup_identity(),
        lambda _, coordinator: coordinator._async_account_published_model(),
    ],
    ids=["add-from-account", "add-discovered", "fetch-key", "retry-key", "catalogue",
         "diagnostics", "identity", "published-model"],
)
async def test_nothing_else_overtakes_a_refresh(hass: HomeAssistant, mock_uss, other) -> None:
    """Whatever else uses the account waits for a key that is on its way."""
    entry = _gateway_entry(refresh_token="rt-durable", device_id="A1B2C3D4E501")
    coordinator = await _setup_entry(hass, entry)
    haier = _OneRequestAtATime()
    cloud = "custom_components.haismart.config_flow.HaierCloud"
    with (
        patch(REFRESH, side_effect=haier.refresh_token),
        patch(GATEWAY, haier.fetch),
        patch("custom_components.haismart.config_flow.get_localkey_via_gateway", haier.fetch),
        patch(f"{cloud}.list_devices_v2", return_value=[]),
        patch(f"{cloud}.list_ac_products", return_value=[]),
        patch(f"{cloud}.get_digital_model", return_value={}),
    ):
        refresh = hass.async_create_task(coordinator._async_gateway_refresh())
        await asyncio.sleep(0.04)
        await other(hass, coordinator)
        assert await refresh
    assert haier.uses > 2, "the other caller never reached Haier"


@pytest.mark.parametrize(
    "step",
    [
        lambda flow: flow._async_setup_cloud_device(_OTHER, None),
        lambda flow: flow.async_step_key_retry(),
    ],
    ids=["fetch-key", "retry-key"],
)
async def test_an_appliance_being_added_gets_its_key_after_waiting(
    hass: HomeAssistant, mock_uss, step
) -> None:
    """The refresh it waited for minted a newer token than the one it signed in with."""
    entry = _gateway_entry(refresh_token="rt-durable", device_id="A1B2C3D4E501")
    coordinator = await _setup_entry(hass, entry)
    haier = _OneRequestAtATime()
    adding = _flow(hass)
    with (
        patch(REFRESH, side_effect=haier.refresh_token),
        patch(GATEWAY, haier.fetch),
        patch("custom_components.haismart.config_flow.get_localkey_via_gateway", haier.fetch),
    ):
        refresh = hass.async_create_task(coordinator._async_gateway_refresh())
        await asyncio.sleep(0.04)
        await step(adding)
        assert await refresh
    assert adding._local_key == "0123456789abcdef0123456789abcdef"
    assert adding._cloud_data["access_token"] == haier._minted


async def test_an_appliance_being_added_tries_the_token_it_has_when_no_new_one_comes(
    hass: HomeAssistant,
) -> None:
    adding = _flow(hass)
    asked = []

    def fetch(creds, device_id, *, timeout):
        asked.append(creds.access_token)
        return LocalKey(key="0123456789abcdef0123456789abcdef", version=5)

    with (
        patch(REFRESH, side_effect=CloudConnectionError("down")),
        patch("custom_components.haismart.config_flow.get_localkey_via_gateway", fetch),
    ):
        await adding.async_step_key_retry()
    assert asked == ["tok-abc"]
    assert adding._local_key == "0123456789abcdef0123456789abcdef"


# What an entry stores can change while something else waits its turn. These hold the turn, change
# the entry as its holder would, and then look at what the one that waited used and wrote.

_BARE_MODEL = json.dumps({"attributes": [{"name": "onOffStatus", "value": "true"}]})
_LOOKUPS = {
    "diagnostics": lambda c: c.async_fresh_shadow(),
    "identity": lambda c: c.async_topup_identity(),
    "model-rules": lambda c: c.async_fetch_model_rules(),
}


async def _run_after(hass: HomeAssistant, entry, lookup, stored: dict) -> list[str]:
    """Start `lookup` while the account is in use, store `stored`, let go; the tokens it used."""
    used = []

    async def refresh_token(token):
        used.append(token)
        return SimpleNamespace(access_token="tok-minted", refresh_token="", identify="")

    listed = SimpleNamespace(device_id="A1B2C3D4E501", name="AC", model="AS25", prod_no="AA0000000",
                             uplus_id="F" * 64, device_type="02012", online=True)
    cloud = "custom_components.haismart.coordinator.HaierCloud"
    with (
        patch(REFRESH, side_effect=refresh_token),
        patch(f"{cloud}.list_devices_v2", return_value=[listed]),
        patch(f"{cloud}.get_digital_model", return_value={}),
        patch(f"{cloud}.get_device_config",
              return_value={"attributes": [], "invisible_attributes": []}),
    ):
        async with key_service_lock(hass):
            waiting = hass.async_create_task(lookup(entry.runtime_data))
            await asyncio.sleep(0.01)
            hass.config_entries.async_update_entry(entry, data={**entry.data, **stored})
        await waiting
    return used


@pytest.mark.parametrize("lookup", _LOOKUPS.values(), ids=_LOOKUPS)
async def test_a_lookup_that_waited_uses_and_keeps_the_newer_sign_in(
    hass: HomeAssistant, mock_uss, lookup
) -> None:
    entry = _gateway_entry(refresh_token="rt-old", device_id="A1B2C3D4E501")
    await _setup_entry(hass, entry)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "digital_model": _BARE_MODEL}
    )
    newer = {"refresh_token": "rt-newer", "cloud_client_id": "D" * 32}
    used = await _run_after(hass, entry, lookup, newer)
    assert used == ["rt-newer"]
    assert {k: entry.data[k] for k in newer} == newer


@pytest.mark.parametrize("name", ["identity", "model-rules"])
async def test_a_lookup_that_waited_keeps_the_key_fetched_meanwhile(
    hass: HomeAssistant, mock_uss, name: str
) -> None:
    entry = _gateway_entry(refresh_token="rt-durable", device_id="A1B2C3D4E501")
    await _setup_entry(hass, entry)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "digital_model": _BARE_MODEL}
    )
    fetched = {"local_key": "f" * 32, CONF_LOCALKEY_VERSION: 99}
    await _run_after(hass, entry, _LOOKUPS[name], fetched)
    assert {k: entry.data[k] for k in fetched} == fetched
    # ... and what the lookup was for is stored beside it
    if name == "identity":
        assert entry.data["device_type"] == "02012"
    else:
        assert "invisible_attributes" in json.loads(entry.data["digital_model"])


async def test_an_identity_learned_meanwhile_is_not_replaced(hass: HomeAssistant, mock_uss) -> None:
    entry = _gateway_entry(refresh_token="rt-durable", device_id="A1B2C3D4E501")
    await _setup_entry(hass, entry)
    assert not entry.data.get("device_type")
    await _run_after(hass, entry, _LOOKUPS["identity"], {"device_type": "0201200a"})
    assert entry.data["device_type"] == "0201200a"


async def test_a_key_refresh_keeps_an_address_that_changed_meanwhile(
    hass: HomeAssistant, mock_uss
) -> None:
    entry = _gateway_entry(refresh_token="rt-durable", device_id="A1B2C3D4E501")
    coordinator = await _setup_entry(hass, entry)
    haier = _OneRequestAtATime()
    with patch(REFRESH, side_effect=haier.refresh_token), patch(GATEWAY, haier.fetch):
        refresh = hass.async_create_task(coordinator._async_gateway_refresh())
        await asyncio.sleep(0.04)
        hass.config_entries.async_update_entry(entry, data={**entry.data, "host": "192.168.1.77"})
        assert await refresh
    assert entry.data["host"] == "192.168.1.77"
    assert entry.data[CONF_LOCALKEY_VERSION] == 5


@pytest.mark.parametrize("step", ["account", "login"])
async def test_a_slow_device_list_does_not_undo_a_newer_sign_in(
    hass: HomeAssistant, mock_uss, step: str
) -> None:
    """Adding an appliance shares its credentials once the device list arrives. If someone signs
    in again while that list is on its way, the newer credentials are the ones to keep."""
    entry = _gateway_entry(refresh_token="rt-old", device_id="A1B2C3D4E501")
    await _setup_entry(hass, entry)
    device = SimpleNamespace(device_id="A1B2C3D4E501")
    newer = {"refresh_token": "rt-newer", "access_token": "tok-newer", "cloud_client_id": "D" * 32}

    async def slow_list():
        await asyncio.sleep(0.05)
        return [device]

    async def quick_list():
        return [device]

    async def sign_in_again():
        async with key_service_lock(hass):
            await _flow(hass)._async_share_after_login(
                SimpleNamespace(list_devices_v2=quick_list), newer
            )

    adding = _flow(hass)
    adding.async_step_pick_device = AsyncMock()
    cloud = SimpleNamespace(access_token="tok-first", identify="", list_devices_v2=slow_list)
    first = {"refresh_token": "rt-first", "access_token": "tok-first", "cloud_client_id": "C" * 32}
    typed = {"username": "a@example.com", "password": "pw", "zone_info": "66"}
    with (
        patch.object(adding, "_async_cloud_from_stored", return_value=cloud),
        patch("custom_components.haismart.config_flow._async_login_cloud",
              return_value=(cloud, first)),
    ):
        run = adding.async_step_login(typed) if step == "login" else adding.async_step_account()
        task = hass.async_create_task(run)
        await asyncio.sleep(0.01)
        await sign_in_again()
        await task
    adding.async_step_pick_device.assert_awaited_once()
    assert entry.data["refresh_token"] == "rt-newer"


class _NewestTokenOnly:
    """Haier's REST service as measured on 2026-12-27: a new token ends the one before it.

    Two appliances of one account asked at the same moment; one was refused with retCode D00003,
    "the token does not exist", because the other had signed in before its request arrived.
    """

    def __init__(self) -> None:
        self.newest = "tok-newer"
        self._tokens = (f"tok-{n}" for n in itertools.count())

    async def refresh_token(self, _token):
        self.newest = mine = next(self._tokens)
        await asyncio.sleep(0.01)
        return SimpleNamespace(access_token=mine, refresh_token="", client_id="", identify="")

    def answers(self, value):
        async def request(cloud, *_args, **_kwargs):
            await asyncio.sleep(0.02)
            if cloud.access_token != self.newest:
                raise CloudError("retCode D00003: the token does not exist")
            return value
        return request

    def patches(self):
        """Every signed-in lookup, answered for the newest token only."""
        listed = SimpleNamespace(device_id="A1B2C3D4E501", name="AC", model="AS25",
                                 prod_no="AA0000000", uplus_id="F" * 64, device_type="02012",
                                 online=True)
        product = SimpleNamespace(model="AS25", product_code="AA0000000")
        model = {"attributes": [{"name": "onOffStatus", "value": "true"}]}
        return patch.multiple(
            HaierCloud,
            refresh_token=AsyncMock(side_effect=self.refresh_token),
            list_devices_v2=self.answers([listed]),
            get_digital_model=self.answers(model),
            get_device_config=self.answers({**model, "invisible_attributes": []}),
            list_ac_products=self.answers([product]),
        )


@pytest.mark.parametrize(
    "lookup",
    [
        lambda _, coordinator: coordinator.async_fresh_shadow(),
        lambda _, coordinator: coordinator.async_topup_identity(),
        lambda _, coordinator: coordinator._async_account_published_model(),
        lambda hass, _: _flow(hass)._async_region_product_code("AS25"),
    ],
    ids=["diagnostics", "identity", "published-model", "catalogue"],
)
async def test_a_lookup_is_answered_before_the_next_one_signs_in(
    hass: HomeAssistant, mock_uss, lookup
) -> None:
    """Minting in turn is not enough: the next token ends this one while its request is out."""
    mine, other = [
        await _setup_entry(
            hass, _gateway_entry(refresh_token="rt-durable", device_id=f"A1B2C3D4E50{n}")
        )
        for n in (1, 2)
    ]
    with _NewestTokenOnly().patches():
        answered, others = await asyncio.gather(lookup(hass, mine), other.async_fresh_shadow())
    assert answered
    assert others


async def test_an_appliance_added_after_another_signed_in_still_gets_its_model(
    hass: HomeAssistant,
) -> None:
    """The token from this flow's sign-in is spent once any appliance on the account mints one."""
    adding = _flow(hass)
    adding._cloud = HaierCloud(SEA_APP_CREDENTIALS, adding._cloud_data["access_token"])
    adding._picked = SimpleNamespace(model="AS25", uplus_id="F" * 64, prod_no="AA0000000",
                                     device_type="02012")
    haier = _NewestTokenOnly()
    asked = []

    def fetch(creds, device_id, *, timeout):
        asked.append(creds.access_token)
        return LocalKey(key="0123456789abcdef0123456789abcdef", version=5)

    with (
        haier.patches(),
        patch("custom_components.haismart.config_flow.get_localkey_via_gateway", fetch),
    ):
        await adding._async_setup_cloud_device(_OTHER, None)
    stored = json.loads(adding._cloud_data["digital_model"])
    assert stored["attributes"]
    assert "invisible_attributes" in stored, "the model's rules were refused"
    assert asked == [haier.newest]


@pytest.mark.parametrize("step", ["add", "retry"])
async def test_nothing_signs_in_while_an_appliance_is_being_added(
    hass: HomeAssistant, mock_uss, step: str
) -> None:
    other = await _setup_entry(
        hass, _gateway_entry(refresh_token="rt-durable", device_id="A1B2C3D4E501")
    )
    adding = _flow(hass)
    adding._cloud = HaierCloud(SEA_APP_CREDENTIALS, adding._cloud_data["access_token"])
    haier = _NewestTokenOnly()

    def fetch(creds, device_id, *, timeout):
        time.sleep(0.05)  # in an executor, so whoever is not waiting signs in meanwhile
        if creds.access_token != haier.newest:
            raise GatewayError(f"no localKey response within {timeout}s for {device_id}")
        return LocalKey(key="0123456789abcdef0123456789abcdef", version=5)

    with (
        haier.patches(),
        patch("custom_components.haismart.config_flow.get_localkey_via_gateway", fetch),
    ):
        added = hass.async_create_task(
            adding._async_setup_cloud_device(_OTHER, None) if step == "add"
            else adding.async_step_key_retry()
        )
        await asyncio.sleep(0)
        assert await other.async_fresh_shadow()
        await added
    assert adding._local_key == "0123456789abcdef0123456789abcdef"
    assert ("digital_model" in adding._cloud_data) is (step == "add")


async def test_a_wrong_account_is_still_named_while_another_appliance_waits(
    hass: HomeAssistant, mock_uss
) -> None:
    """The device list that explains a failed key fetch needs the token of that sign-in too."""
    other = await _setup_entry(
        hass, _gateway_entry(refresh_token="rt-durable", device_id="A1B2C3D4E501")
    )
    stuck = _gateway_entry(device_id="A1B2C3D4E509")
    await _setup_entry(hass, stuck)
    stuck.async_start_reauth(hass)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow
    flow_id = flows.async_progress_by_handler(DOMAIN)[0]["flow_id"]
    await flows.async_configure(flow_id, {"next_step_id": "reauth_cloud"})
    haier = _NewestTokenOnly()
    waiting = []

    async def refused(*_args):
        waiting.append(hass.async_create_task(other.async_fresh_shadow()))
        await asyncio.sleep(0.01)
        raise GatewayError("gateway errNo=110")

    signed_in = HaierCloud(SEA_APP_CREDENTIALS, haier.newest)
    creds = {"refresh_token": "rt-new", "access_token": haier.newest,
             "cloud_client_id": "C" * 32, "zone_info": "66"}
    flow = "custom_components.haismart.config_flow"
    with (
        haier.patches(),
        patch(f"{flow}._async_login_cloud", return_value=(signed_in, creds)),
        patch(f"{flow}._async_fetch_localkey", side_effect=refused),
    ):
        result = await flows.async_configure(
            flow_id, {"username": "a@example.com", "password": "pw", "zone_info": "66"}
        )
        assert await waiting[0]
    assert result["errors"] == {"base": "device_not_on_account"}
