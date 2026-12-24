"""Enable the local component in the older pytest fixture set."""

import pytest

from .compat import HA_VERSION, AwesomeVersion

if AwesomeVersion(HA_VERSION) < "2026.11.0":

    @pytest.fixture(autouse=True)
    def enable_local_integration(enable_custom_integrations):
        """Use the package from the checkout."""
