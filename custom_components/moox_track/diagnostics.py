"""Diagnostics platform for MOOX Track.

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

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import MooxServerCoordinatorDataDevice
from .helpers import get_coordinator_from_entry


def _summary(item: MooxServerCoordinatorDataDevice) -> dict[str, bool]:
    """Allowlist operational signals only. Entity states can also carry GPS data."""
    return {
        "has_fix": item["position"].get("latitude") is not None,
        "has_geofence": item["geofence"] is not None,
        "retained_fix": item["retained_fix"],
        "has_status": item["device"].get("status") is not None,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> dict[str, Any]:
    """Return no account, device, custom attribute, or location identifiers."""
    coordinator = get_coordinator_from_entry(config_entry)
    return {
        "update_success": coordinator.last_update_success,
        "last_success_age_seconds": max(
            0, int((dt_util.utcnow() - coordinator.last_contact).total_seconds())
        )
        if coordinator.last_contact
        else None,
        "geofences_available": coordinator.geofences_available,
        "events_enabled": bool(coordinator.events),
        "accuracy_filter_enabled": bool(coordinator.max_accuracy),
        "devices": [_summary(item) for item in (coordinator.data or {}).values()],
    }


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry, device: dr.DeviceEntry
) -> dict[str, Any]:
    """Return only the selected device. Missing matches must not expand the scope."""
    coordinator = get_coordinator_from_entry(entry)
    for device_id, item in (coordinator.data or {}).items():
        if (DOMAIN, str(device_id)) in device.identifiers:
            return {
                "update_success": coordinator.last_update_success,
                "device": _summary(item),
            }
    return {"device": None}
