"""Contract tests with Home Assistant's registry, state machine and automation engine."""

import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.moox_track.const import DOMAIN, EVENTS
from custom_components.moox_track.helpers import (
    ALARM_MAP,
    convert_event_code_to_text,
    detect_alarms,
    detect_warnings,
    get_first_geofence,
    get_geofence_ids,
)
from custom_components.moox_track.moox_client import MooxClient, MooxConnectionException

from .test_moox import api as api
from .test_moox import setup_ok

REFERENCE = json.loads((Path(__file__).parent / "fixtures" / "2.0.2.json").read_text())
ALARM = "101_position_alarms"
TRACKER = "101"
IGNITION = "101_position_attributes_ignition"


def ids(hass, entry):
    return {
        row.unique_id: [row.entity_id, row.disabled]
        for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if row.unique_id.split("_")[0] == "101"
    }


async def refresh(hass, entry):
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_optional_position_states_and_recovery(hass, api):
    """A missing value, an active report and an outage are different states."""
    devices, positions = api
    for device in devices.return_value:
        device["geofenceIds"] = []
    first, second = positions.return_value
    idle = {"sat": 8, "rssi": 3, "io200": 0, "event": 0}
    first["attributes"] = idle.copy()
    second["attributes"] = dict(idle, alarm="movement", event=239)
    with patch.object(
        MooxClient, "get_geofences", return_value=[{"id": 7, "name": "Area A"}]
    ):
        entry = await setup_ok(hass)
        registry = er.async_get(hass)

        def states(device):
            return tuple(
                hass.states.get(
                    registry.async_get_entity_id("sensor", DOMAIN, f"{device}_{field}")
                ).state
                for field in (
                    "geofence_name",
                    "position_warnings",
                    "position_alarms",
                    "position_attributes_event",
                )
            )

        assert states(101) == ("unknown",) * 4
        assert states(202) == ("unknown", "unknown", "Movement", "Ignition Event")
        # A visible area alone does not establish membership. Older servers
        # supply IDs on the device when the position omits them.
        devices.return_value[0]["geofenceIds"] = ["7"]
        first["attributes"] = dict(idle, alarm="movement", event=240, io200=1)
        await refresh(hass, entry)
        assert states(101) == (
            "Area A",
            "Sleep Mode Active",
            "Movement",
            "Motion Event",
        )
        first.update(geofenceIds=[], attributes=idle.copy())
        await refresh(hass, entry)
        assert states(101) == ("unknown",) * 4
        assert states(202) == ("unknown", "unknown", "Movement", "Ignition Event")
        positions.side_effect = MooxConnectionException("simulated")
        await refresh(hass, entry)
        assert states(101) == states(202) == ("unavailable",) * 4
        positions.side_effect = None
        first.update(geofenceIds=[7], attributes=dict(idle, sat=0))
        await refresh(hass, entry)
        assert states(101) == ("Area A", "Approximate Position", "unknown", "unknown")
        assert states(202) == ("unknown", "unknown", "Movement", "Ignition Event")


@pytest.mark.parametrize(
    "raw, expected",
    [
        (" 239 ", "Ignition Event"),
        ("0", None),
        (999, "Unknown Event (999)"),
        ("vendorCode", "Unknown Event (vendorCode)"),
        ("9" * 256, None),
        ("x" * 256, None),
        ([], None),
        ({"code": 239}, None),
        (True, None),
        (" ", None),
    ],
)
def test_optional_event_payload(raw, expected):
    assert convert_event_code_to_text(raw, {}) == expected


@pytest.mark.parametrize(
    "attrs, expected",
    [
        ({"io200": "0", "sat": "5"}, []),
        ({"sat": "0", "rssi": "2"}, ["Approximate Position"]),
        ({"io200": "0", "result": "OK"}, ["Configuration Received"]),
        ({"io200": "1", "result": "OK"}, ["Sleep Mode Active"]),
        ({"io200": " ", "result": " "}, []),
        ({"sat": "invalid", "rssi": 3}, []),
        ({"sat": 0, "rssi": "inf"}, []),
        ({"io200": True, "sat": False, "rssi": 4}, []),
    ],
)
def test_optional_warning_payload(attrs, expected):
    assert detect_warnings(attrs, {}) == expected


@pytest.mark.parametrize("bad", [True, 1.7, float("inf"), {}, "1.5"])
def test_optional_geofence_invalid_id(bad):
    assert get_geofence_ids({"geofenceIds": [bad, "7"]}, {}) == [7]
    assert get_first_geofence([{"id": bad, "name": "Area A"}], [1]) is None


@pytest.mark.parametrize(
    "bad", [" ", True, ["movement"], {"code": "movement"}, "x" * 256]
)
def test_optional_invalid_alarm(bad):
    assert detect_alarms({"alarm": bad}, {}) == []


@pytest.mark.parametrize("language", ["en", "it"])
async def test_exact_registry_202_and_reload(hass, api, language):
    """The snapshot was collected with the unmodified Git tag in both languages."""
    hass.config.language = language
    entry = await setup_ok(hass)
    original = REFERENCE["GOLDEN" + language]
    assert len(original) == 41
    assert ids(hass, entry) == original
    before = er.async_get(hass).async_get(original[ALARM][0])
    er.async_get(hass).async_update_entity(
        before.entity_id, new_entity_id="sensor.furgone_allarme", name="Furgone"
    )
    api[0].return_value[0]["name"] = "Renamed by server"
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert ids(hass, entry) == {**original, ALARM: ["sensor.furgone_allarme", False]}
    after = er.async_get(hass).async_get("sensor.furgone_allarme")
    assert after.name == "Furgone" and after.device_id == before.device_id
    assert after.id == before.id


@pytest.mark.parametrize("legacy", [True, False])
async def test_all_sensor_states_legacy_and_canonical(hass, api, legacy):
    entry = await setup_ok(hass, {} if legacy else {"legacy_alarm_states": False})
    entity_id = ids(hass, entry)[ALARM][0]
    assert set(REFERENCE["ALARMS"]) == set(ALARM_MAP)
    for code, label in ALARM_MAP.items():
        api[1].return_value[0]["attributes"]["alarm"] = code
        await refresh(hass, entry)
        state = hass.states.get(entity_id)
        assert state.state == (REFERENCE["ALARMS"][code] if legacy else label), code
        assert state.attributes["alarm_code"] == code
        assert state.attributes["alarm_label"] == label
    del api[1].return_value[0]["attributes"]["alarm"]
    await refresh(hass, entry)
    state = hass.states.get(entity_id)
    assert state.state == "unknown"
    assert "alarm_code" not in state.attributes


@pytest.mark.parametrize(
    "code,label", [("newAlarm", "Newalarm"), ("GEOFENCEENTER", "Enter Area"), ("", "")]
)
def test_unrecognized_empty_case(code, label):
    assert detect_alarms({"alarm": code}, {}) == ([label] if label else [])


@pytest.mark.parametrize("upgraded", [True, False])
async def test_real_state_and_bus_triggers(hass, api, upgraded, tmp_path, monkeypatch):
    """Exercise actions rather than comparing just the published event."""
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    form = {"events": ["geofenceEnter"]}
    if upgraded:
        entry = await setup_ok(hass, form)
        expected = "Geofenceenter"
    else:
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "user"},
            data={"email": "qa@example.invalid", "password": "simulazione"},
        )
        entry = result["result"]
        await hass.async_block_till_done()
        assert entry.options["legacy_alarm_states"] is False
        assert entry.options["require_accuracy"] is True
        options = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(options["flow_id"], form)
        await hass.async_block_till_done()
        assert entry.options["legacy_alarm_states"] is False
        expected = "Enter Area"
    registered = ids(hass, entry)
    result_log = []
    hass.bus.async_listen(
        "moox_test_action", lambda event: result_log.append(event.data["rule"])
    )
    device_id = er.async_get(hass).async_get(registered[TRACKER][0]).device_id
    assert device_id
    trigger_map = {
        "registry": {
            "trigger": "event",
            "event_type": "moox_track_event",
            "event_data": {"device_id": device_id, "type": "geofenceEnter"},
        },
        "text": {"trigger": "state", "entity_id": registered[ALARM][0], "to": expected},
        "label": {
            "trigger": "state",
            "entity_id": registered[ALARM][0],
            "attribute": "alarm_label",
            "to": "Enter Area",
        },
        "ignition": {
            "trigger": "state",
            "entity_id": registered[IGNITION][0],
            "to": "on",
        },
        "bus": {
            "trigger": "event",
            "event_type": "moox_track_event",
            "event_data": {
                "event": "geofence_enter",
                "type": "geofenceEnter",
                "device_moox_id": 101,
            },
        },
    }
    config = [
        {
            "alias": name,
            "triggers": [trigger],
            "actions": [{"event": "moox_test_action", "event_data": {"rule": name}}],
        }
        for name, trigger in trigger_map.items()
    ]
    assert await async_setup_component(hass, "automation", {"automation": config})
    await hass.async_block_till_done()
    assert len(hass.states.async_all("automation")) == 5
    api[1].return_value[0]["attributes"].update(alarm="geofenceEnter", ignition=True)
    await refresh(hass, entry)
    await refresh(hass, entry)
    now = dt_util.utcnow()
    row = {
        "id": 123,
        "type": "geofenceEnter",
        "deviceId": 101,
        "eventTime": now.isoformat(),
        "attributes": {"key": "value"},
    }
    payload = []
    hass.bus.async_listen(
        "moox_track_event", lambda event: payload.append(dict(event.data))
    )
    with patch.object(MooxClient, "get_reports_events", return_value=[row]):
        for n in range(2):
            await entry.runtime_data.import_events(now + timedelta(seconds=30 * n))
            await hass.async_block_till_done()
    assert sorted(result_log) == ["bus", "ignition", "label", "registry", "text"]
    assert payload[0].pop("device_id") == device_id
    assert payload == [
        {
            "device_moox_id": 101,
            "device_name": "ProvaUno",
            "event": "geofence_enter",
            "type": "geofenceEnter",
            "serverTime": row["eventTime"],
            "attributes": {"key": "value"},
        }
    ]


async def test_filter_stable_location_and_live_telemetry(hass, api):
    point = api[1].return_value[0]
    point.update(fixTime="2026-01-01T10:00:00Z", geofenceIds=[5])
    with patch.object(
        MooxClient, "get_geofences", return_value=[{"id": 5, "name": "Area A"}]
    ) as fences:
        entry = await setup_ok(hass, {"max_accuracy": 25})
        reg = ids(hass, entry)
        tracker = reg[TRACKER][0]
        prior = hass.states.get(tracker)
        changes = []
        hass.bus.async_listen(
            "state_changed",
            lambda event: (
                changes.append(event.data["new_state"].state)
                if event.data["entity_id"] == tracker and event.data["new_state"]
                else None
            ),
        )
        point.update(
            accuracy=150,
            latitude=43.0,
            fixTime="2026-01-01T10:01:00Z",
            attributes={"alarm": "powerCut", "ignition": True},
        )
        await refresh(hass, entry)
        state = hass.states.get(tracker)
        assert state.state == prior.state
        assert state.attributes["latitude"] == prior.attributes["latitude"]
        assert state.attributes["moox_fix_retained"] is True
        assert (
            entry.runtime_data.data[101]["position"]["fixTime"]
            == "2026-01-01T10:00:00Z"
        )
        assert hass.states.get(reg[IGNITION][0]).state == "on"
        assert hass.states.get(reg[ALARM][0]).attributes["alarm_code"] == "powerCut"
        point.update(accuracy=25, latitude=12.346)
        fences.side_effect = MooxConnectionException("simulated")
        await refresh(hass, entry)
        state = hass.states.get(tracker)
        assert entry.runtime_data.last_update_success
        assert state.attributes["latitude"] == 12.346
        assert "moox_fix_retained" not in state.attributes
        assert hass.states.get(reg["101_geofence_name"][0]).state == "Area A"
        assert all(value == prior.state for value in changes)
        point["geofenceIds"] = []
        await refresh(hass, entry)
        assert hass.states.get(reg["101_geofence_name"][0]).state == "unknown"


async def test_preserve_event_vocabulary(hass, api):
    entry = await setup_ok(hass, {"events": list(EVENTS)})
    now = dt_util.utcnow()
    seen = []
    hass.bus.async_listen("moox_track_event", lambda event: seen.append(event.data))
    rows = [
        {"id": index, "type": code, "deviceId": 101, "eventTime": now.isoformat()}
        for index, code in enumerate(EVENTS, 1)
    ]
    with patch.object(MooxClient, "get_reports_events", return_value=rows):
        await entry.runtime_data.import_events(now)
        await hass.async_block_till_done()
    assert {row["type"]: row["event"] for row in seen} == REFERENCE["EVENTS"]
    assert len(seen) == 20


@pytest.mark.parametrize(
    "language,readme", [("en", "README.md"), ("it", "README_it.md")]
)
async def test_readme_automations(hass, api, language, readme, tmp_path, monkeypatch):
    """Run each editor example through HA and capture actual local notifications."""
    from homeassistant.components import persistent_notification
    from homeassistant.core import callback
    from homeassistant.util.yaml import parse_yaml

    hass.config.language = language
    text = await hass.async_add_executor_job(
        (Path(__file__).parents[1] / readme).read_text
    )
    translations = (
        Path(__file__).parents[1] / "custom_components" / DOMAIN / "translations"
    )
    labels = json.loads(
        await hass.async_add_executor_job((translations / f"{language}.json").read_text)
    )["entity"]["sensor"]
    for key in ("geofence", "event", "alarms", "warnings"):
        assert labels[key]["name"] in text
    rules = [
        parse_yaml(chunk.split("```", 1)[0]) for chunk in text.split("```yaml\n")[1:]
    ]
    assert len(rules) == 3
    expected_titles = {rule["actions"][0]["data"]["title"] for rule in rules}
    entry = await setup_ok(hass, {"events": ["geofenceEnter"]})
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    tracker = ids(hass, entry)["101"][0]
    point = api[1].return_value[0]
    point.update(latitude=hass.config.latitude, longitude=hass.config.longitude)
    await refresh(hass, entry)
    assert hass.states.get(tracker).state == "home"
    assert hass.states.get(tracker).attributes["moox_id"] == 101
    assert await async_setup_component(hass, "persistent_notification", {})
    notifications = []

    @callback
    def capture(update_type, messages):
        if update_type == persistent_notification.UpdateType.ADDED:
            notifications.extend(messages.values())

    unsubscribe = persistent_notification.async_register_callback(hass, capture)
    assert await async_setup_component(hass, "automation", {"automation": rules})
    await hass.async_block_till_done()
    assert len(hass.states.async_all("automation")) == 3
    point.update(
        latitude=12.345671, longitude=23.456781, attributes={"alarm": "movement"}
    )
    await refresh(hass, entry)
    assert hass.states.get(tracker).state == "not_home"
    now = dt_util.utcnow()
    row = {
        "id": 123,
        "type": "geofenceEnter",
        "deviceId": 101,
        "eventTime": now.isoformat(),
    }
    assert len(notifications) == 2
    # Another vehicle with the same name must not trigger the area rule.
    api[0].return_value[1]["name"] = "ProvaUno"
    await refresh(hass, entry)
    other = {**row, "deviceId": 202}
    with patch.object(MooxClient, "get_reports_events", side_effect=[[other], [row]]):
        await entry.runtime_data.import_events(now)
        await hass.async_block_till_done()
        assert len(notifications) == 2
        await entry.runtime_data.import_events(now + timedelta(seconds=30))
        await hass.async_block_till_done()
    assert len(notifications) == 3
    assert {item["title"] for item in notifications} == expected_titles
    assert "ProvaUno" in notifications[-1]["message"]
    api[1].side_effect = MooxConnectionException("offline")
    await refresh(hass, entry)
    assert hass.states.get(tracker).state == "unavailable"
    api[1].side_effect = None
    await refresh(hass, entry)
    assert hass.states.get(tracker).state == "not_home"
    assert len(notifications) == 3
    api[0].return_value[0]["name"] = "Fleet van"
    await refresh(hass, entry)
    with patch.object(
        MooxClient, "get_reports_events", return_value=[dict(row, id=124)]
    ):
        await entry.runtime_data.import_events(now + timedelta(minutes=1))
        await hass.async_block_till_done()
    assert len(notifications) == 4
    assert "Fleet van" in notifications[-1]["message"]
    # A new alarm that started during the outage is deliberately skipped too.
    point["attributes"] = {}
    await refresh(hass, entry)
    assert hass.states.get(ids(hass, entry)[ALARM][0]).state == "unknown"
    api[1].side_effect = MooxConnectionException("offline")
    await refresh(hass, entry)
    point["attributes"] = {"alarm": "movement"}
    api[1].side_effect = None
    await refresh(hass, entry)
    assert hass.states.get(ids(hass, entry)[ALARM][0]).state == "Movement"
    assert len(notifications) == 4
    unsubscribe()


async def test_departure_during_failed_poll(hass, api, tmp_path, monkeypatch):
    """The zone transition is interrupted, but an imported exit is still actionable."""
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    point = api[1].return_value[0]
    point.update(latitude=hass.config.latitude, longitude=hass.config.longitude)
    entry = await setup_ok(hass, {"events": ["geofenceExit"]})
    tracker = ids(hass, entry)[TRACKER][0]
    assert hass.states.get(tracker).state == "home"
    observed = []
    hass.bus.async_listen(
        "moox_test_action", lambda event: observed.append(event.data["rule"])
    )
    rules = [
        {
            "alias": "Departure",
            "triggers": [
                {
                    "trigger": "state",
                    "entity_id": tracker,
                    "from": "home",
                    "to": "not_home",
                }
            ],
            "actions": [{"event": "moox_test_action", "event_data": {"rule": "state"}}],
        },
        {
            "alias": "Cloud exit",
            "triggers": [
                {
                    "trigger": "event",
                    "event_type": "moox_track_event",
                    "event_data": {"event": "geofence_exit", "device_moox_id": 101},
                }
            ],
            "actions": [
                {
                    "event": "moox_test_action",
                    "event_data": {"rule": "{{ trigger.event.data.serverTime }}"},
                }
            ],
        },
    ]
    assert await async_setup_component(hass, "automation", {"automation": rules})
    await hass.async_block_till_done()
    assert len(hass.states.async_all("automation")) == 2
    now = dt_util.utcnow()
    exit_event = {
        "deviceId": 101,
        "type": "geofenceExit",
        "id": 14,
        "eventTime": now.isoformat(),
    }
    with patch.object(
        MooxClient,
        "get_reports_events",
        side_effect=[MooxConnectionException("offline"), [exit_event], [exit_event]],
    ):
        api[1].side_effect = MooxConnectionException("offline")
        await refresh(hass, entry)
        assert hass.states.get(tracker).state == "unavailable"
        await entry.runtime_data.import_events(now)
        api[1].side_effect = None
        point.update(latitude=12.345671, longitude=23.456781)
        await refresh(hass, entry)
        assert hass.states.get(tracker).state == "not_home"
        assert not observed
        for delay in (30, 60):
            await entry.runtime_data.import_events(now + timedelta(seconds=delay))
            await hass.async_block_till_done()
    assert observed == [exit_event["eventTime"]]


@pytest.mark.parametrize("kind", ["speed", "alarm_code"])
async def test_recovery_guard(hass, api, tmp_path, monkeypatch, kind):
    """Exercise the guide's template with both numeric and attribute triggers."""
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    point = api[1].return_value[0]
    point["speed"] = 0
    entry = await setup_ok(hass)
    reg = ids(hass, entry)
    trigger = (
        {
            "trigger": "numeric_state",
            "entity_id": reg["101_position_speed_kmh"][0],
            "above": 50,
        }
        if kind == "speed"
        else {
            "trigger": "state",
            "entity_id": reg[ALARM][0],
            "attribute": "alarm_code",
            "to": "movement",
            "not_from": "unavailable",
        }
    )
    templates = []
    for guide in ("README.md", "README_it.md"):
        text = await hass.async_add_executor_job(
            (Path(__file__).parents[1] / guide).read_text
        )
        templates.append(text.split("```jinja\n")[1].split("```", 1)[0].strip())
    assert templates[0] == templates[1]
    condition = templates[0]
    rules = [
        {
            "alias": name,
            "triggers": [dict(trigger)],
            "conditions": conditions,
            "actions": [{"event": "moox_test_action", "event_data": {"rule": name}}],
        }
        for name, conditions in (
            ("plain", []),
            ("guarded", [{"condition": "template", "value_template": condition}]),
        )
    ]
    observed = []
    hass.bus.async_listen(
        "moox_test_action", lambda event: observed.append(event.data["rule"])
    )
    assert await async_setup_component(hass, "automation", {"automation": rules})
    await hass.async_block_till_done()
    point.update(speed=40, attributes={"alarm": "movement"})
    await refresh(hass, entry)
    assert sorted(observed) == ["guarded", "plain"]
    api[1].side_effect = MooxConnectionException("offline")
    await refresh(hass, entry)
    api[1].side_effect = None
    await refresh(hass, entry)
    assert sorted(observed) == ["guarded", "plain", "plain"]


async def test_slow_start_keeps_events_until_triggers_are_ready(
    hass, api, tmp_path, monkeypatch, caplog
):
    """Do not mark a recovered event seen before HA has attached the automation."""
    from homeassistant.core import CoreState

    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    hass.set_state(CoreState.not_running)
    entry = await setup_ok(hass, {"events": ["geofenceEnter"]})
    coord = entry.runtime_data
    cursor = coord._last_event_import
    received = []
    hass.bus.async_listen("old_trigger_action", received.append)
    rule = {
        "alias": "Vehicle arrival",
        "trigger": [
            {
                "platform": "event",
                "event_type": "moox_track_event",
                "event_data": {"device_moox_id": 101, "event": "geofence_enter"},
            }
        ],
        "action": [{"event": "old_trigger_action"}],
    }
    assert await async_setup_component(hass, "automation", {"automation": [rule]})
    await hass.async_block_till_done()
    row = {"deviceId": 101, "eventId": 77, "type": "geofenceEnter"}
    with patch.object(MooxClient, "get_reports_events", return_value=[row]) as history:
        await coord.import_events(cursor + timedelta(seconds=30))
        await hass.async_block_till_done()
        during_start = (len(received), history.await_count, coord._last_event_import)
        await hass.async_start()
        await hass.async_block_till_done()
        for seconds in (60, 90):
            await coord.import_events(cursor + timedelta(seconds=seconds))
            await hass.async_block_till_done()
    assert len(received) == 1
    assert during_start == (0, 0, cursor)
    assert history.await_args_list[0].kwargs["start_time"] == cursor
    assert "DeviceEntry.config_entries" not in caplog.text
