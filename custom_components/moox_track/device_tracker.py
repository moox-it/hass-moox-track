"""Device tracker platform for MOOX Track.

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

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import ATTR_CATEGORY, ATTR_MOOX_ID, ATTR_TRACKER, DOMAIN
from .coordinator import MooxServerCoordinatorDataDevice
from .entity import MooxServerEntity
from .helpers import get_coordinator_from_entry

# All read-only entities share the coordinator's snapshot.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up device tracker entities."""
    coordinator = get_coordinator_from_entry(entry)
    processed_device_ids: set[int] = set()

    def _async_add_new_entities() -> None:
        if not coordinator.data:
            return
        new_entities: list[MooxDeviceTracker] = []
        for device_id, device_data in coordinator.data.items():
            if device_id in processed_device_ids:
                continue
            new_entities.append(MooxDeviceTracker(coordinator, device_data["device"]))
            processed_device_ids.add(device_id)
        if new_entities:
            async_add_entities(new_entities)

    _async_add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_entities))


class MooxDeviceTracker(MooxServerEntity, TrackerEntity):
    """Represent a MOOX device tracker."""

    _attr_has_entity_name = True
    _attr_name = "[01·TRK]"
    _attr_source_type = SourceType.GPS

    def _apply_data(self, data: MooxServerCoordinatorDataDevice) -> None:
        device = data["device"]
        position = data["position"]
        self._attr_extra_state_attributes = {
            **data["attributes"],
            ATTR_CATEGORY: device.get("category"),
            ATTR_MOOX_ID: device.get("id"),
            ATTR_TRACKER: DOMAIN,
        }
        if data["retained_fix"]:
            self._attr_extra_state_attributes["moox_fix_retained"] = True
        self._attr_latitude = position.get("latitude")
        self._attr_longitude = position.get("longitude")
        self._attr_location_accuracy = position.get("accuracy") or 0
