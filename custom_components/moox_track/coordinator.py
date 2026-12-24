"""Data update coordinator for MOOX Track.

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

import asyncio
from collections import OrderedDict
from datetime import datetime, timedelta
from math import isfinite
from typing import Any, TypedDict

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CUSTOM_ATTRIBUTES,
    CONF_EVENTS,
    CONF_MAX_ACCURACY,
    CONF_REQUIRE_ACCURACY,
    CONF_SKIP_ACCURACY_FILTER_FOR,
    CONF_UPDATE_INTERVAL,
    DOMAIN,
    EVENTS,
    LOGGER,
    to_snake_case,
)
from .helpers import get_first_geofence, get_geofence_ids
from .moox_client import (
    DeviceModel,
    EventModel,
    GeofenceModel,
    MooxAuthenticationException,
    MooxClient,
    MooxException,
    PositionModel,
)


class MooxServerCoordinatorDataDevice(TypedDict):
    """Coordinator data for a single device."""

    device: DeviceModel
    geofence: GeofenceModel | None
    position: PositionModel
    attributes: dict[str, Any]
    retained_fix: bool


type MooxServerCoordinatorData = dict[int, MooxServerCoordinatorDataDevice]
EVENT_HISTORY_LIMIT = 1024
LEGACY_EVENT_LOOKBACK = timedelta(seconds=30)
EVENT_RESUME_LIMIT = timedelta(minutes=5)


def _valid_id(value: object) -> bool:
    """Preserve numeric and historical string IDs, ignoring malformed records."""
    return type(value) is int or (isinstance(value, str) and bool(value.strip()))


def _event_identifier(event: EventModel) -> int | str | None:
    """MOOX history uses id for the position, older event feeds for the event."""
    if "eventId" in event:
        return event["eventId"]
    if "positionId" in event and not event.get("eventTime"):
        return None
    return event.get("id")


def _history_order(event: EventModel) -> tuple[str, str, int]:
    """Resolve same-second fixes with receipt time and the numeric event ID."""
    identifier = str(event.get("eventId"))
    number = int(identifier) if len(identifier) <= 20 and identifier.isdecimal() else 0
    return str(event.get("fixTime") or ""), str(event.get("serverTime") or ""), number


def _chronological_events(events: list[EventModel]) -> list[EventModel]:
    """The app returns newest fixes first. Preserve ordering on legacy feeds."""
    rows = [event for event in events if isinstance(event, dict)]
    if rows and all(
        "eventId" in row or "positionId" in row and "eventTime" not in row
        for row in rows
    ):
        rows.sort(key=_history_order)
    return rows


def _valid_fix(position: PositionModel) -> bool:
    """Reject malformed coordinates even if precision filtering is disabled."""
    lat, lon = position.get("latitude"), position.get("longitude")
    return (
        isinstance(lat, (float, int))
        and not isinstance(lat, bool)
        and -90 <= lat <= 90
        and isinstance(lon, (float, int))
        and not isinstance(lon, bool)
        and -180 <= lon <= 180
    )


class MooxServerCoordinator(DataUpdateCoordinator[MooxServerCoordinatorData]):
    """Coordinator to manage fetching MOOX Track data."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        client: MooxClient,
    ) -> None:
        """Initialize the coordinator."""
        update_interval_seconds = config_entry.options.get(CONF_UPDATE_INTERVAL, 30)
        if update_interval_seconds < 30:
            update_interval_seconds = 30
            LOGGER.warning("Update interval below minimum, using 30 seconds")
        update_interval = (
            timedelta(seconds=update_interval_seconds)
            if update_interval_seconds > 0
            else None
        )
        super().__init__(
            hass=hass,
            logger=LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=update_interval,
        )
        self.client = client
        self.custom_attributes = config_entry.options.get(CONF_CUSTOM_ATTRIBUTES, [])
        self.events = config_entry.options.get(CONF_EVENTS, [])
        self.max_accuracy = config_entry.options.get(CONF_MAX_ACCURACY, 0.0)
        self.skip_accuracy_filter_for = config_entry.options.get(
            CONF_SKIP_ACCURACY_FILTER_FOR, []
        )
        self.geofences_available = True
        self._geofences: list[GeofenceModel] = []
        self.last_contact: datetime | None = None
        self._event_lock = asyncio.Lock()
        self._last_event_import = dt_util.utcnow()
        self._event_floor = self._last_event_import
        self._last_checkpoint = self._last_event_import
        self._overlap_safe = True
        self._import_started = False
        self._event_store = Store[dict[str, Any]](
            hass, 1, f"{DOMAIN}.{config_entry.entry_id}.events"
        )
        self._seen: OrderedDict[tuple[int | str, str], None] = OrderedDict()
        self._closing = False

    async def _async_setup(self) -> None:
        """Restore bounded progress without replaying the full fleet history."""
        try:
            saved = await self._event_store.async_load()
            if not isinstance(saved, dict):
                return
            types = saved.get("types")
            if (
                not self.events
                or not isinstance(types, list)
                or not all(isinstance(item, str) for item in types)
                or set(types) != set(self.events)
            ):
                # A disabled subscription must not replay its gap when re-enabled.
                await self._event_store.async_remove()
                return
        except (HomeAssistantError, OSError):
            LOGGER.warning("Could not restore event history")
            return
        self._overlap_safe = saved.get("overlap_safe", True) is True
        if isinstance(saved.get("cursor"), str):
            cursor = dt_util.parse_datetime(saved["cursor"])
            if cursor is not None and cursor.tzinfo is not None:
                now = dt_util.utcnow()
                earliest = now - EVENT_RESUME_LIMIT
                self._last_event_import = min(now, max(earliest, cursor))
                self._event_floor = self._last_event_import
                # Never read before the first subscription or overlap ID-less data.
                if isinstance(saved.get("overlap_start"), str):
                    start = dt_util.parse_datetime(saved["overlap_start"])
                    if start is not None and start.tzinfo is not None:
                        self._event_floor = min(
                            self._last_event_import, max(earliest, start)
                        )
        if isinstance(saved.get("seen"), list):
            for item in saved["seen"][-EVENT_HISTORY_LIMIT:]:
                if (
                    isinstance(item, list)
                    and len(item) == 2
                    and _valid_id(item[0])
                    and isinstance(item[1], str)
                ):
                    self._seen[(item[0], item[1])] = None

    async def async_shutdown(self) -> None:
        """Prevent delivery by an old entry after reload."""
        self._closing = True
        await super().async_shutdown()
        async with self._event_lock:
            if self._import_started:
                await self._save_event_state()

    def _lookback(self) -> timedelta:
        """Bound overlap by the first subscribed instant and event ID availability."""
        if not self._overlap_safe:
            return timedelta()
        # Offline trackers may upload an old fix minutes after it occurred.
        limit = (
            EVENT_RESUME_LIMIT
            if self.client.uses_application_history
            else LEGACY_EVENT_LOOKBACK
        )
        return min(limit, self._last_event_import - self._event_floor)

    async def _save_event_state(self) -> None:
        """Checkpoint without saving names, coordinates or raw event data."""
        try:
            await self._event_store.async_save(
                {
                    "cursor": self._last_event_import.isoformat(),
                    "overlap_safe": self._overlap_safe,
                    "overlap_start": (
                        self._last_event_import - self._lookback()
                    ).isoformat(),
                    "types": list(self.events),
                    "seen": [list(key) for key in self._seen],
                }
            )
        except (HomeAssistantError, OSError):
            LOGGER.warning("Event history will only be available in memory")
        else:
            self._last_checkpoint = self._last_event_import

    async def _async_update_data(self) -> MooxServerCoordinatorData:
        """Report failed polls to HA. Keep the last snapshot for recovery only."""
        devices, positions, fences = await asyncio.gather(
            self.client.get_devices(),
            self.client.get_positions(),
            self.client.get_geofences(),
            return_exceptions=True,
        )
        for result in (devices, positions, fences):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, MooxAuthenticationException):
                raise ConfigEntryAuthFailed("MOOX credentials rejected") from result
        if isinstance(devices, BaseException):
            raise UpdateFailed("Cannot fetch MOOX devices") from devices
        if isinstance(positions, BaseException):
            raise UpdateFailed("Cannot fetch MOOX positions") from positions
        if not isinstance(devices, list) or not isinstance(positions, list):
            raise UpdateFailed("Invalid MOOX response")
        if not isinstance(fences, list):
            if self.geofences_available:
                LOGGER.warning("Geofences unavailable. GPS updates will continue")
            self.geofences_available = False
            fences = self._geofences
        else:
            self.geofences_available = True
            fences = [f for f in fences if isinstance(f, dict)]
            self._geofences = fences

        by_device: dict[int, PositionModel] = {}
        for point in positions:
            if not isinstance(point, dict) or not _valid_id(point.get("deviceId")):
                continue
            snapshot = point.copy()
            if not isinstance(snapshot.get("attributes", {}), dict):
                snapshot["attributes"] = {}
            by_device[point["deviceId"]] = snapshot
        data: MooxServerCoordinatorData = {}
        for device in devices:
            if (
                not isinstance(device, dict)
                or not _valid_id(device.get("id"))
                or not isinstance(device.get("name"), str)
                or not device["name"].strip()
            ):
                continue
            device_id = device["id"]
            if not isinstance(device.get("attributes", {}), dict):
                device = {**device, "attributes": {}}
            position: PositionModel = by_device.get(device_id, {})
            attr = self._custom_attributes(device, position)
            previous = (self.data or {}).get(device_id)
            geofence = None
            retained = False
            if self._accept_fix(position, attr):
                area_ids = get_geofence_ids(device, position)
                geofence = get_first_geofence(fences, area_ids)
            else:
                # Retain only a previously accepted fix, not stale alarms or speed.
                previous_position: PositionModel = (
                    previous["position"] if previous else {}
                )
                report: PositionModel = {"attributes": position.get("attributes") or {}}
                if "serverTime" in position:
                    report["serverTime"] = position["serverTime"]
                if "deviceTime" in position:
                    report["deviceTime"] = position["deviceTime"]
                if position and previous and _valid_fix(previous_position):
                    retained = True
                    geofence = previous["geofence"]
                    report["latitude"] = previous_position["latitude"]
                    report["longitude"] = previous_position["longitude"]
                    if "accuracy" in previous_position:
                        report["accuracy"] = previous_position["accuracy"]
                    if "fixTime" in previous_position:
                        report["fixTime"] = previous_position["fixTime"]
                position = report
            data[device_id] = {
                "device": device,
                "position": position,
                "geofence": geofence,
                "attributes": attr,
                "retained_fix": retained,
            }
        self.last_contact = dt_util.utcnow()
        return data

    def _custom_attributes(
        self, device: DeviceModel, position: PositionModel
    ) -> dict[str, Any]:
        """Retain the original device-first attribute precedence."""
        device_attrs = device.get("attributes") or {}
        position_attrs = position.get("attributes") or {}
        return {
            key: device_attrs[key]
            if device_attrs.get(key) not in (None, "")
            else position_attrs.get(key)
            for key in self.custom_attributes
        }

    def _accept_fix(self, position: PositionModel, attributes: dict[str, Any]) -> bool:
        if not _valid_fix(position):
            return False
        accuracy = position.get("accuracy")
        # Older trackers may never send an accuracy estimate.
        if accuracy is None and not self.config_entry.options.get(
            CONF_REQUIRE_ACCURACY, False
        ):
            return True
        if accuracy is not None and (
            isinstance(accuracy, bool)
            or not isinstance(accuracy, (int, float))
            or (isinstance(accuracy, float) and not isfinite(accuracy))
            or accuracy < 0
        ):
            # A disabled filter must not discard valid coordinates. The coordinator
            # owns this copy, so removing unusable accuracy leaves the input intact.
            position.pop("accuracy", None)
            return not self.max_accuracy
        if not self.max_accuracy or (
            accuracy is not None and accuracy <= self.max_accuracy
        ):
            return True
        # A configured exception must actually be present. Never treat a blank alarm as active.
        return any(
            key in attributes
            and attributes[key] not in (None, "")
            and (key != "alarm" or bool(attributes[key]))
            for key in self.skip_accuracy_filter_for
        )

    async def import_events(self, now: datetime) -> None:
        """Serialize imports and advance the window only on a completed response."""
        # A long startup can outlast the first timer. Wait for HA to arm its
        # automation triggers before marking recovered events as delivered.
        if (
            self.hass.state is not CoreState.running
            or not self.events
            or not self.data
            or self._closing
            or self._event_lock.locked()
        ):
            return
        async with self._event_lock:
            end_time = max(now, self._last_event_import)
            try:
                events = await self.client.get_reports_events(
                    devices=list(self.data),
                    start_time=self._last_event_import,
                    end_time=end_time,
                    event_types=self.events,
                    lookback=self._lookback(),
                )
            except MooxException:
                LOGGER.debug("Event import unavailable, will retry the same interval")
                return
            if (
                self.hass.state is not CoreState.running
                or self._closing
                or not isinstance(events, list)
            ):
                return

            changed = False
            safe = True
            batch: set[tuple[int | str, str]] = set()
            registry = dr.async_get(self.hass)
            # Some history responses encode a numeric tracker ID as text.
            # Keep the tracker ID and its original type in the HA event payload.
            tracker_ids = {str(key): key for key in self.data}
            for event in _chronological_events(events):
                event_type = event.get("type")
                reported_id = event.get("deviceId")
                if not _valid_id(reported_id):
                    continue
                device_id = tracker_ids.get(str(reported_id))
                if (
                    not isinstance(event_type, str)
                    or not event_type
                    or (
                        event_type not in self.events and "allEvents" not in self.events
                    )
                    or device_id is None
                ):
                    continue
                event_id = _event_identifier(event)
                # Identical type/time alone can describe different legitimate events.
                if (
                    isinstance(event_id, (int, str))
                    and not isinstance(event_id, bool)
                    and str(event_id).strip() not in ("", "0")
                ):
                    key = (device_id, str(event_id))
                    if key in batch:
                        continue
                    batch.add(key)
                    if key in self._seen:
                        self._seen.move_to_end(key)
                        continue
                    self._seen[key] = None
                    changed = True
                else:
                    safe = False
                payload: dict[str, Any] = {
                    "device_moox_id": device_id,
                    "device_name": self.data[device_id]["device"].get("name"),
                    "event": EVENTS.get(event_type, to_snake_case(event_type)),
                    "type": event_type,
                    "serverTime": event.get("eventTime")
                    or event.get("serverTime")
                    or event.get("fixTime"),
                    "attributes": event.get("attributes") or {},
                }
                identifier = (DOMAIN, str(device_id))
                if hasattr(registry, "async_get_device_by_identifier"):
                    device = registry.async_get_device_by_identifier(
                        identifier, self.config_entry.entry_id
                    )
                else:
                    # Older registries can return a device from another entry.
                    device = registry.async_get_device(identifiers={identifier})
                    if (
                        device is not None
                        and self.config_entry.entry_id not in device.config_entries
                    ):
                        device = None
                if device is not None:
                    payload["device_id"] = device.id
                self.hass.bus.async_fire(f"{DOMAIN}_event", payload)
            # Trim after processing the entire batch so eviction cannot cause a
            # duplicate within this response, even on a large fleet.
            while len(self._seen) > EVENT_HISTORY_LIMIT:
                self._seen.popitem(last=False)
            safe = safe and len(batch) <= EVENT_HISTORY_LIMIT
            if not safe or not self._overlap_safe:
                # Restart overlap after the next clean interval. Never re-read
                # an interval we cannot reliably deduplicate, even on reload.
                self._event_floor = end_time
                changed = True
            self._overlap_safe = safe
            self._last_event_import = end_time
            self._import_started = True
            if changed or end_time - self._last_checkpoint >= EVENT_RESUME_LIMIT:
                await self._save_event_state()
