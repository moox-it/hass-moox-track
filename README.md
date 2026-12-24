# MOOX Track for Home Assistant

[Italiano](README_it.md) · [Setup](#connect-your-first-vehicle) · [Upgrade](#upgrade-from-202) · [Sensors](#understand-the-sensors) · [Automations](#automation-examples) · [Support](#troubleshooting)

See your vehicles on the Home Assistant map, check whether the ignition is on and get a notification when a vehicle enters a MOOX geofence.

> **[Version 2.0.3](CHANGELOG.md)** · If you already use 2.0.2, [keep your existing setup when you upgrade](#upgrade-from-202) to preserve links to your automations.

## Connect your first vehicle

Sign in to [MOOX Track](https://app.moox.it) and check that you can see your vehicle. You need Home Assistant 2025.11 or later and an internet connection. You can connect one MOOX Track account per Home Assistant instance.

1. On Home Assistant 2026.11 or later, sign in as an administrator and open [MOOX Track in Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=moox-it&repository=hass-moox-track&category=integration). You can also search for `moox` in **Settings → Marketplace**. Select **Install**.
2. When the setup dialog opens, enter your MOOX Track email address and password. If the dialog does not open, [add the integration](https://my.home-assistant.io/redirect/config_flow_start/?domain=moox_track) under **Settings → Devices & services**.
3. Open **MOOX Track** and select your vehicle. Find the **[01·TRK]** device tracker and compare its location on the map with the one in the app.

**Home Assistant 2025.11 through 2026.10** · Install the integration through [HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=moox-it&repository=hass-moox-track&category=integration). Restart Home Assistant and continue at step 2. Use a single installation method to manage updates.

**Manual installation** · Download **Source code (zip)** from the [release page](https://github.com/moox-it/hass-moox-track/releases/latest) and extract it. Copy `custom_components/moox_track` into your Home Assistant configuration directory, keeping the same path. Check that `custom_components/moox_track/manifest.json` exists, restart Home Assistant and continue at step 2.

## Understand the sensors

Home Assistant creates 41 entities per vehicle and enables 19 by default. You can enable the others on the device page. Available readings depend on the tracker and its connections to the vehicle. For example, a tracker without an OBD connection can still report speed and location.

If a sensor shows **Unknown** (`unknown`), check the time of the last position in the MOOX Track app. Some sensors can have no value even when the map is up to date.

| Sensor | When to expect `unknown` |
|---|---|
| **[02·LOC] Geofence** | MOOX reports no geofence for the accepted position, or the area name is missing. The point on the map alone cannot establish membership. |
| **[08·LOG] Event** | The latest position has no event code or the code is `0`. To receive events recorded by the service, see the [geofence automation](#entering-a-moox-track-geofence). |
| **[09·ALM] Alarms** | The latest position contains no alarm. A report without an alarm also clears `alarm_code` and `alarm_label`. |
| **[10·WRN] Warnings** | There is no warning to show. The sensor reports sleep mode, a configuration response or an approximate position. |

The Home Assistant **Home** zone and MOOX geofences are independent. Your tracker can show `home` while **Geofence** shows `unknown`.

If the vehicle or position request fails, entities become **Unavailable** (`unavailable`). If only the geofence request fails, position updates continue with the last available list of areas.

## Upgrade from 2.0.2

Make a backup, update the files using your original installation method and restart Home Assistant. **Keep the existing integration entry** to preserve links to your entities. If prompted to sign in again, use the same email address. If you previously used only a webhook, sign in with the account that owns the vehicles and verify the entity IDs in your automations.

| Reading | After an upgrade | New installation |
|---|---|---|
| Alarm state on entering a geofence | `Geofenceenter` | `Enter Area` |
| OBD trouble code count when the tracker omits it | `0` | `unknown` |
| Position without an accuracy estimate when filtering is on | Accepted | Rejected unless an exception applies |

You can change each setting under **Settings → Devices & services → MOOX Track → Configure**. Before turning off the 2.0.2 alarm states, check any rules that match the alarm text. While a geofence entry alarm is active, both settings expose `alarm_code` (`geofenceEnter`) and `alarm_label` (`Enter Area`).

On upgraded installations, `0` can also mean the OBD reading is missing. Check this setting before relying on a zero count to rule out faults.

If your tracker sends codes as text, 2.0.3 interprets `"239"` as `Ignition Event` and `"0"` as no event. Check any rules that match `Unknown Event (239)` or `Unknown Event (0)`.

## What happens during an outage

A trigger with only `to: "home"` can fire when the connection recovers even if the car never left home. Include a starting state when you need to detect a specific transition.

If the car **leaves during the outage**, the sequence is `home → unavailable → not_home`. The first example below misses that departure. If the vehicle has a MOOX geofence that matches your Home zone, you can adapt the second example. Select `geofenceExit` in the options and use `geofence_exit` in the `event` field. Change the alias, title and message too.

**The rule matches every geofence linked to the vehicle.** If there are several, use a general message such as “The vehicle left a MOOX geofence.” Only name Home if it is the sole linked geofence or you have verified a filter specific to that area.

The notification may arrive late. You can miss it if the outage exceeds the MOOX cloud’s [five-minute recovery window](#late-events). The `serverTime` field usually records when MOOX received the data. The vehicle may have crossed the boundary earlier.

A speed threshold or a trigger on the `alarm_code` attribute can also fire again on recovery. To skip that first update, add a **Template** condition with this expression.

```jinja
{{ trigger.from_state is not none and trigger.from_state.state != 'unavailable' }}
```

This condition also skips changes that occurred during the outage. It allows transitions from `unknown`, the alarm sensor’s normal state when no alarm is active.

## Automation examples

Find your vehicle under **Developer tools → States**. Copy your entity IDs and the value of the tracker’s `moox_id` attribute. The examples use a vehicle called ProvaUno with ID `101`.

Create an empty automation, choose **Edit in YAML** and paste one block. Replace the sample ID and save. Messages appear in the Home Assistant **Notifications** panel. When the rule fires, check the automation trace to see which actions ran.

### Leaving the Home zone

This rule fires when the vehicle moves from Home to a location outside all active Home Assistant zones. A transition directly from Home to another zone, such as Work, will skip the notification.

```yaml
alias: "Car left home"
triggers:
  - trigger: state
    entity_id: device_tracker.provauno_01_trk
    from: "home"
    to: "not_home"
actions:
  - action: persistent_notification.create
    data:
      title: "Departure from home"
      message: "The car has left the Home zone."
```

### Entering a MOOX Track geofence

In the [MOOX Track app](https://app.moox.it), check that the geofence is linked to your vehicle and enable the alert under **Alarms and warnings**. In Home Assistant, open **MOOX Track → Configure → Events** and select `geofenceEnter`. The `moox_track_event` payload includes `type: geofenceEnter` and `event: geofence_enter`. The rule uses the vehicle ID and keeps working if you rename the vehicle.

The automation covers all geofences linked to this vehicle. Replace `101` with your ID. In **Developer tools → Events**, check the type of `device_moox_id`. Leave a numeric ID unquoted and keep the quotes around a string ID. For registered vehicles, the event also includes `device_id`, the identifier Home Assistant assigned to the device. Existing filters on `device_moox_id` still work.

```yaml
alias: "Vehicle entered a MOOX geofence"
triggers:
  - trigger: event
    event_type: moox_track_event
    event_data:
      event: geofence_enter
      device_moox_id: 101
actions:
  - action: persistent_notification.create
    data:
      title: "Geofence entry"
      message: "{{ trigger.event.data.device_name }} entered a MOOX geofence."
```

### Movement alarm

This rule fires when **[09·ALM] Alarms** changes to `Movement`. Two consecutive alarms with the same state produce one notification. The `not_from: "unavailable"` line avoids repeat notifications on recovery. It also skips an alarm that started during the outage and is still active when the connection returns.

To check whether a vehicle is moving, use the **[05·MOV] Motion** binary sensor.

```yaml
alias: "Vehicle movement alarm"
triggers:
  - trigger: state
    entity_id: sensor.provauno_09_alm_alarms
    to: "Movement"
    not_from: "unavailable"
actions:
  - action: persistent_notification.create
    data:
      title: "Movement alarm"
      message: "The tracker reported a movement alarm."
```

## Positions and events

### Update frequency

Home Assistant checks positions every 30 seconds by default. You can increase the interval under **Configure**. How often a tracker sends a new position depends on the model and its settings. If you select events, Home Assistant checks for them every 30 seconds even if you choose a longer position interval. To change tracker alerts, open MOOX Track on the [web](https://app.moox.it), [Android](https://play.google.com/store/apps/details?id=moox.mooxtrack) or [iOS](https://apps.apple.com/it/app/moox-track/id1505287138).

### GPS filter

If you set **GPS error limit** to 25 metres, the filter rejects a position with an estimated error of 150 metres. The map keeps the last accepted position if one exists. In that case the tracker shows `moox_fix_retained: true`. Enable **[91·DIA] Fix time** to check when the tracker recorded that position. Ignition, motion and alarms may already reflect a newer report. Set the limit to `0` to disable filtering.

To accept a less accurate position during an alarm, add `alarm` to both **Custom attributes** and **GPS filter exceptions**. The exception applies only when the tracker supplies a value for that attribute.

### Late events

A tracker that loses reception may upload several alerts together. Home Assistant checks up to five minutes of recent history on `app.moox.it` and 30 seconds on older custom servers. Two distinct events at the same GPS position can trigger two notifications.

At startup the integration waits until Home Assistant has enabled automations. If you have kept the same event selection, it resumes from the saved checkpoint and recovers up to five minutes of history. If you turn events off and back on, collection starts again from that moment.

To avoid duplicates the integration remembers up to 1,024 vehicle and event ID pairs. If a response exceeds this limit or contains an event without a usable ID, the integration delivers the events and skips that interval in subsequent polls. In these cases an alert may repeat or arrive too late to recover.

## Troubleshooting

| Symptom | What to check |
|---|---|
| A vehicle is missing | Check that the same account can see the vehicle in the app. New vehicles appear automatically on the next poll. |
| The map shows an old location | Compare the fix time with the app. Check `moox_fix_retained` and your GPS limit. If the tracker omits accuracy, consider turning off **Require accuracy when the filter is active**. |
| The geofence sensor shows Unknown | Open the vehicle’s geofence list in MOOX Track. Check for **Assigned** next to the area name. The map can also show areas available only at account level. |
| No geofence notification | Check that the event appears in MOOX Track. Listen for `moox_track_event` under **Developer tools → Events** and compare `device_moox_id` with the number in your automation. |

### Support and privacy

For sign-in issues or questions about a specific vehicle, contact [MOOX support](https://moox.it/domande-frequenti-faq/). Keep passwords and tokens private.

[GitHub issues](https://github.com/moox-it/hass-moox-track/issues) are **public**. When reporting an integration issue, include your Home Assistant and MOOX Track versions, the steps to reproduce it, what you expected and what happened.

For a single vehicle, download diagnostics from the **device** menu. The MOOX section contains technical indicators for that vehicle. **Integration** diagnostics summarize all vehicles. Before posting files, logs or screenshots, remove credentials, email addresses, names, registration numbers, identifiers and coordinates.

Home Assistant signs in to the MOOX cloud and reads vehicle data. The integration sends no commands to vehicles. Home Assistant stores credentials in its configuration and may record positions in history. Restrict access to your instance and its backups.

## Remove MOOX Track

If you are updating, [keep your existing setup](#upgrade-from-202). Before removing the integration, make a backup and check which automations use its entities.

1. Go to **Settings → Devices & services → MOOX Track**, open the menu for the configuration entry and select **Delete**.
2. If you installed from Marketplace, confirm the uninstall when prompted. For HACS installations, remove the integration through HACS. For a manual installation, delete only the `custom_components/moox_track` folder.
3. Restart Home Assistant after a manual removal or when prompted.

[Changelog](CHANGELOG.md) · [Compatibility tests](https://github.com/moox-it/hass-moox-track/tree/main/tests#readme) · [MOOX SRLS](https://moox.it) · [Apache 2.0 license](LICENSE) · [Attribution](NOTICE)
