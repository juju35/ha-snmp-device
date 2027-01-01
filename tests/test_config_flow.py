"""Setup, options, reconfiguration and new credentials."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.snmp_device import device as mib
from custom_components.snmp_device.client import SnmpAuthError, SnmpError
from custom_components.snmp_device.const import DOMAIN

from .conftest import HOST, MAC, FakeSwitch

YAML = "custom_components.snmp_device.yaml_sensors.async_hass_config_yaml"
ADDRESS = {"host": f" {HOST} ", "port": 161, "version": "2c"}


@pytest.fixture(autouse=True)
def yaml_config() -> Any:
    """YAML files with a sensor of this switch, one of another and one of something else."""
    sensors = [
        {"platform": "snmp", "host": HOST, "name": "Switch Séjour - Port 1 In", "baseoid": f"{mib.IF_IN_OCTETS}.1"},
        {"platform": "snmp", "host": HOST, "name": "Switch Séjour - Port 1 Out", "baseoid": f".{mib.IF_OUT_OCTETS}.1"},
        {"platform": "snmp", "host": HOST, "name": "Switch Séjour - Nom", "baseoid": mib.SYS_NAME},
        {"platform": "snmp", "host": "192.168.1.99", "name": "Other In", "baseoid": f"{mib.IF_IN_OCTETS}.1"},
        {"platform": "template"},
    ]
    with patch(YAML, return_value={"sensor": sensors}) as config:
        yield config


async def _to_credentials(hass: HomeAssistant, address: dict[str, Any] = ADDRESS) -> Any:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    return await hass.config_entries.flow.async_configure(result["flow_id"], address)


async def test_setup(hass: HomeAssistant, switch: FakeSwitch) -> None:
    """Address, community, then the ports found and the YAML sensors."""
    result = await _to_credentials(hass)
    assert result["step_id"] == "community"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"community": "home"})
    assert result["step_id"] == "interfaces"
    assert result["description_placeholders"]["count"] == "2"
    defaults = result["data_schema"]({})
    assert defaults["interfaces"] == [f"g{n}" for n in range(1, 9)]
    assert (defaults["name"], defaults["takeover"]) == ("Living room switch", True)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Switch Séjour", "interfaces": ["g1", "g2"], "periods": False, "takeover": True}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Switch Séjour"
    assert result["result"].unique_id == MAC
    assert result["options"]["interfaces"] == ["g1", "g2"]
    assert result["data"]["host"] == HOST
    assert result["data"]["takeover"] == {
        "g1": {"received": "sensor.switch_sejour_port_1_in", "sent": "sensor.switch_sejour_port_1_out"}
    }
    # The same device again, by address then by MAC.
    assert (await _to_credentials(hass))["reason"] == "already_configured"
    result = await _to_credentials(hass, {**ADDRESS, "host": "switch.local"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"community": "home"})
    assert result["reason"] == "already_configured"


async def test_no_yaml_no_question(hass: HomeAssistant, switch: FakeSwitch, yaml_config: Any) -> None:
    """Nothing to take over: not asked. Without a bridge table, the ports are still numbered."""
    yaml_config.return_value = {}
    switch.bridge = False
    result = await _to_credentials(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"community": "home"})
    assert "takeover" not in result["data_schema"]({})
    options = next(
        field.config["options"] for key, field in result["data_schema"].schema.items() if key == "interfaces"
    )
    assert options[0]["label"] == "Port 1 (g1) · 1000 Mbit/s"
    assert options[2]["label"] == "Port 3 (g3) · Office · 1000 Mbit/s"


@pytest.mark.parametrize(
    ("error", "shown"), [(SnmpError("timeout"), "cannot_connect"), (SnmpAuthError("digest"), "invalid_auth")]
)
async def test_errors_then_success(hass: HomeAssistant, switch: FakeSwitch, error: Exception, shown: str) -> None:
    """An error is shown, and the form can be sent again."""
    switch.error = error
    result = await _to_credentials(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"community": "home"})
    assert result["errors"] == {"base": shown}
    switch.error = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"community": "home"})
    assert result["step_id"] == "interfaces"


async def test_v3_keys(hass: HomeAssistant, switch: FakeSwitch) -> None:
    """A protocol needs its key, encryption needs authentication."""
    result = await _to_credentials(hass, {**ADDRESS, "version": "3"})
    assert result["step_id"] == "v3"
    base = {"username": "ha", "auth_protocol": "sha256", "priv_protocol": "none"}
    for user_input, errors in (
        ({**base, "auth_key": "short"}, {"auth_key": "key_too_short"}),
        (
            {"username": "ha", "auth_protocol": "none", "priv_protocol": "aes128", "priv_key": "long enough"},
            {"auth_protocol": "privacy_needs_authentication"},
        ),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input)
        assert result["errors"] == errors
    assert not switch.clients
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**base, "auth_key": "long enough", "priv_key": "left over"}
    )
    assert result["step_id"] == "interfaces"
    assert "priv_key" not in switch.clients[-1]


async def test_options(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry) -> None:
    """The ports of the switch, and one that it no longer lists."""
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "interfaces": ["g1", "gone"]})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    selector = next(field for key, field in result["data_schema"].schema.items() if key == "interfaces")
    assert [option["value"] for option in selector.config["options"]][-2:] == ["vlan1", "gone"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"interfaces": ["g2"], "scan_interval": 60, "periods": True}
    )
    await hass.async_block_till_done()
    assert entry.options == {"interfaces": ["g2"], "scan_interval": 60, "periods": True}
    assert hass.states.get("binary_sensor.switch_port_2") is not None


async def test_reconfigure(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry) -> None:
    """A new address for the same switch, not for another one."""
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    switch.mac = bytes.fromhex("aabbcc000099")
    for reason, host in (("wrong_device", HOST), ("reconfigure_successful", "192.168.1.30")):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": "192.168.1.30", "port": 161, "version": "2c"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"community": "new"})
        await hass.async_block_till_done()
        assert result["reason"] == reason
        assert entry.data["host"] == host
        switch.mac = bytes.fromhex(MAC.replace(":", ""))
    assert switch.clients[-1]["community"] == "new"


async def test_reauth(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry) -> None:
    """New credentials, the rest stays."""
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "community"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"community": "new"})
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data == {"host": HOST, "port": 161, "version": "2c", "community": "new"}
