"""Regressions originally reproduced on MOOX Track 2.0.2."""

import asyncio
import json
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.moox_track import diagnostics
from custom_components.moox_track.const import DOMAIN
from custom_components.moox_track.coordinator import MooxServerCoordinator
from custom_components.moox_track.helpers import ALARM_MAP, detect_alarms
from custom_components.moox_track.moox_client import (
    MooxClient,
    MooxConnectionException,
)

from .compat import MockConfigEntry


def new_entry(hass, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        version=2,
        data={
            "email": "qa@example.invalid",
            "password": "simulazione",
            "host": "app.moox.it",
            "port": 443,
            "ssl": True,
            "verify_ssl": True,
        },
        options=options or {},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def api():
    """Sostituisce unicamente il confine di rete del client."""
    devices = [
        {"id": 101, "name": "ProvaUno", "status": "online"},
        {"id": 202, "name": "ProvaDue", "status": "online"},
    ]
    positions = [
        {
            "deviceId": 101,
            "latitude": 12.345671,
            "longitude": 23.456781,
            "accuracy": 8,
            "attributes": {"motion": True},
        },
        {
            "deviceId": 202,
            "latitude": 12.345672,
            "longitude": 23.456782,
            "accuracy": 8,
            "attributes": {},
        },
    ]
    with (
        patch.object(MooxClient, "get_devices", return_value=devices) as get_devices,
        patch.object(
            MooxClient, "get_positions", return_value=positions
        ) as get_positions,
        patch.object(MooxClient, "get_geofences", return_value=[]),
        patch.object(MooxClient, "get_server", return_value={"id": 1}),
    ):
        yield get_devices, get_positions


async def setup_ok(hass, options=None):
    entry = new_entry(hass, options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


async def test_setup_and_unload(hass, api):
    entry = await setup_ok(hass)
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    by_domain = {}
    for domain in ("sensor", "binary_sensor", "device_tracker"):
        candidates = [e for e in entities if e.domain == domain]
        by_domain[domain] = (len(candidates), sum(not e.disabled for e in candidates))
    print("Entità totali e abilitate su due dispositivi", by_domain)
    assert {e.domain for e in entities} == {"sensor", "binary_sensor", "device_tracker"}
    assert len(hass.states.async_all("device_tracker")) == 2
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_options_preserve_saved_settings(hass, api):
    saved = {"update_interval": 180, "max_accuracy": 25, "events": ["geofenceEnter"]}
    entry = await setup_ok(hass, saved)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    schema = form["data_schema"]
    values = schema({})
    for key in schema.schema:
        if getattr(key, "description", None) and "suggested_value" in key.description:
            values[str(key)] = key.description["suggested_value"]
    assert {k: values.get(k) for k in saved} == saved


async def test_network_down_at_setup(hass, api):
    api[0].side_effect = MooxConnectionException("simulazione offline")
    entry = new_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_stale_data_not_live(hass, api):
    entry = await setup_ok(hass)
    coordinator = entry.runtime_data
    api[1].side_effect = MooxConnectionException("simulazione offline")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    states = [s.state for s in hass.states.async_all("device_tracker")]
    assert (coordinator.last_update_success, states) == (False, ["unavailable"] * 2)


async def test_accuracy_exception_must_be_present(hass, api):
    api[1].return_value[0]["accuracy"] = 150
    entry = await setup_ok(
        hass,
        {
            "max_accuracy": 25,
            "custom_attributes": ["alarm"],
            "skip_accuracy_filter_for": ["alarm"],
        },
    )
    assert entry.runtime_data.data[101]["position"].get("latitude") is None


async def test_filter_without_exception(hass, api):
    api[1].return_value[0]["accuracy"] = 150
    entry = await setup_ok(hass, {"max_accuracy": 25})
    assert entry.runtime_data.data[101]["position"].get("latitude") is None
    assert entry.runtime_data.data[202]["position"]["accuracy"] == 8


@pytest.mark.parametrize(
    ("code", "label"),
    [
        ("geofenceEnter", "Enter Area"),
        ("geofenceExit", "Exit Area"),
        ("lowBattery", "GPS Battery Is Low"),
        ("movement", "Movement"),
    ],
)
def test_documented_alarms(code, label):
    assert detect_alarms({"alarm": code}, {}) == [label]


def test_all_alarm_mappings():
    wrong = [
        key
        for key, label in ALARM_MAP.items()
        if detect_alarms({"alarm": key}, {}) != [label]
    ]
    print("Corrispondenze allarmi errate", len(wrong), "su", len(ALARM_MAP))
    assert wrong == []


async def test_event_window_advances_after_empty_success(hass, api):
    entry = await setup_ok(hass, {"events": ["geofenceEnter"]})
    coordinator = entry.runtime_data
    now = dt_util.utcnow()
    with patch.object(MooxClient, "get_reports_events", return_value=[]) as events:
        await coordinator.import_events(now)
        await coordinator.import_events(now + timedelta(seconds=30))
    first, second = [call.kwargs for call in events.await_args_list]
    assert second["start_time"] == first["end_time"]


async def test_event_duplicate_not_delivered_twice(hass, api):
    entry = await setup_ok(hass, {"events": ["geofenceEnter"]})
    coordinator = entry.runtime_data
    seen = []
    hass.bus.async_listen("moox_track_event", seen.append)
    row = {
        "id": 42,
        "type": "geofenceEnter",
        "deviceId": 101,
        "eventTime": dt_util.utcnow().isoformat(),
    }
    with patch.object(MooxClient, "get_reports_events", return_value=[row]):
        await coordinator.import_events(dt_util.utcnow())
        await coordinator.import_events(dt_util.utcnow())
        await hass.async_block_till_done()
    assert len(seen) == 1


async def test_device_diagnostics_only_selected_device(hass, api):
    entry = await setup_ok(hass)
    registry = dr.async_get(hass)
    if hasattr(registry, "async_get_device_by_identifier"):
        device = registry.async_get_device_by_identifier(
            (DOMAIN, "101"), entry.entry_id
        )
    else:
        device = registry.async_get_device(identifiers={(DOMAIN, "101")})
    assert device is not None
    data = await diagnostics.async_get_device_diagnostics(hass, entry, device)
    other_device_present = "ProvaDue" in json.dumps(data, default=str)
    assert not other_device_present


async def test_diagnostics_no_position_states(hass, api):
    entry = await setup_ok(hass)
    data = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
    output = json.dumps(data, default=str)
    assert not any(value in output for value in ("12.345671", "23.456781"))


async def test_outage_does_not_trigger_reauth(hass, api):
    entry = new_entry(hass)
    client = AsyncMock(spec=MooxClient)
    client.get_devices.side_effect = MooxConnectionException("simulazione offline")
    client.get_positions.return_value = []
    client.get_geofences.return_value = []
    coordinator = MooxServerCoordinator(hass, entry, client)
    # Exercise the former grace-period boundary via the clock.
    from freezegun import freeze_time

    await coordinator.async_refresh()
    with freeze_time(dt_util.utcnow() + timedelta(hours=2), real_asyncio=True):
        await coordinator.async_refresh()
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not isinstance(coordinator.last_exception, ConfigEntryAuthFailed)
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert not coordinator.last_update_success


async def test_bounded_login_attempts():
    """Un solo ciclo, 3 letture concorrenti, servizio sintetico sempre a 503."""
    session = MagicMock()
    session.post.return_value.__aenter__.return_value.status = 503
    client = MooxClient(session, "offline.invalid", 443, "qa", "simulazione")
    real_sleep = asyncio.sleep

    async def skip_wait(_seconds):
        await real_sleep(0)

    with patch("custom_components.moox_track.moox_client.asyncio.sleep", skip_wait):
        results = await asyncio.gather(
            client.get_devices(),
            client.get_positions(),
            client.get_geofences(),
            return_exceptions=True,
        )
    assert all(isinstance(exc, MooxConnectionException) for exc in results)
    print("Tentativi login su 503 simulato", session.post.call_count)
    # Obiettivo interno proposto, il budget attuale del singolo login è tre.
    assert session.post.call_count <= 3


async def test_initial_flow_and_duplicates(hass, api):
    credentials = {"email": "qa@example.invalid", "password": "simulazione"}
    first = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}, data=credentials
    )
    assert first["type"] == "create_entry"
    await hass.async_block_till_done()
    assert first["result"].state is ConfigEntryState.LOADED
    with patch.object(MooxClient, "get_server") as validate:
        again = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}, data=credentials
        )
    validate.assert_not_awaited()
    assert again["type"] == "abort"
    assert again["reason"] == "single_instance_allowed"


async def test_missing_status_is_unknown(hass, api):
    del api[0].return_value[0]["status"]
    entry = await setup_ok(hass)
    registry = er.async_get(hass)
    registered = er.async_entries_for_config_entry(registry, entry.entry_id)
    status = next(e for e in registered if e.unique_id == "101_device_status")
    state = hass.states.get(status.entity_id)
    assert state is not None and state.state == "unknown"


async def test_reauth_reloads_once(hass, api):
    """Un'entry già caricata può richiedere nuove credenziali durante il polling."""
    entry = await setup_ok(hass)
    entry.async_start_reauth(hass)
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload_entry:
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"],
            {"email": entry.data["email"], "password": "simulazione-due"},
        )
        await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED
    print("Ricaricamenti al rinnovo delle credenziali", reload_entry.await_count)
    assert reload_entry.await_count == 1


async def test_new_device_added_once(hass, api):
    entry = await setup_ok(hass)
    api[0].return_value.append({"id": 303, "name": "ProvaTre", "status": "online"})
    api[1].return_value.append(
        {
            "deviceId": 303,
            "latitude": 12.345673,
            "longitude": 23.456783,
            "accuracy": 8,
            "attributes": {},
        }
    )
    for _ in range(2):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert len(hass.states.async_all("device_tracker")) == 3


async def test_recovery_after_short_outage(hass, api):
    entry = await setup_ok(hass)
    api[1].side_effect = MooxConnectionException("simulazione offline")
    await entry.runtime_data.async_refresh()
    api[1].side_effect = None
    api[1].return_value[0]["latitude"] = 12.345675
    await entry.runtime_data.async_refresh()
    assert entry.runtime_data.last_update_success
    assert entry.runtime_data.data[101]["position"]["latitude"] == 12.345675


async def test_migration_from_2_0(hass, api):
    """Configurazione username del tag 2.0, schema versione 1."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        version=1,
        data={
            "username": "qa@example.invalid",
            "password": "simulazione",
            "host": "app.moox.it",
            "port": 443,
            "ssl": True,
            "verify_ssl": True,
        },
        options={"max_accuracy": 25},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == 2
    assert entry.data["email"] == "qa@example.invalid"
    assert "username" not in entry.data
    assert entry.options["max_accuracy"] == 25


async def test_webhook_only_needs_guided_relink(hass, api):
    """Caso sintetico con il solo campo richiesto dal codice del tag 1.8."""
    entry = MockConfigEntry(
        domain=DOMAIN, version=1, data={"webhook_id": "simulazione-pre-2"}
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is not ConfigEntryState.MIGRATION_ERROR
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN)
