"""Config flow for MOOX Track integration.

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

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from aiohttp import CookieJar
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SSL,
    CONF_VERIFY_SSL,
    CONF_WEBHOOK_ID,
)
from homeassistant.core import callback
from homeassistant.helpers import selector as selectors
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .const import (
    CONF_CUSTOM_ATTRIBUTES,
    CONF_EMAIL,
    CONF_EVENTS,
    CONF_LEGACY_ALARM_STATES,
    CONF_LEGACY_DTC_ZERO,
    CONF_MAX_ACCURACY,
    CONF_REQUIRE_ACCURACY,
    CONF_SKIP_ACCURACY_FILTER_FOR,
    CONF_UPDATE_INTERVAL,
    CONF_USERNAME_DEPRECATED,
    DOMAIN,
    EVENTS,
    LOGGER,
)
from .moox_client import (
    MooxAuthenticationException,
    MooxClient,
    MooxException,
    ServerModel,
)

if TYPE_CHECKING:
    import probatio as vol
else:
    try:
        import probatio as vol
    except ImportError:  # HA 2025.11 predates Probatio
        import voluptuous as vol

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): selectors.TextSelector(
            selectors.TextSelectorConfig(type=selectors.TextSelectorType.EMAIL)
        ),
        vol.Required(
            vol.Secret(CONF_PASSWORD) if hasattr(vol, "Secret") else CONF_PASSWORD
        ): selectors.TextSelector(
            selectors.TextSelectorConfig(type=selectors.TextSelectorType.PASSWORD)
        ),
    }
)


def _get_options_schema(options: Mapping[str, Any]) -> vol.Schema:
    """Use stored defaults even for clients that submit only changed fields."""

    def multiselect(values: list[str]) -> selectors.Selector:
        return selectors.SelectSelector(
            selectors.SelectSelectorConfig(
                mode=selectors.SelectSelectorMode.DROPDOWN,
                multiple=True,
                sort=True,
                custom_value=True,
                options=values,
            )
        )

    return vol.Schema(
        {
            vol.Optional(
                CONF_UPDATE_INTERVAL, default=options.get(CONF_UPDATE_INTERVAL, 30)
            ): selectors.NumberSelector(
                selectors.NumberSelectorConfig(
                    mode=selectors.NumberSelectorMode.BOX,
                    min=30,
                    step=1,
                    unit_of_measurement="s",
                )
            ),
            vol.Optional(
                CONF_MAX_ACCURACY, default=options.get(CONF_MAX_ACCURACY, 0.0)
            ): selectors.NumberSelector(
                selectors.NumberSelectorConfig(
                    mode=selectors.NumberSelectorMode.BOX,
                    min=0.0,
                    unit_of_measurement="m",
                )
            ),
            vol.Optional(
                CONF_REQUIRE_ACCURACY,
                default=options.get(CONF_REQUIRE_ACCURACY, False),
            ): selectors.BooleanSelector(),
            vol.Optional(
                CONF_CUSTOM_ATTRIBUTES, default=options.get(CONF_CUSTOM_ATTRIBUTES, [])
            ): multiselect([]),
            vol.Optional(
                CONF_SKIP_ACCURACY_FILTER_FOR,
                default=options.get(CONF_SKIP_ACCURACY_FILTER_FOR, []),
            ): multiselect([]),
            vol.Optional(
                CONF_EVENTS, default=options.get(CONF_EVENTS, [])
            ): multiselect(list(EVENTS)),
            vol.Optional(
                CONF_LEGACY_ALARM_STATES,
                default=options.get(CONF_LEGACY_ALARM_STATES, True),
            ): selectors.BooleanSelector(),
            vol.Optional(
                CONF_LEGACY_DTC_ZERO,
                default=options.get(CONF_LEGACY_DTC_ZERO, True),
            ): selectors.BooleanSelector(),
        }
    )


class MooxOptionsFlowHandler(config_entries.OptionsFlowWithReload):
    """Update settings and reload once when they change."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the options flow."""
        if user_input is not None:
            return self.async_create_entry(
                title="", data={**self.config_entry.options, **user_input}
            )

        options = dict(self.config_entry.options)
        # Match the effective polling interval for older entries below the minimum.
        if options.get(CONF_UPDATE_INTERVAL, 30) < 30:
            options[CONF_UPDATE_INTERVAL] = 30
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                _get_options_schema(options), options
            ),
        )


class MooxServerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for MOOX Track."""

    VERSION = 2

    async def _get_server_info(self, user_input: dict[str, Any]) -> ServerModel:
        """Validate credentials by fetching server info."""
        ssl = user_input.get(CONF_SSL, True)
        verify_ssl = user_input.get(CONF_VERIFY_SSL, True)
        client_session = async_create_clientsession(
            self.hass,
            auto_cleanup=False,
            cookie_jar=CookieJar(unsafe=not ssl or not verify_ssl),
        )
        client = MooxClient(
            client_session=client_session,
            host=user_input[CONF_HOST],
            port=user_input[CONF_PORT],
            ssl=ssl,
            verify_ssl=verify_ssl,
            username=user_input[CONF_EMAIL],
            password=user_input[CONF_PASSWORD],
        )
        try:
            return await client.get_server()
        finally:
            client_session.detach()

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                **user_input,
                CONF_EMAIL: user_input[CONF_EMAIL].strip(),
                CONF_HOST: "app.moox.it",
                CONF_PORT: 443,
                CONF_SSL: True,
                CONF_VERIFY_SSL: True,
            }

            try:
                await self._get_server_info(data)
            except MooxAuthenticationException:
                LOGGER.error("Invalid credentials for MOOX Track")
                errors["base"] = "invalid_auth"
            except MooxException as exception:
                LOGGER.error("Unable to connect to MOOX Track: %s", exception)
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(DOMAIN)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"{data[CONF_HOST]}:{data[CONF_PORT]}",
                    data=data,
                    options={
                        CONF_LEGACY_ALARM_STATES: False,
                        CONF_LEGACY_DTC_ZERO: False,
                        CONF_REQUIRE_ACCURACY: True,
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle re-authentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Handle re-authentication confirmation."""
        reauth_entry = self._get_reauth_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            existing_email = reauth_entry.data.get(CONF_EMAIL) or reauth_entry.data.get(
                CONF_USERNAME_DEPRECATED
            )
            if (
                existing_email
                and existing_email.strip().casefold()
                != user_input[CONF_EMAIL].strip().casefold()
            ):
                return self.async_show_form(
                    step_id="reauth_confirm",
                    data_schema=STEP_USER_DATA_SCHEMA,
                    errors={"base": "wrong_account"},
                    description_placeholders={
                        CONF_HOST: reauth_entry.data.get(CONF_HOST, "app.moox.it"),
                        CONF_PORT: str(reauth_entry.data.get(CONF_PORT, 443)),
                    },
                )
            test_data = {
                **reauth_entry.data,
                **user_input,
                CONF_EMAIL: user_input[CONF_EMAIL].strip(),
            }
            test_data.setdefault(CONF_HOST, "app.moox.it")
            test_data.setdefault(CONF_PORT, 443)
            test_data.pop(CONF_WEBHOOK_ID, None)
            test_data.pop(CONF_USERNAME_DEPRECATED, None)
            try:
                await self._get_server_info(test_data)
            except MooxAuthenticationException:
                LOGGER.error("Invalid credentials for MOOX Track")
                errors["base"] = "invalid_auth"
            except MooxException as exception:
                LOGGER.error("Unable to connect to MOOX Track: %s", exception)
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data=test_data,
                    unique_id=reauth_entry.unique_id or DOMAIN,
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
            description_placeholders={
                CONF_HOST: reauth_entry.data.get(CONF_HOST, "app.moox.it"),
                CONF_PORT: str(reauth_entry.data.get(CONF_PORT, 443)),
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Get the options flow for this handler."""
        return MooxOptionsFlowHandler()
