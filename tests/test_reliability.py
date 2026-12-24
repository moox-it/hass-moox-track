"""Recovery, upgrades, missing data and diagnostics with the real integration."""

import asyncio
import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from custom_components.moox_track.const import DOMAIN
from custom_components.moox_track.helpers import process_obdii_data
from custom_components.moox_track.moox_client import (
    MooxAuthenticationException,
    MooxClient,
    MooxConnectionException,
    MooxSessionExpiredException,
)

from .compat import HA_VERSION, AwesomeVersion, MockConfigEntry
from .test_moox import api as api
from .test_moox import new_entry, setup_ok

if AwesomeVersion(HA_VERSION) >= "2026.11.0":
    from pytest_homeassistant.components.diagnostics import (
        get_diagnostics_for_config_entry,
        get_diagnostics_for_device,
    )
else:
    from pytest_homeassistant_custom_component.components.diagnostics import (
        get_diagnostics_for_config_entry,
        get_diagnostics_for_device,
    )


@pytest.mark.parametrize("count,selected", [(1, 101), (2, 101), (2, 202), (2, None)])
async def test_downloaded_diagnostics(hass, hass_client, api, count, selected):
    for method in api:
        method.return_value = method.return_value[:count]
    api[1].return_value[0].update(
        address="Example address",
        geofenceIds=[7],
        attributes={"custom": "DoNotExport", "alarm": "powerCut"},
        lastGpsFix={"latitude": 12.345671, "longitude": 23.456781},
    )
    if count == 2:
        del api[0].return_value[1]["status"]
    with patch.object(
        MooxClient,
        "get_geofences",
        return_value=[{"id": 7, "name": "Example zone", "area": "Example polygon"}],
    ):
        entry = await setup_ok(hass, {"custom_attributes": ["custom"]})
        if selected:
            registry = dr.async_get(hass)
            identifier = (DOMAIN, str(selected))
            if hasattr(registry, "async_get_device_by_identifier"):
                device = registry.async_get_device_by_identifier(
                    identifier, entry.entry_id
                )
            else:
                device = registry.async_get_device(identifiers={identifier})
            data = await get_diagnostics_for_device(hass, hass_client, entry, device)
            assert set(data) == {"device", "update_success"}
            assert data["device"] == {
                "has_fix": True,
                "retained_fix": False,
                "has_status": selected == 101,
                "has_geofence": selected == 101,
            }
        else:
            data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
            assert len(data["devices"]) == count
        assert data["update_success"] is True
        payload = json.dumps(data)
        for marker in [
            "ProvaUno",
            "ProvaDue",
            "provauno",
            "provadue",
            "Example",
            "101",
            "202",
            "DoNotExport",
            "12.34567",
            "23.45678",
            "qa@example.invalid",
            "simulazione",
            "powerCut",
        ]:
            assert marker not in payload


async def test_save_one_setting_and_explicit_clear(hass, api):
    options = {
        "update_interval": 180,
        "max_accuracy": 25,
        "events": ["geofenceEnter"],
        "custom_attributes": ["alarm"],
        "skip_accuracy_filter_for": ["alarm"],
        "future_option": "keep",
    }
    entry = await setup_ok(hass, options)
    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload:
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            flow["flow_id"], {"max_accuracy": 18}
        )
        await hass.async_block_till_done()
        assert result["type"] == "create_entry" and reload.await_count == 1
    assert dict(entry.options) == {
        **options,
        "legacy_alarm_states": True,
        "legacy_dtc_zero": True,
        "require_accuracy": False,
        "max_accuracy": 18,
    }
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"], {"events": [], "legacy_alarm_states": False}
    )
    await hass.async_block_till_done()
    assert entry.runtime_data.events == [] and not entry.options["legacy_alarm_states"]
    assert entry.options["update_interval"] == 180


async def test_webhook_relinks_in_place(hass, api):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        data={"webhook_id": "synthetic"},
        options={"max_accuracy": 25},
    )
    entry.add_to_hass(hass)
    old_id = entry.entry_id
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert "webhook_id" in entry.data
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"email": "qa@example.invalid", "password": "synthetic"}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.entry_id == old_id and entry.state is ConfigEntryState.LOADED
    assert entry.data["host"] == "app.moox.it" and "webhook_id" not in entry.data
    assert entry.options["max_accuracy"] == 25
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_reauth_account_mismatch(hass, api):
    entry = await setup_ok(hass)
    entry.async_start_reauth(hass)
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"email": "elsewhere@example.invalid", "password": "synthetic"}
    )
    assert result["errors"] == {"base": "wrong_account"}
    assert entry.data["email"] == "qa@example.invalid"


@pytest.mark.parametrize(
    "failure,reauth",
    [
        (MooxAuthenticationException, True),
        (MooxConnectionException, False),
        (MooxSessionExpiredException, False),
    ],
)
async def test_failed_first_refresh(hass, api, failure, reauth):
    api[0].side_effect = failure("synthetic")
    entry = new_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert bool(hass.config_entries.flow.async_progress_by_handler(DOMAIN)) == reauth
    assert entry.state is (
        ConfigEntryState.SETUP_ERROR if reauth else ConfigEntryState.SETUP_RETRY
    )


@pytest.mark.parametrize(
    "alarm,accepted", [(None, False), ("", False), ("lowBattery", True)]
)
async def test_only_real_exception(hass, api, alarm, accepted):
    api[1].return_value[0].update(accuracy=150, attributes={"alarm": alarm})
    entry = await setup_ok(
        hass,
        {
            "custom_attributes": ["alarm"],
            "skip_accuracy_filter_for": ["alarm"],
            "max_accuracy": 25,
        },
    )
    assert ("latitude" in entry.runtime_data.data[101]["position"]) == accepted


@pytest.mark.parametrize(
    "value,expected", [(None, None), (0, 0), ("bad", None), (4, 4)]
)
def test_missing_obd_is_not_zero(value, expected):
    data = process_obdii_data({"io30": value})
    assert data["dtc_count"] == expected
    assert data["has_errors"] is (None if expected is None else expected > 0)


async def test_event_history_and_reload(hass, api):
    entry = await setup_ok(hass, {"events": ["geofenceEnter"]})
    now = dt_util.utcnow()
    seen = []

    @callback
    def capture(event):
        seen.append(event.data)

    hass.bus.async_listen("moox_track_event", capture)
    first = {
        "id": 45,
        "type": "geofenceEnter",
        "deviceId": 101,
        "eventTime": now.isoformat(),
    }
    rows = [
        first,
        dict(first, id="45"),
        dict(first, id=46),
        dict(first, deviceId=202),
        dict(first, deviceId=303),
    ]
    with patch.object(MooxClient, "get_reports_events", return_value=rows):
        await entry.runtime_data.import_events(now)
        await hass.async_block_till_done()
        assert [row["device_moox_id"] for row in seen] == [101, 101, 202]
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        await entry.runtime_data.import_events(now + timedelta(seconds=30))
        await hass.async_block_till_done()
        assert len(seen) == 3
    with patch.object(
        MooxClient,
        "get_reports_events",
        return_value=[{k: v for k, v in first.items() if k != "id"}] * 2,
    ):
        await entry.runtime_data.import_events(now + timedelta(seconds=60))
        await hass.async_block_till_done()
        assert len(seen) == 5


async def test_event_failure_and_concurrent_imports(hass, api):
    entry = await setup_ok(hass, {"events": ["geofenceEnter"]})
    coord = entry.runtime_data
    before = coord._last_event_import
    now = before + timedelta(seconds=30)
    entered, go = asyncio.Event(), asyncio.Event()

    async def delayed(**kwargs):
        entered.set()
        await go.wait()
        return []

    with patch.object(
        MooxClient,
        "get_reports_events",
        side_effect=MooxConnectionException("simulated"),
    ):
        await coord.import_events(now)
        assert coord._last_event_import == before
    with patch.object(MooxClient, "get_reports_events", side_effect=delayed) as reports:
        task = asyncio.create_task(coord.import_events(now))
        await asyncio.wait_for(entered.wait(), timeout=3)
        await coord.import_events(now)
        go.set()
        await task
        assert reports.await_count == 1
        assert reports.await_args.kwargs["start_time"] == before
        assert coord._last_event_import == now


@pytest.mark.parametrize("legacy,missing", [(True, "0"), (False, "unknown")])
async def test_obd_compatibility(hass, api, legacy, missing):
    from homeassistant.helpers import entity_registry as er

    entry = await setup_ok(hass, {} if legacy else {"legacy_dtc_zero": False})
    registry = er.async_get(hass)
    entity = next(
        row
        for row in er.async_entries_for_config_entry(registry, entry.entry_id)
        if row.unique_id == "101_position_attributes_io30"
    )
    registry.async_update_entity(entity.entity_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(entity.entity_id).state == missing
    for value in (0, 4):
        api[1].return_value[0]["attributes"]["io30"] = value
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(entity.entity_id).state == str(value)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), False, -1])
def test_bad_obd_dtc_inputs(bad):
    assert process_obdii_data({"io30": bad})["dtc_count"] is None


@pytest.mark.parametrize(
    "accuracy,alarm,ok",
    [(None, "powerCut", True), (False, "powerCut", False), (None, None, False)],
)
async def test_absent_precision_and_real_alarm(hass, api, accuracy, alarm, ok):
    api[1].return_value[0].update(accuracy=accuracy, attributes={"alarm": alarm})
    entry = await setup_ok(
        hass,
        {
            "custom_attributes": ["alarm"],
            "skip_accuracy_filter_for": ["alarm"],
            "max_accuracy": 25,
            "require_accuracy": True,
        },
    )
    assert ("latitude" in entry.runtime_data.data[101]["position"]) == ok


async def test_account_normalization_and_unload_cleanup(hass, api):
    entry = new_entry(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "email": " qa@example.invalid "}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    session = entry.runtime_data.client._session
    entry.async_start_reauth(hass)
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"email": "qa@example.invalid", "password": "synthetic"}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data["email"] == "qa@example.invalid"
    assert session.closed
    assert not entry.runtime_data.client._session.closed


async def test_older_tracker_without_precision_still_reports(hass, api):
    del api[1].return_value[0]["accuracy"]
    entry = await setup_ok(hass, {"max_accuracy": 25})
    assert entry.runtime_data.data[101]["position"]["latitude"] == 12.345671


async def test_zones_resolve_while_optional_endpoint_unavailable(hass, api):
    point = api[1].return_value[0]
    point["geofenceIds"] = [7]
    with patch.object(
        MooxClient,
        "get_geofences",
        return_value=[{"id": 7, "name": "A"}, {"id": 8, "name": "B"}],
    ) as fences:
        entry = await setup_ok(hass)
        assert entry.runtime_data.data[101]["geofence"]["name"] == "A"
        fences.side_effect = MooxConnectionException("simulated")
        point["geofenceIds"] = [8]
        await entry.runtime_data.async_refresh()
        assert entry.runtime_data.last_update_success
        assert entry.runtime_data.data[101]["geofence"]["name"] == "B"
        fences.side_effect = None
        fences.return_value = []
        await entry.runtime_data.async_refresh()
        assert entry.runtime_data.data[101]["geofence"] is None


async def test_overlap_retry_late_id_and_no_id(hass, api):
    entry = await setup_ok(hass, {"events": ["alarm"]})
    coord = entry.runtime_data
    start = coord._last_event_import
    late = {
        "type": "alarm",
        "id": 9,
        "deviceId": 101,
        "eventTime": (start + timedelta(seconds=24)).isoformat(),
    }
    seen = []
    hass.bus.async_listen("moox_track_event", seen.append)
    with patch.object(
        MooxClient,
        "get_reports_events",
        side_effect=[[], [late], [late], [{"deviceId": 101, "type": "alarm"}], []],
    ) as reports:
        for i in range(1, 6):
            await coord.import_events(start + timedelta(seconds=30 * i))
            await hass.async_block_till_done()
    assert [c.kwargs["lookback"] for c in reports.await_args_list] == [
        timedelta(seconds=n) for n in (0, 30, 60, 90, 0)
    ]
    assert len(seen) == 2


async def test_bounded_event_resume_after_reload(hass, api):
    from freezegun import freeze_time

    entry = await setup_ok(hass, {"events": ["alarm"]})
    coord = entry.runtime_data
    now = dt_util.utcnow()
    with patch.object(MooxClient, "get_reports_events", return_value=[]):
        await coord.import_events(now)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.runtime_data._last_event_import == now
        with freeze_time(now + timedelta(hours=1), real_asyncio=True):
            await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
            assert entry.runtime_data._last_event_import == now + timedelta(minutes=55)


async def test_old_inflight_import_cannot_fire_after_shutdown(hass, api):
    entry = await setup_ok(hass, {"events": ["alarm"]})
    coord = entry.runtime_data
    seen = []
    hass.bus.async_listen("moox_track_event", seen.append)
    entered, go = asyncio.Event(), asyncio.Event()

    async def delayed(**kwargs):
        entered.set()
        await go.wait()
        return [{"deviceId": 101, "id": 2, "type": "alarm"}]

    with patch.object(MooxClient, "get_reports_events", side_effect=delayed):
        task = asyncio.create_task(coord.import_events(dt_util.utcnow()))
        await asyncio.wait_for(entered.wait(), timeout=3)
        stop = asyncio.create_task(coord.async_shutdown())
        await asyncio.sleep(0)
        go.set()
        await asyncio.gather(task, stop)
        await hass.async_block_till_done()
    assert not seen


async def test_failed_first_refresh_releases_session(hass, api):
    import custom_components.moox_track as integration

    session_factory = integration.async_create_clientsession
    created = []

    def factory(*args, **kwargs):
        session = session_factory(*args, **kwargs)
        created.append(session)
        return session

    api[1].side_effect = MooxConnectionException("simulated")
    entry = new_entry(hass)
    with patch.object(integration, "async_create_clientsession", side_effect=factory):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert len(created) == 1 and created[0].closed


async def test_remove_purges_event_history(hass, api, hass_storage):
    entry = await setup_ok(hass, {"events": ["alarm"]})
    key = f"{DOMAIN}.{entry.entry_id}.events"
    row = {"id": 123, "type": "alarm", "deviceId": 101}
    with patch.object(MooxClient, "get_reports_events", return_value=[row]):
        await entry.runtime_data.import_events(dt_util.utcnow())
    assert key in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_partial_cloud_data_keeps_healthy_trackers(hass, api):
    """One incomplete entry must not hide another vehicle or invent a new ID."""
    entry = await setup_ok(hass)
    tracker = "device_tracker.provauno_01_trk"
    api[1].return_value[1]["attributes"] = ["bad"]
    api[0].return_value[1]["attributes"] = "bad"
    api[0].return_value.extend([None, {}, {"id": 303}, {"id": [], "name": "Bad"}])
    api[1].return_value.extend([None, {"deviceId": []}])
    api[1].return_value[0].update(latitude=45.01, geofenceIds=[7])
    with patch.object(
        MooxClient, "get_geofences", return_value=[None, {"id": 7, "name": "A"}]
    ):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert entry.runtime_data.last_update_success
    assert set(entry.runtime_data.data) == {101, 202}
    assert entry.runtime_data.data[202]["position"]["attributes"] == {}
    assert hass.states.get(tracker).attributes["latitude"] == 45.01
    assert entry.runtime_data.data[101]["geofence"]["name"] == "A"
    assert len(hass.states.async_all("device_tracker")) == 2


async def test_import_only_requested_events(hass, api):
    """Ignore unrelated records before deduplication, including on mixed responses."""
    entry = await setup_ok(hass, {"events": ["geofenceEnter", "vendorEvent"]})
    seen = []

    @callback
    def capture(event):
        seen.append(event.data)

    hass.bus.async_listen("moox_track_event", capture)
    first = {"id": 13, "type": "geofenceEnter", "deviceId": 101}
    rows = [
        dict(first, type="geofenceExit"),
        dict(first, deviceId=[]),
        first,
        dict(first, type="vendorEvent", id=14),
    ]
    with patch.object(MooxClient, "get_reports_events", return_value=rows):
        await entry.runtime_data.import_events(dt_util.utcnow())
        await hass.async_block_till_done()
    assert [row["type"] for row in seen] == ["geofenceEnter", "vendorEvent"]


async def test_filtered_report_times(hass, api):
    """Keep the old GPS time while the two reception timestamps move forward."""
    from homeassistant.helpers import entity_registry as er

    point = api[1].return_value[0]
    point.update(fixTime="2026-01-02T10:00:00Z", speed=8)
    entry = await setup_ok(hass, {"max_accuracy": 25})
    registry = er.async_get(hass)
    enabled = {}
    for key in ("fixTime", "serverTime", "deviceTime"):
        entity = registry.async_get_entity_id("sensor", DOMAIN, f"101_position_{key}")
        registry.async_update_entity(entity, disabled_by=None)
        enabled[key] = entity
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    point.update(
        accuracy=150,
        fixTime="2026-01-02T10:10:00Z",
        deviceTime="2026-01-02T10:10:01Z",
        serverTime="2026-01-02T10:10:03Z",
    )
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(enabled["fixTime"]).state == "2026-01-02T10:00:00Z"
    assert hass.states.get(enabled["serverTime"]).state == point["serverTime"]
    assert hass.states.get(enabled["deviceTime"]).state == point["deviceTime"]
    assert "speed" not in entry.runtime_data.data[101]["position"]


async def test_old_interval_can_be_edited(hass, api):
    entry = await setup_ok(hass, {"update_interval": 15})
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    schema = flow["data_schema"].schema
    key = next(key for key in schema if str(key) == "update_interval")
    assert key.description["suggested_value"] == 30
    assert flow["data_schema"]({})["update_interval"] == 30
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"max_accuracy": 22}
    )
    await hass.async_block_till_done()
    assert result["type"] == "create_entry"
    assert entry.options["update_interval"] == 30
    assert entry.options["max_accuracy"] == 22


async def test_username_only_reauth_stays_on_same_account(hass, api):
    entry = new_entry(hass)
    data = dict(entry.data)
    data["username"] = data.pop("email")
    hass.config_entries.async_update_entry(entry, data=data)
    assert await hass.config_entries.async_setup(entry.entry_id)
    entry.async_start_reauth(hass)
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    wrong = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"email": "other@example.invalid", "password": "synthetic"}
    )
    assert wrong["errors"] == {"base": "wrong_account"}
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"email": data["username"], "password": "synthetic"}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data["email"] == data["username"]
    assert "username" not in entry.data


async def test_invalid_sensor_numbers_recover(hass, api):
    from homeassistant.helpers import entity_registry as er

    entry = await setup_ok(hass)
    registry = er.async_get(hass)
    battery = registry.async_get_entity_id(
        "sensor", DOMAIN, "101_position_attributes_batteryLevel"
    )
    power = registry.async_get_entity_id(
        "sensor", DOMAIN, "101_position_attributes_power"
    )
    registry.async_update_entity(battery, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    attrs = api[1].return_value[0]["attributes"]
    for bad in (True, float("nan"), "NaN", float("inf"), "", "bad"):
        attrs.update(power=bad, batteryLevel=bad)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(battery).state == "unknown"
        assert hass.states.get(power).state == "unknown"
    attrs.update(power="12.4", batteryLevel=88)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(battery).state == "88"
    assert float(hass.states.get(power).state) == 12.4


async def test_filter_off_drops_bad_accuracy_only(hass, api):
    point = api[1].return_value[0]
    entry = await setup_ok(hass, {"max_accuracy": 0, "require_accuracy": True})
    for n, value in enumerate((-1, "bad", False, float("inf"), float("nan"))):
        point.update(accuracy=value, latitude=40 + n)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        state = hass.states.get("device_tracker.provauno_01_trk")
        assert state.attributes["latitude"] == 40 + n
        assert state.attributes["gps_accuracy"] == 0
        assert "moox_fix_retained" not in state.attributes
        assert entry.runtime_data.data[101]["position"].get("accuracy") is None


async def test_position_alarm_takes_precedence_over_blank(hass, api):
    api[0].return_value[0]["attributes"] = {"alarm": None, "di1": False}
    api[1].return_value[0].update(
        accuracy=150, attributes={"alarm": "sos", "di1": True}
    )
    entry = await setup_ok(
        hass,
        {
            "max_accuracy": 25,
            "custom_attributes": ["alarm", "di1"],
            "skip_accuracy_filter_for": ["alarm"],
        },
    )
    item = entry.runtime_data.data[101]
    assert item["attributes"] == {"alarm": "sos", "di1": False}
    assert "latitude" in item["position"]


async def test_resume_reordered_events_with_safe_overlap(hass, api):
    from freezegun import freeze_time

    entry = await setup_ok(hass, {"events": ["geofenceEnter", "alarm"]})
    seen = []

    @callback
    def capture(event):
        seen.append(event.data)

    hass.bus.async_listen("moox_track_event", capture)
    first = {"id": 13, "type": "geofenceEnter", "deviceId": 101}
    cursor = entry.runtime_data._last_event_import + timedelta(minutes=1)
    with patch.object(MooxClient, "get_reports_events", return_value=[first]):
        await entry.runtime_data.import_events(cursor)
        await hass.async_block_till_done()
    with freeze_time(cursor + timedelta(seconds=10), real_asyncio=True):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(
            flow["flow_id"], {"events": ["alarm", "geofenceEnter"]}
        )
        await hass.async_block_till_done()
        with patch.object(
            MooxClient, "get_reports_events", return_value=[first, dict(first, id=14)]
        ) as reports:
            await entry.runtime_data.import_events(dt_util.utcnow())
            await hass.async_block_till_done()
        assert reports.await_args.kwargs["start_time"] == cursor
        assert reports.await_args.kwargs["lookback"] == timedelta(minutes=1)
        assert len(seen) == 2


async def test_reenable_events_without_replaying_disabled_time(hass, api):
    from freezegun import freeze_time

    entry = await setup_ok(hass, {"events": ["alarm"]})
    cursor = dt_util.utcnow()
    with patch.object(MooxClient, "get_reports_events", return_value=[]):
        await entry.runtime_data.import_events(cursor)
    for minute, selected in [(1, []), (2, ["alarm"])]:
        with freeze_time(cursor + timedelta(minutes=minute), real_asyncio=True):
            flow = await hass.config_entries.options.async_init(entry.entry_id)
            await hass.config_entries.options.async_configure(
                flow["flow_id"], {"events": selected}
            )
            await hass.async_block_till_done()
    assert entry.runtime_data._last_event_import == cursor + timedelta(minutes=2)


@pytest.mark.parametrize("event_id,seconds", [(17, 12), (None, 0)])
async def test_reload_never_precedes_subscription(hass, api, event_id, seconds):
    """Cap replay at the initial start time, or at the cursor after ID-less rows."""
    from freezegun import freeze_time

    entry = await setup_ok(hass, {"events": ["alarm"]})
    cursor = entry.runtime_data._last_event_import + timedelta(seconds=12)
    row = {"deviceId": 101, "type": "alarm", "id": event_id}
    with patch.object(MooxClient, "get_reports_events", return_value=[row]):
        await entry.runtime_data.import_events(cursor)
    with freeze_time(cursor + timedelta(seconds=5), real_asyncio=True):
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        with patch.object(MooxClient, "get_reports_events", return_value=[]) as reports:
            await entry.runtime_data.import_events(dt_util.utcnow())
        assert reports.await_args.kwargs["start_time"] == cursor
        assert reports.await_args.kwargs["lookback"] == timedelta(seconds=seconds)


async def test_alarm_exception_requires_custom_attribute(hass, api):
    api[1].return_value[0].update(accuracy=150, attributes={"alarm": "sos"})
    entry = await setup_ok(
        hass, {"max_accuracy": 25, "skip_accuracy_filter_for": ["alarm"]}
    )
    assert "latitude" not in entry.runtime_data.data[101]["position"]


async def test_string_vehicle_id_survives_reload(hass, api):
    """Deduplicate a legacy string ID without changing the public payload type."""
    api[0].return_value[0]["id"] = "101"
    api[1].return_value[0]["deviceId"] = "101"
    entry = await setup_ok(hass, {"events": ["alarm"]})
    observed = []

    @callback
    def capture(event):
        observed.append(event.data["device_moox_id"])

    hass.bus.async_listen("moox_track_event", capture)
    row = {"deviceId": "101", "type": "alarm", "id": 44}
    with patch.object(MooxClient, "get_reports_events", return_value=[row]):
        await entry.runtime_data.import_events(dt_util.utcnow())
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        await entry.runtime_data.import_events(dt_util.utcnow())
        await hass.async_block_till_done()
    assert observed == ["101"]


async def test_application_events_at_one_position(hass, api):
    """Two MOOX events may have one position ID. A reload must replay neither."""
    entry = await setup_ok(hass, {"events": ["alarm", "geofenceEnter"]})
    observed = []

    @callback
    def capture(event):
        observed.append(dict(event.data))

    hass.bus.async_listen("moox_track_event", capture)
    common = {
        "id": 52,
        "positionId": 52,
        "deviceId": 101,
        "fixTime": "2026-01-02 11:30:00",
        "serverTime": "2026-01-02 11:30:01",
        "attributes": {},
    }
    first = {**common, "type": "geofenceEnter", "eventId": 77}
    second = {
        **common,
        "type": "alarm",
        "eventId": 78,
        "attributes": {"alarm": "movement"},
    }
    rows = [
        second,
        first,
        dict(first, eventId="77"),
        dict(first, eventId=79, type="deviceOnline"),
    ]
    with patch.object(MooxClient, "get_reports_events", return_value=rows):
        await entry.runtime_data.import_events(dt_util.utcnow())
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        await entry.runtime_data.import_events(dt_util.utcnow())
        await hass.async_block_till_done()
    assert [row["type"] for row in observed] == ["geofenceEnter", "alarm"]
    for event in observed:
        assert (DOMAIN, "101") in dr.async_get(hass).async_get(
            event.pop("device_id")
        ).identifiers
    assert observed == [
        {
            "device_moox_id": 101,
            "device_name": "ProvaUno",
            "type": raw["type"],
            "event": name,
            "serverTime": common["serverTime"],
            "attributes": raw["attributes"],
        }
        for raw, name in [(first, "geofence_enter"), (second, "alarm")]
    ]


async def test_application_events_in_time_order(hass, api):
    entry = await setup_ok(hass, {"events": ["ignitionOn", "ignitionOff"]})
    received = []

    @callback
    def capture(event):
        received.append(
            (
                event.data["device_moox_id"],
                event.data["event"],
                event.data["serverTime"],
            )
        )

    hass.bus.async_listen("moox_track_event", capture)
    rows = [
        {
            "id": 90,
            "positionId": 90,
            "eventId": 99,
            "deviceId": "101",
            "type": "ignitionOff",
            "fixTime": "2026-01-02 11:55:00",
        },
        {
            "id": 55,
            "positionId": 55,
            "eventId": 63,
            "deviceId": 101,
            "type": "ignitionOn",
            "fixTime": "2026-01-02 11:50:00",
        },
    ]
    with patch.object(MooxClient, "get_reports_events", return_value=rows):
        await entry.runtime_data.import_events(dt_util.utcnow())
        await hass.async_block_till_done()
    assert received == [
        (101, "ignition_on", "2026-01-02 11:50:00"),
        (101, "ignition_off", "2026-01-02 11:55:00"),
    ]


async def test_application_position_id_is_never_an_event_id(hass, api):
    entry = await setup_ok(hass, {"events": ["alarm"]})
    received = []

    @callback
    def capture(event):
        received.append(event.data["serverTime"])

    hass.bus.async_listen("moox_track_event", capture)
    row = {
        "id": 52,
        "positionId": 52,
        "type": "alarm",
        "deviceId": 101,
        "serverTime": "reported",
    }
    with patch.object(
        MooxClient,
        "get_reports_events",
        return_value=[row, dict(row, eventId=None), dict(row, eventId=0)],
    ):
        await entry.runtime_data.import_events(dt_util.utcnow())
        await hass.async_block_till_done()
    assert received == ["reported"] * 3
    assert not entry.runtime_data._overlap_safe


@pytest.mark.parametrize(
    "host,seconds", [("app.moox.it", 300), ("fleet.example.invalid", 30)]
)
async def test_history_window_and_late_arrival(hass, api, host, seconds):
    """Simulate a GPS fix reaching the app two minutes late, across many polls."""
    entry = new_entry(hass, {"events": ["alarm"]})
    hass.config_entries.async_update_entry(entry, data={**entry.data, "host": host})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = entry.runtime_data
    start = coord._last_event_import
    late_fix = start + timedelta(seconds=12)
    received = []
    hass.bus.async_listen("moox_track_event", received.append)

    async def cloud(**query):
        assert query["start_time"] - query["lookback"] >= start
        if (
            query["end_time"] >= late_fix + timedelta(minutes=2)
            and query["start_time"] - query["lookback"] <= late_fix
        ):
            return [
                {
                    "eventId": 73,
                    "deviceId": "101",
                    "type": "alarm",
                    "fixTime": late_fix.isoformat(),
                }
            ]
        return []

    with patch.object(MooxClient, "get_reports_events", side_effect=cloud) as reports:
        for i in range(1, 15):
            await coord.import_events(start + timedelta(seconds=i * 30))
        await hass.async_block_till_done()
    assert reports.await_args.kwargs["lookback"] == timedelta(seconds=seconds)
    assert len(received) == (1 if host == "app.moox.it" else 0)


async def test_history_checkpoint_io_error(hass, api, caplog):
    """Storage errors should not prevent later imports or repeat a delivered event."""
    entry = await setup_ok(hass, {"events": ["alarm"]})
    coord = entry.runtime_data
    start = coord._last_event_import
    seen = []
    hass.bus.async_listen("moox_track_event", seen.append)
    with (
        patch.object(
            MooxClient,
            "get_reports_events",
            return_value=[{"eventId": 5, "deviceId": 101, "type": "alarm"}],
        ),
        patch.object(
            type(coord._event_store), "async_save", side_effect=OSError("disk full")
        ),
    ):
        for i in range(1, 3):
            await coord.import_events(start + timedelta(seconds=30 * i))
        await hass.async_block_till_done()
    assert len(seen) == 1
    assert "only be available in memory" in caplog.text


@pytest.mark.parametrize("batch_size", [0, 1025])
async def test_unsafe_history_does_not_repeat_after_reload(hass, api, batch_size):
    """An ID-less event or a batch too large to deduplicate needs a fresh boundary."""
    from freezegun import freeze_time

    entry = await setup_ok(hass, {"events": ["alarm"]})
    coord = entry.runtime_data
    cursor = coord._last_event_import + timedelta(seconds=30)
    row = {"deviceId": 101, "type": "alarm"}
    rows = [dict(row, eventId=i + 1) for i in range(batch_size)] or [row]
    recorded = []

    @callback
    def capture(event):
        recorded.append(event.data["type"])

    hass.bus.async_listen("moox_track_event", capture)
    with patch.object(MooxClient, "get_reports_events", return_value=rows):
        await coord.import_events(cursor)
    assert len(coord._seen) <= 1024
    with freeze_time(cursor + timedelta(seconds=10), real_asyncio=True):
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        with patch.object(MooxClient, "get_reports_events", return_value=[]) as reports:
            for i in range(2):
                await entry.runtime_data.import_events(
                    dt_util.utcnow() + timedelta(seconds=i * 30)
                )
            assert all(
                call.kwargs["lookback"] == timedelta()
                for call in reports.await_args_list
            )
    assert len(recorded) == len(rows)
