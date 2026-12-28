"""Set up the unofficial Things integration."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .api import ThingsAuthError, ThingsClient, ThingsError
from .const import CONF_ALLOW_WRITES, CONF_LIST_ALL, CONF_TAG, DEFAULT_TAG, DOMAIN
from .coordinator import ThingsConfigEntry

_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password"))


class ThingsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for the Things Cloud login and the tag."""

    async def _check(self, email: str, password: str) -> dict[str, str]:
        try:
            await ThingsClient(async_create_clientsession(self.hass), email, password).async_history_key()
        except ThingsAuthError:
            return {"base": "invalid_auth"}
        except ThingsError:
            return {"base": "cannot_connect"}
        return {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """First step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = {**user_input, CONF_EMAIL: user_input[CONF_EMAIL].strip(), CONF_TAG: user_input[CONF_TAG].strip()}
            await self.async_set_unique_id(f"{user_input[CONF_EMAIL].casefold()}|{user_input[CONF_TAG].casefold()}")
            self._abort_if_unique_id_configured()
            errors = await self._check(user_input[CONF_EMAIL], user_input[CONF_PASSWORD])
            if not errors:
                return self.async_create_entry(title=f"Things {user_input[CONF_TAG]}", data=user_input,
                                               options={CONF_ALLOW_WRITES: False})
        schema = vol.Schema({
            vol.Required(CONF_EMAIL): TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")),
            vol.Required(CONF_PASSWORD): _PASSWORD,
            vol.Required(CONF_TAG, default=DEFAULT_TAG): str,
        })
        shown = {k: v for k, v in (user_input or {}).items() if k != CONF_PASSWORD}
        return self.async_show_form(step_id="user", data_schema=self.add_suggested_values_to_schema(schema, shown), errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The login stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the password again."""
        entry, errors = self._get_reauth_entry(), {}
        if user_input is not None:
            errors = await self._check(entry.data[CONF_EMAIL], user_input[CONF_PASSWORD])
            if not errors:
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self.async_show_form(step_id="reauth_confirm", data_schema=vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD}), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ThingsConfigEntry) -> ThingsOptionsFlow:
        """Return the options flow."""
        return ThingsOptionsFlow()


class ThingsOptionsFlow(OptionsFlow):
    """Turn writing and the second list on or off."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Only step."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(step_id="init", data_schema=vol.Schema({
            vol.Required(key, default=self.config_entry.options.get(key, False)): bool
            for key in (CONF_ALLOW_WRITES, CONF_LIST_ALL)}))
