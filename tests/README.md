# Testing MOOX Track

Use a fresh virtual environment for each row. Tests run without a MOOX account or a running Home Assistant installation. Fixtures start Home Assistant in memory, simulate the cloud and create notifications inside the test instance.

| Home Assistant | Python | Test dependencies | Test command |
|---|---|---|---|
| 2026.12.3 | 3.14 | `tests/requirements-2026.12.3.txt` | `python -m pytest -q` |
| 2026.11.3 | 3.14 | `tests/requirements-2026.11.3.txt` | `python -m pytest -q` |
| 2025.11.3 | 3.13 | `tests/requirements-2025.11.3.txt` | `python -m pytest -q --ignore=tests/test_marketplace.py` |

The oldest release predates Marketplace and uses the legacy fixture package. On Linux its dependencies may require a C compiler. Run these commands from the repository root for the newest release.

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install uv==0.13.8
.venv/bin/uv pip install --python .venv/bin/python -r tests/requirements-2026.12.3.txt
.venv/bin/python -m pytest -q
.venv/bin/ruff check custom_components tests
.venv/bin/ruff format --check custom_components tests
.venv/bin/ty check --python .venv custom_components/moox_track
```

## Testing the guides

From the repository root, run `.venv/bin/python -m pytest -q tests/test_automations.py`. Each README contains three standalone automation blocks and one recovery condition. Keep each block ready to paste into the automation editor. The tests read the files directly and check the resulting persistent notifications in Home Assistant.

The fixtures include two vehicles that can share a name. The geofence rule must ignore the second one and follow the first after a rename. During a simulated outage, a direct zone transition is interrupted. The cloud exit event should still reach the automation once when the report becomes available.

## Compatibility checks

- `fixtures/2.0.2.json` captures the English and Italian entity registry, default enablement, alarm text and event mappings from tag `2.0.2`, commit `1e206f9`. The two devices are synthetic. Treat any changed reference as a migration decision.
- `test_automations.py` checks both the original MOOX event fields and Home Assistant’s registry ID. It runs automations with each filter and checks manual entity renaming, legacy states and new entry defaults. A slow startup test verifies that the first event reaches the previous automation exactly once, even if a poll was due before Home Assistant was ready.
- The optional sensor tests follow two vehicles through missing, active and cleared readings, a failed poll and recovery. They check that an empty geofence list clears prior membership, text and numeric telemetry agree, and malformed IDs or flags cannot produce a false match.
- `test_reliability.py` downloads diagnostic JSON through Home Assistant and checks recovery, options, older accounts and malformed readings. The event tests cover two IDs at one position, reversed rows, delayed reports, reloads, missing IDs, batches above 1,024 and a failed checkpoint write. `test_client.py` verifies requests to both the cloud and older custom servers with synthetic responses.
- `test_moox.py` preserves the original integration acceptance cases. `test_marketplace.py` uses the real installation manager with a local ZIP and a catalog sample adapted to the local version. Publishing and the production feed are separate.
- A live cloud installation can have different event timing, account permissions and custom automations. Before a production rollout, check triggers on recovery, templates that parse numbers and tracker IDs from webhook installations.

See [Home Assistant integration tests](https://contributors.home-assistant.io/marketplace/guides/testing/), [data updates](https://contributors.home-assistant.io/core/integrations/fetching-data/) and [options](https://contributors.home-assistant.io/core/integrations/options-flow/).
