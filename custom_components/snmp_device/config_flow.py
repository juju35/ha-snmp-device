"""Setup from the UI: address, credentials, then the interfaces found."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .client import SnmpAuthError, SnmpClient, SnmpError
from .const import (
    AUTH_PROTOCOLS,
    CONF_AUTH_KEY,
    CONF_AUTH_PROTOCOL,
    CONF_COMMUNITY,
    CONF_INTERFACES,
    CONF_PERIODS,
    CONF_PRIV_KEY,
    CONF_PRIV_PROTOCOL,
    CONF_SCAN_INTERVAL,
    CONF_TAKEOVER,
    CONF_VERSION,
    DEFAULT_COMMUNITY,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    PRIV_PROTOCOLS,
    PROTOCOL_NONE,
    VERSION_2C,
    VERSION_3,
    VERSIONS,
)
from .coordinator import SnmpConfigEntry
from .device import DeviceReader, Identity, Interface, async_read_identity
from .yaml_sensors import async_yaml_sensors, match_interfaces

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
# The shortest key SNMPv3 accepts.
MIN_KEY = 8


def _choice(options: list[str], key: str) -> SelectSelector:
    return SelectSelector(SelectSelectorConfig(options=options, translation_key=key, mode=SelectSelectorMode.DROPDOWN))


ADDRESS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): TextSelector(),
        vol.Required(CONF_PORT, default=DEFAULT_PORT): NumberSelector(
            NumberSelectorConfig(min=1, max=65535, mode=NumberSelectorMode.BOX)
        ),
        vol.Required(CONF_VERSION, default=VERSION_2C): _choice(VERSIONS, CONF_VERSION),
    }
)
COMMUNITY_SCHEMA = vol.Schema({vol.Required(CONF_COMMUNITY, default=DEFAULT_COMMUNITY): PASSWORD})
V3_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(),
        vol.Required(CONF_AUTH_PROTOCOL, default=PROTOCOL_NONE): _choice(AUTH_PROTOCOLS, CONF_AUTH_PROTOCOL),
        vol.Optional(CONF_AUTH_KEY): PASSWORD,
        vol.Required(CONF_PRIV_PROTOCOL, default=PROTOCOL_NONE): _choice(PRIV_PROTOCOLS, CONF_PRIV_PROTOCOL),
        vol.Optional(CONF_PRIV_KEY): PASSWORD,
    }
)
INTERVAL = NumberSelector(
    NumberSelectorConfig(
        min=MIN_SCAN_INTERVAL,
        max=MAX_SCAN_INTERVAL,
        step=1,
        unit_of_measurement="s",
        mode=NumberSelectorMode.BOX,
    )
)


def _describe(interface: Interface) -> str:
    """Port 3 (g3) · office · 1000 Mbit/s."""
    name = interface.label if interface.label == interface.key else f"{interface.label} ({interface.key})"
    parts = [name, interface.alias if interface.alias != interface.key else ""]
    if interface.up:
        parts.append(f"{interface.speed} Mbit/s" if interface.speed else "●")
    return " · ".join(part for part in parts if part)


def _interface_selector(interfaces: dict[str, Interface], chosen: list[str] | None = None) -> SelectSelector:
    """The interfaces found, ports first, and those chosen before that the device no longer lists."""
    found = sorted(interfaces.values(), key=lambda interface: not interface.ethernet)
    options = [SelectOptionDict(value=interface.key, label=_describe(interface)) for interface in found]
    options += [SelectOptionDict(value=key, label=key) for key in chosen or [] if key not in interfaces]
    return SelectSelector(SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST))


def _check_v3(data: dict[str, Any]) -> dict[str, str]:
    """Errors of a protocol without its key, or the other way round."""
    errors = {}
    for protocol, key in ((CONF_AUTH_PROTOCOL, CONF_AUTH_KEY), (CONF_PRIV_PROTOCOL, CONF_PRIV_KEY)):
        if data[protocol] == PROTOCOL_NONE:
            data.pop(key, None)
        elif len(data.get(key) or "") < MIN_KEY:
            errors[key] = "key_too_short"
    if data[CONF_PRIV_PROTOCOL] != PROTOCOL_NONE and data[CONF_AUTH_PROTOCOL] == PROTOCOL_NONE:
        errors[CONF_AUTH_PROTOCOL] = "privacy_needs_authentication"
    return errors


class SnmpConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add an SNMP device."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._data: dict[str, Any] = {}
        self._identity = Identity()
        self._interfaces: dict[str, Interface] = {}
        self._takeover: dict[str, dict[str, str]] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the address."""
        return await self._async_step_address("user", user_input, {})

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change the address or the credentials."""
        return await self._async_step_address("reconfigure", user_input, self._get_reconfigure_entry().data)

    async def _async_step_address(
        self, step_id: str, user_input: dict[str, Any] | None, known: Mapping[str, Any]
    ) -> ConfigFlowResult:
        if user_input is None:
            schema = self.add_suggested_values_to_schema(ADDRESS_SCHEMA, known)
            return self.async_show_form(step_id=step_id, data_schema=schema, last_step=False)
        self._data = {
            CONF_HOST: user_input[CONF_HOST].strip(),
            CONF_PORT: int(user_input[CONF_PORT]),
            CONF_VERSION: user_input[CONF_VERSION],
        }
        if self.source != SOURCE_RECONFIGURE:
            self._async_abort_entries_match({CONF_HOST: self._data[CONF_HOST], CONF_PORT: self._data[CONF_PORT]})
        return await self._async_step_credentials()

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The device refuses the credentials."""
        self._data = {key: entry_data[key] for key in (CONF_HOST, CONF_PORT, CONF_VERSION)}
        return await self._async_step_credentials()

    async def async_step_community(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the community (v1 and v2c)."""
        return await self._async_step_credentials(user_input)

    async def async_step_v3(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the user and the keys (v3)."""
        return await self._async_step_credentials(user_input)

    async def _async_step_credentials(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        v3 = self._data[CONF_VERSION] == VERSION_3
        errors: dict[str, str] = {}
        if user_input is not None:
            credentials = dict(user_input)
            errors = _check_v3(credentials) if v3 else {}
            if not errors:
                data = self._data | credentials
                errors = await self._async_probe(data)
                if not errors:
                    self._data = data
                    return await self._async_found()
        # The secrets are not sent back to the browser.
        shown = {key: value for key, value in (user_input or {}).items() if key not in (CONF_AUTH_KEY, CONF_PRIV_KEY)}
        return self.async_show_form(
            step_id="v3" if v3 else "community",
            data_schema=self.add_suggested_values_to_schema(V3_SCHEMA if v3 else COMMUNITY_SCHEMA, shown),
            errors=errors,
            description_placeholders={"host": self._data[CONF_HOST]},
        )

    async def _async_probe(self, data: dict[str, Any]) -> dict[str, str]:
        """Read the device, return the errors to show."""
        try:
            client = await SnmpClient.async_create(self.hass, data)
            try:
                self._identity = await async_read_identity(client)
                self._interfaces = (await DeviceReader(client).async_read()).interfaces
            finally:
                client.close()
        except SnmpAuthError:
            return {"base": "invalid_auth"}
        except SnmpError:
            return {"base": "cannot_connect"}
        return {}

    async def _async_found(self) -> ConfigFlowResult:
        """The device answered: update the entry, or go on with its interfaces."""
        unique_id = self._identity.mac or f"{self._data[CONF_HOST]}:{self._data[CONF_PORT]}"
        await self.async_set_unique_id(unique_id, raise_on_progress=False)
        if self.source in (SOURCE_REAUTH, SOURCE_RECONFIGURE):
            entry = self._get_reauth_entry() if self.source == SOURCE_REAUTH else self._get_reconfigure_entry()
            # Without a MAC address, before or now, nothing says that it is another device.
            if self._identity.mac and entry.unique_id and entry.unique_id.count(":") == 5:
                self._abort_if_unique_id_mismatch(reason="wrong_device")
            kept = {CONF_TAKEOVER: entry.data[CONF_TAKEOVER]} if CONF_TAKEOVER in entry.data else {}
            # The entry's update listener reloads it; a setup that failed has no listener.
            if entry.update_listeners and dict(entry.data) != self._data | kept:
                self.hass.config_entries.async_update_entry(entry, data=self._data | kept)
                return self.async_abort(reason=f"{self.source}_successful")
            return self.async_update_reload_and_abort(entry, data=self._data | kept)
        self._abort_if_unique_id_configured()
        sensors = await async_yaml_sensors(self.hass, self._data[CONF_HOST])
        self._takeover = match_interfaces(sensors or {}, self._interfaces)
        return await self.async_step_interfaces()

    async def async_step_interfaces(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Name the device and choose its interfaces."""
        if user_input is not None:
            chosen = user_input.get(CONF_INTERFACES, [])
            data = dict(self._data)
            if user_input.get(CONF_TAKEOVER):
                data[CONF_TAKEOVER] = {key: value for key, value in self._takeover.items() if key in chosen}
            return self.async_create_entry(
                title=user_input[CONF_NAME].strip() or self._data[CONF_HOST],
                data=data,
                options={
                    CONF_INTERFACES: chosen,
                    CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
                    CONF_PERIODS: user_input[CONF_PERIODS],
                },
            )
        ports = [key for key, interface in self._interfaces.items() if interface.ethernet]
        fields: dict[Any, Any] = {
            vol.Required(CONF_NAME, default=self._identity.name or self._data[CONF_HOST]): TextSelector(),
            vol.Optional(CONF_INTERFACES, default=ports or list(self._interfaces)): _interface_selector(
                self._interfaces
            ),
            vol.Required(CONF_PERIODS, default=False): BooleanSelector(),
        }
        if self._takeover:
            fields[vol.Required(CONF_TAKEOVER, default=True)] = BooleanSelector()
        return self.async_show_form(
            step_id="interfaces",
            data_schema=vol.Schema(fields),
            description_placeholders={
                "device": self._identity.description or self._data[CONF_HOST],
                "count": str(sum(len(directions) for directions in self._takeover.values())),
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: SnmpConfigEntry) -> SnmpOptionsFlow:
        """Options of a device."""
        return SnmpOptionsFlow()


class SnmpOptionsFlow(OptionsFlow):
    """Interfaces, interval, and totals of the day and the month."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_INTERFACES: user_input.get(CONF_INTERFACES, []),
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_PERIODS: user_input[CONF_PERIODS],
                }
            )
        options = self.config_entry.options
        chosen = options.get(CONF_INTERFACES, [])
        # Not loaded (the device is off): only the interfaces already chosen can be shown.
        coordinator = getattr(self.config_entry, "runtime_data", None)
        interfaces = coordinator.data.interfaces if coordinator and coordinator.data else {}
        schema = vol.Schema(
            {
                vol.Optional(CONF_INTERFACES, default=chosen): _interface_selector(interfaces, chosen),
                vol.Required(
                    CONF_SCAN_INTERVAL, default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                ): INTERVAL,
                vol.Required(CONF_PERIODS, default=options.get(CONF_PERIODS, False)): BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
