# Changelog

## [2.0.3] - 2026-12-24

### Before updating

Back up Home Assistant, update in place and restart. Keep your existing MOOX Track entry. If you previously used only a webhook, sign in with the vehicle account and check the entity IDs in your automations.

- **Existing automations.** Upgrades retain the 2.0.2 alarm texts, the zero fallback for missing OBD trouble code counts and support for trackers that omit GPS accuracy. New entries use corrected labels, report missing counts as `unknown` and require accuracy when a GPS limit is set. You can change these settings independently.
- **Connection failures.** A failed position or vehicle request sets entities to `unavailable`. On recovery, destination-only, numeric and attribute triggers can repeat. A direct `home` to `not_home` trigger can miss a departure during the outage. See the [recovery examples](README.md#what-happens-during-an-outage) or the [Italian guide](README_it.md#cosa-succede-se-cade-la-connessione).
- **GPS exceptions.** To bypass the GPS limit, include the same key in both custom attributes and GPS filter exceptions. It needs a value in the report. With the filter off, a malformed accuracy estimate no longer hides valid coordinates.

### Changes

- Read numeric event codes, satellite counts and sleep flags consistently when trackers send them as text. For example, `"239"` now gives `Ignition Event` and `"0"` clears the event. If your automation checks for the old `Unknown Event (239)` text, update that condition. Blank alarms clear the alarm attributes. Ignore invalid geofence IDs instead of matching the wrong area.

- Share a single login between concurrent requests. Allow one retry for a temporary gateway failure and one renewal for an expired session, even when they happen together. Reauthentication keeps the original account, including entries that still store `username`.
- Retain saved options when editing a single setting. Older polling intervals below 30 seconds now show the effective minimum in the form.
- Preserve the last accepted coordinates and fix time when a report fails the GPS filter. The tracker shows `moox_fix_retained`. Alarms, ignition and report timestamps still update. A failed geofence request leaves position updates running.
- Ignore malformed rows in mixed reports. Invalid numeric readings such as a boolean battery level become `unknown`. Active alarms expose `alarm_code` and `alarm_label` in both compatibility modes.
- Use the event history endpoint on `app.moox.it` and keep the existing endpoint on custom servers. Deliver selected events in chronological order on the MOOX cloud, including distinct events at the same GPS position. Keep the existing `moox_track_event` fields and include Home Assistant’s `device_id` when available.
- Retry failed intervals and advance after a successful empty response. Check up to five minutes of recent cloud data for late arrivals, or 30 seconds on older custom servers. Remember up to 1,024 vehicle and event ID pairs. Avoid rereading intervals with missing IDs or more events than the history can hold.
- Wait until Home Assistant has enabled automation triggers before importing events. Resume up to five minutes of events after a reload without losing the overlap when the selection is reordered. Re-enabling events after a pause starts a new window.
- Limit device diagnostics to operational flags for that vehicle. Declare the existing one-account limit so Home Assistant can stop a duplicate setup before login. Bundle the MOOX icons and both translations. Add [automated compatibility tests](https://github.com/moox-it/hass-moox-track/tree/main/tests#readme).

## [2.0.2] - 2025-11-28

### Improved
- **Automatic reconnection**: When the server is unavailable or there are connection issues, the integration continuously retries in the background for up to 12 hours. No action is needed—it will reconnect automatically when connectivity is restored.
- **Session management**: Automatic session recovery when the session expires, with smart retry logic.
- **Connection resilience**: Exponential backoff for retries to avoid overloading the server during connectivity issues.
- **Cached data usage**: The integration continues to display the last known device positions while reconnecting.

### Fixed
- Improved handling of concurrent API requests during session expiration.
- Grace period state now persists across Home Assistant restarts.

## [2.0.1] - 2025-11-26

### Fixed
- Minor bug fixes and stability improvements.

## [2.0] - 2025-11-13

### Added
- Initial release with full GPS tracking support.
- Real-time device tracking with 40+ sensors.
- Dual geofencing (MOOX app + Home Assistant zones).
- Event and alarm detection.
- OBD-II data support for compatible devices.

---

For more information, visit [moox.it](https://moox.it) or open an issue on [GitHub](https://github.com/moox-it/hass-moox-track/issues).
