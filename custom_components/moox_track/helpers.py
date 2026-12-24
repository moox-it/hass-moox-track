"""Helper functions for MOOX Track.

Copyright 2025 MOOX SRLS
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

from __future__ import annotations

from math import isfinite
from typing import TYPE_CHECKING, Any, Iterable, cast

from homeassistant.const import MAX_LENGTH_STATE_STATE

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .coordinator import MooxServerCoordinator

from .moox_client import DeviceModel, GeofenceModel, PositionModel


def get_device(device_id: int, devices: list[DeviceModel]) -> DeviceModel | None:
    """Return the device with the given ID."""
    return next(
        (dev for dev in devices if dev.get("id") == device_id),
        None,
    )


def finite_number(value: Any) -> float | None:
    """Keep numeric strings, but never turn a flag or invalid value into a reading."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None


def _integer_code(value: object) -> int | None:
    """Parse an integer ID or code without truncating floats or accepting flags."""
    if type(value) is int:
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdecimal():
        try:
            return int(value)
        except ValueError:
            # Python limits the size of decimal input.
            return None
    return None


def _normalize_id_list(raw_ids: Iterable[Any]) -> list[int]:
    """Accept only positive geofence IDs."""
    return [n for raw in raw_ids if (n := _integer_code(raw)) is not None and n > 0]


def get_first_geofence(
    geofences: list[GeofenceModel],
    target: list[int],
) -> GeofenceModel | None:
    """Return the first matching geofence."""
    if not target or not geofences:
        return None
    normalized_target = set(_normalize_id_list(target))
    if not normalized_target:
        return None
    for geofence in geofences:
        if (
            isinstance(geofence, dict)
            and _integer_code(geofence.get("id")) in normalized_target
        ):
            return geofence
    return None


def get_geofence_ids(
    device: DeviceModel,
    position: PositionModel,
) -> list[int]:
    """An explicit empty position list clears older device membership."""
    geofence_ids = position.get("geofenceIds")
    if isinstance(geofence_ids, list):
        return _normalize_id_list(geofence_ids)

    geofence_ids = device.get("geofenceIds")
    if isinstance(geofence_ids, list):
        return _normalize_id_list(geofence_ids)

    return []


def get_coordinator_from_entry(entry: ConfigEntry) -> MooxServerCoordinator:
    """Get coordinator from config entry."""
    from .coordinator import MooxServerCoordinator

    coordinator = cast(MooxServerCoordinator, entry.runtime_data)
    if coordinator is None:
        raise RuntimeError("MOOX Track coordinator is not available")
    return coordinator


def convert_event_code_to_text(
    event_code: object,
    attributes: dict[str, Any],
) -> str | None:
    """Convert numeric event code to readable text."""
    code = _integer_code(event_code)
    if code == 0:
        return None
    if code is None:
        # Preserve text from older trackers without turning objects into states.
        if not isinstance(event_code, str) or not event_code.strip():
            return None
        fallback = f"Unknown Event ({event_code})"
        return fallback if len(fallback) <= MAX_LENGTH_STATE_STATE else None
    event_map = {
        239: "Ignition Event",
        240: "Motion Event",
        246: "Towing Event",
        249: "Jamming Event",
        252: "Battery Event",
    }
    label = event_map.get(code, f"Unknown Event ({code})")
    return label if len(label) <= MAX_LENGTH_STATE_STATE else None


ALARM_MAP = {
    "general": "General Alarm",
    "sos": "SOS",
    "vibration": "Vibration",
    "movement": "Movement",
    "lowspeed": "Low Speed",
    "overspeed": "Overspeed",
    "fallDown": "Possible Fall Detected",
    "lowPower": "Battery Voltage Below Limit",
    "lowBattery": "GPS Battery Is Low",
    "fault": "Vehicle Failure Code Detected",
    "powerOff": "Ignition Off",
    "powerOn": "Ignition On",
    "door": "Door",
    "lock": "Lock",
    "unlock": "Unlock",
    "geofence": "Area",
    "geofenceEnter": "Enter Area",
    "geofenceExit": "Exit Area",
    "gpsAntennaCut": "GPS Antenna Removed",
    "accident": "Possible Accident Detected",
    "tow": "Possible Vehicle Towing Detected",
    "idle": "Excessive Idling",
    "highRpm": "High RPM",
    "hardAcceleration": "Harsh Acceleration Detected",
    "hardBraking": "Harsh Braking Detected",
    "hardCornering": "Harsh Steering Detected",
    "laneChange": "Lane Change Detected",
    "fatigueDriving": "Tired Driver",
    "powerCut": "GPS Disconnected From Battery",
    "powerRestored": "Alarm Cleared, GPS Connected To Battery",
    "jamming": "Possible Jamming Attempt Detected",
    "temperature": "Temperature",
    "parking": "Parking",
    "shock": "Impact",
    "bonnet": "Bonnet",
    "footBrake": "Foot Brake",
    "fuelLeak": "Fuel Leak",
    "tampering": "Tampering",
    "removing": "Removing",
}


_ALARM_LABELS = {key.casefold(): label for key, label in ALARM_MAP.items()}


def detect_alarms(
    attributes: dict[str, Any],
    position: PositionModel,
    *,
    legacy: bool = False,
) -> list[str]:
    """Keep exact historical spelling for installations relying on it."""
    alarm_value = attributes.get("alarm")
    if not isinstance(alarm_value, str) or not alarm_value.strip():
        return []
    alarm_value = alarm_value.strip()

    labels = ALARM_MAP if legacy else _ALARM_LABELS
    alarm_description = labels.get(alarm_value.lower())

    if alarm_description:
        return [alarm_description]

    label = alarm_value.title()
    return [label] if len(label) <= MAX_LENGTH_STATE_STATE else []


def detect_warnings(
    attributes: dict[str, Any],
    position: PositionModel,
) -> list[str]:
    """Detect warning conditions from attributes."""
    sleep_mode = finite_number(attributes.get("io200"))
    if sleep_mode is not None and sleep_mode > 0:
        return ["Sleep Mode Active"]

    result = attributes.get("result")
    if isinstance(result, str) and result.strip():
        return ["Configuration Received"]

    sat = attributes.get("sat")
    rssi = finite_number(attributes.get("rssi"))
    if (sat is None or finite_number(sat) == 0) and rssi is not None and rssi > 0:
        return ["Approximate Position"]

    return []


def _obd_integer(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not isfinite(value):
        return None
    return int(value)


def process_obdii_data(attributes: dict[str, Any]) -> dict[str, Any]:
    """Process OBD-II diagnostic data."""
    obdii: dict[str, Any] = {
        "rpm": None,
        "fuel": None,
        "dtc_codes": None,
        "dtc_count": None,
        "has_errors": None,
    }

    io36 = attributes.get("io36")
    if io36 is not None:
        obdii["rpm"] = _obd_integer(io36)

    io48 = attributes.get("io48")
    if io48 is not None:
        obdii["fuel"] = _obd_integer(io48)

    io281 = attributes.get("io281")
    if io281 is not None and io281 != "":
        obdii["dtc_codes"] = str(io281)

    io30 = _obd_integer(attributes.get("io30"))
    if io30 is not None and io30 >= 0:
        obdii["dtc_count"] = io30
        obdii["has_errors"] = obdii["dtc_count"] > 0

    return obdii


def detect_configuration_received(attributes: dict[str, Any]) -> dict[str, Any]:
    """Detect when device has received a configuration command."""
    configuration: dict[str, Any] = {
        "received": False,
        "result": None,
        "parameters": [],
    }

    result = attributes.get("result")
    if result is None or result == "":
        return configuration

    result_str = str(result)
    if "New value " in result_str:
        configuration["received"] = True
        configuration["result"] = result_str

        param_string = result_str.replace("New value ", "").strip()
        param_strings = param_string.split(",")

        for param_string_item in param_strings:
            param_string_item = param_string_item.strip()
            if "=" in param_string_item:
                parts = param_string_item.split("=", 1)
                if len(parts) == 2:
                    parameter = {
                        "id": parts[0].strip(),
                        "value": parts[1].strip(),
                    }
                    configuration["parameters"].append(parameter)

    return configuration
