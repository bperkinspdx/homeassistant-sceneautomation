"""Set the integration up by naming the room definitions and the policy it follows."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import CONF_POLICY_FILE, CONF_ROOMS_FILE, DEFAULT_POLICY_FILE, DEFAULT_ROOMS_FILE, DOMAIN
from .policy import load as load_policy
from .rooms import load as load_rooms


def _read(rooms: Path, policy: Path) -> None:
    load_rooms(rooms)
    load_policy(policy)


class SceneAutomationConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask where the room definitions and the policy are, relative to the configuration directory."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            rooms = Path(self.hass.config.path(user_input[CONF_ROOMS_FILE]))
            policy = Path(self.hass.config.path(user_input[CONF_POLICY_FILE]))
            try:
                await self.hass.async_add_executor_job(_read, rooms, policy)
            except (OSError, ValueError, KeyError):
                errors["base"] = "cannot_read"
            else:
                return self.async_create_entry(title="Scene Automation", data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ROOMS_FILE, default=DEFAULT_ROOMS_FILE): str,
                    vol.Required(CONF_POLICY_FILE, default=DEFAULT_POLICY_FILE): str,
                }
            ),
            errors=errors,
        )
