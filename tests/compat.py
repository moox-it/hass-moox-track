"""Both generations of HA test fixtures used in the version matrix."""

from awesomeversion import AwesomeVersion
from homeassistant.const import __version__ as HA_VERSION

if AwesomeVersion(HA_VERSION) >= "2026.11.0":
    from pytest_homeassistant.common import MockConfigEntry as MockConfigEntry
else:
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry as MockConfigEntry,
    )
