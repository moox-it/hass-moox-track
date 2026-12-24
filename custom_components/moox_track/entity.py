"""Base entity for MOOX Track.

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

from abc import abstractmethod

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import MooxServerCoordinator, MooxServerCoordinatorDataDevice
from .moox_client import DeviceModel


class MooxServerEntity(CoordinatorEntity[MooxServerCoordinator]):
    """Base entity for MOOX Track."""

    def __init__(
        self,
        coordinator: MooxServerCoordinator,
        device: DeviceModel,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.device_id = device["id"]
        device_model = device.get("model", "")
        if device_model == "FMB920":
            device_model = "FMx920"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(self.device_id))},
            model=device_model,
            name=device["name"],
            manufacturer="MOOX",
        )
        self._attr_unique_id = str(self.device_id)

    @property
    def available(self) -> bool:
        """A last known position is not a successful live poll."""
        return super().available and self.device_id in (self.coordinator.data or {})

    @abstractmethod
    def _apply_data(self, data: MooxServerCoordinatorDataDevice) -> None:
        """Update cached HA attributes from the current device snapshot."""

    @callback
    def _handle_coordinator_update(self) -> None:
        """Keep the previous snapshot on failure and let HA signal unavailability."""
        if self.available:
            self._apply_data(self.coordinator.data[self.device_id])
        super()._handle_coordinator_update()

    async def async_added_to_hass(self) -> None:
        """Set the initial value and subscribe to changes."""
        if self.available:
            self._apply_data(self.coordinator.data[self.device_id])
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"{DOMAIN}_{self.device_id}",
                self.async_write_ha_state,
            )
        )
        await super().async_added_to_hass()
