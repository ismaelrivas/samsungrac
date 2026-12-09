# pylint: disable=protected-access,too-many-locals,line-too-long,too-many-statements,redefined-outer-name
"""Integration, YAML, controller, and sensor tests for IntesisBox."""

import json
import logging
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest

from custom_components.climate_ip.connection_intesisbox import ConnectionIntesisBox
from custom_components.climate_ip.const import (
    CONF_CONFIG_FILE,
    CONF_DEVICE_TYPE,
    CONF_TOKEN,
    DEVICE_TYPE_INTESISBOX,
)
from custom_components.climate_ip.controller_yaml import YamlController
from custom_components.climate_ip.coordinator import SamsungClimateCoordinator
from custom_components.climate_ip.exceptions import CannotConnect
from homeassistant.components.climate import HVACMode
from homeassistant.const import CONF_IP_ADDRESS, CONF_MAC, CONF_NAME, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util.yaml import load_yaml

_LOGGER = logging.getLogger(__name__)


def test_intesisbox_yaml_loading() -> None:
    """Test that intesisbox.yaml is valid YAML and conforms to climate_ip structure."""
    yaml_path = Path(__file__).parents[1] / "intesisbox.yaml"
    assert yaml_path.exists(), "intesisbox.yaml file missing"

    content = load_yaml(str(yaml_path))
    assert isinstance(content, dict)
    assert "device" in content
    dev = content["device"]
    assert dev.get("name") == "intesisbox"
    assert dev.get("poll") is True
    assert dev.get("connection", {}).get("type") == "intesisbox"
    assert dev.get("status", {}).get("connection_template") == "STATUS,1"

    # Verify operations
    ops = dev.get("operations", {})
    assert "hvac" in ops
    assert "temperature" in ops
    assert "fan" in ops
    assert "swing" in ops

    # Verify attributes
    attrs = dev.get("attributes", {})
    assert "current_temperature" in attrs
    assert "min_temp" in attrs
    assert "max_temp" in attrs

    # Verify switches & sensors
    assert "power" in dev.get("switches", {})
    assert "error_status" in dev.get("sensors", {})
    assert "error_code" in dev.get("sensors", {})
    assert "vane_horizontal" in dev.get("sensors", {})


@pytest.mark.asyncio
async def test_intesisbox_controller_climate_state(hass: HomeAssistant) -> None:
    """Test YamlController loading intesisbox.yaml and correctly parsing typed climate_state."""
    hass.data = {}
    hass.config.units.temperature_unit = "°C"
    config = {
        CONF_CONFIG_FILE: "intesisbox.yaml",
        CONF_DEVICE_TYPE: DEVICE_TYPE_INTESISBOX,
        CONF_IP_ADDRESS: "127.0.0.1",
        CONF_PORT: 3310,
        CONF_MAC: "001DC9A2C911",
        CONF_TOKEN: "001DC9A2C911",
    }
    controller = YamlController(config, logger=_LOGGER, hass=hass)
    assert await controller.loader.async_initialize() is True
    await controller.loader.async_finish_initialization()
    assert controller.loader.is_fully_initialized is True

    # Check operations and attributes loaded
    assert "temperature" in controller.loader.operations
    assert "current_temperature" in controller.loader.properties

    # Simulate state update with WMP default state
    wmp_state = {
        "ONOFF": "OFF",
        "MODE": "COOL",
        "SETPTEMP": "220",
        "FANSP": "AUTO",
        "VANEUD": "AUTO",
        "VANELR": "AUTO",
        "AMBTEMP": "230",
        "ERRSTATUS": "OK",
        "ERRCODE": "0",
    }

    # Ingest clean frame into immaculate network state
    controller.poller._pure_network_state = dict(wmp_state)
    st_getter = controller.loader.state_getter
    if st_getter:
        st_getter._value = wmp_state

    await controller.poller.async_update_properties_from_state(
        wmp_state, force_update=True
    )

    # Validate target and current temperatures
    assert controller.get_property("temperature") == 22.0
    assert controller.get_property("current_temperature") == 23.0

    # Validate sensor properties loaded from intesisbox.yaml
    assert len(controller.sensors) == 3
    sensor_ids = [s.id for s in controller.sensors]
    assert "error_status" in sensor_ids
    assert "error_code" in sensor_ids
    assert "vane_horizontal" in sensor_ids
    assert controller.get_property("error_status") == "OK"
    assert controller.get_property("error_code") == "0"
    assert controller.get_property("vane_horizontal") == "AUTO"

    state = controller.climate_state
    assert state.target_temperature == 22.0
    assert state.current_temperature == 23.0
    assert state.hvac_mode == HVACMode.OFF
    assert state.fan_mode == "auto"
    assert state.swing_mode == "off"

    # Test setting operations generates exact WMP SET commands
    with patch.object(
        ConnectionIntesisBox, "async_execute", new_callable=AsyncMock
    ) as mock_exec:
        mock_exec.return_value = ("{}", {})

        # 1. Target Temperature 24.5 °C -> SET,1:SETPTEMP,245
        res = await controller.async_set_property("temperature", 24.5)
        assert res is True
        assert "SET,1:SETPTEMP,245" in mock_exec.call_args[0][2]

        # 2. Fan mode high -> SET,1:FANSP,4
        res = await controller.async_set_property("fan_mode", "high")
        assert res is True
        assert "SET,1:FANSP,4" in mock_exec.call_args[0][2]

        # 3. Swing mode vertical -> SET,1:VANEUD,SWING
        res = await controller.async_set_property("swing_mode", "vertical")
        assert res is True
        assert "SET,1:VANEUD,SWING" in mock_exec.call_args[0][2]


def test_intesisbox_auth_yaml_loading() -> None:
    """Test that auth_flows/intesisbox_auth.yaml is valid."""
    auth_path = Path(__file__).parents[1] / "auth_flows" / "intesisbox_auth.yaml"
    assert auth_path.exists(), "intesisbox_auth.yaml file missing"

    content = load_yaml(str(auth_path))
    assert isinstance(content, dict)
    flow = content.get("auth_flow", {})
    assert flow.get("mode") == "stream"
    assert flow.get("request_pairing", {}).get("port") == 3310
    assert flow.get("request_pairing", {}).get("payload") == "ID\r\n"
    assert "regex" in flow.get("extract_template", {})


@pytest.mark.asyncio
async def test_intesisbox_offline_error_and_repair_lifecycle(
    hass: HomeAssistant,
) -> None:
    """Test clean HomeAssistantError on command failure and poller repair issue lifecycle."""
    hass.data = {}
    hass.config.units.temperature_unit = "°C"
    config = {
        CONF_CONFIG_FILE: "intesisbox.yaml",
        CONF_DEVICE_TYPE: DEVICE_TYPE_INTESISBOX,
        CONF_NAME: "IntesisBox (192.168.1.195)",
        CONF_IP_ADDRESS: "192.168.1.195",
        CONF_PORT: 3310,
        CONF_MAC: "001DC9A2C911",
        CONF_TOKEN: "001DC9A2C911",
    }
    controller = YamlController(config, logger=_LOGGER, hass=hass)
    await controller.loader.async_initialize()
    await controller.loader.async_finish_initialization()

    mock_entry = MagicMock()
    mock_entry.options = {}
    mock_entry.data = config
    mock_entry.unique_id = "001DC9A2C911"
    mock_entry.entry_id = "entry_123"

    coordinator = SamsungClimateCoordinator(hass, controller, mock_entry)
    coordinator.async_request_refresh = AsyncMock()

    # 1. Verify clean, elegant error handling on service call without raw tracebacks
    with patch.object(
        controller.connection,
        "async_execute",
        side_effect=CannotConnect("Connect call failed"),
    ):
        with pytest.raises(HomeAssistantError) as exc_info:
            await coordinator.async_set_property("hvac_mode", HVACMode.COOL)

        assert "Connection error: could not set value for" in str(exc_info.value)

    # 2. Verify poller repair issue lifecycle (as defined in controller_yaml_polling.py)
    poller = controller.poller
    poller._cached_device_state = {"ONOFF": "ON"}
    poller._consecutive_connection_errors = 0

    mono_now = 100.0
    with (
        patch(
            "custom_components.climate_ip.controller_yaml_polling.time.monotonic",
            side_effect=lambda: mono_now,
        ),
        patch.object(
            YamlController, "available", new_callable=PropertyMock, return_value=True
        ),
        patch(
            "custom_components.climate_ip.controller_yaml_polling.async_create_issue"
        ) as mock_create_issue,
    ):
        # Simulate connection errors during polling
        with patch.object(
            ConnectionIntesisBox, "async_execute", side_effect=CannotConnect("Offline")
        ):
            # 1st failure: cache/grace
            state1 = await poller.async_get_status()
            assert state1 == {"ONOFF": "ON"}
            assert not mock_create_issue.called
            assert poller._consecutive_connection_errors == 1

            # 2nd failure: cache/grace
            mono_now = 160.0
            state2 = await poller.async_get_status()
            assert state2 == {"ONOFF": "ON"}
            assert not mock_create_issue.called
            assert poller._consecutive_connection_errors == 2

            # 3rd failure after min offline duration: threshold reached -> triggers repair issue
            mono_now = 100.0 + poller.REPAIR_ISSUE_MIN_OFFLINE_SEC
            with pytest.raises(UpdateFailed):
                await poller.async_get_status()

            assert mock_create_issue.called
            assert mock_create_issue.call_args[0][2] == "device_offline_001DC9A2C911"
            assert (
                mock_create_issue.call_args[1]["translation_key"] == "connection_failed"
            )
            assert (
                mock_create_issue.call_args[1]["translation_placeholders"][
                    "device_name"
                ]
                == "IntesisBox (192.168.1.195)"
            )

    # 3. Verify clearing of repair issue on connection recovery
    with patch(
        "custom_components.climate_ip.controller_yaml_polling.async_delete_issue"
    ) as mock_delete_issue:
        mock_data = {"ONOFF": "ON", "MODE": "COOL", "SETPTEMP": 220, "AMBTEMP": 240}
        with patch.object(
            ConnectionIntesisBox,
            "async_execute",
            return_value=(json.dumps(mock_data), {}),
        ):
            state = await poller.async_get_status()
            assert state is not None
            assert poller._consecutive_connection_errors == 0
            assert mock_delete_issue.called
            assert mock_delete_issue.call_args[0][2] == "device_offline_001DC9A2C911"


@pytest.mark.asyncio
async def test_intesisbox_sensor_platform_setup(hass: HomeAssistant) -> None:
    """Test that sensor platform creates entities for IntesisBox sensors."""
    from custom_components.climate_ip.sensor import async_setup_entry

    hass.data = {}
    hass.config.units.temperature_unit = "°C"
    config = {
        CONF_CONFIG_FILE: "intesisbox.yaml",
        CONF_DEVICE_TYPE: DEVICE_TYPE_INTESISBOX,
        CONF_IP_ADDRESS: "127.0.0.1",
        CONF_PORT: 3310,
        CONF_TOKEN: "001DC9A2C911",
        CONF_MAC: "001DC9A2C911",
    }
    controller = YamlController(config, logger=_LOGGER, hass=hass)
    await controller.loader.async_initialize()
    await controller.loader.async_finish_initialization()

    mock_entry = MagicMock()
    mock_entry.data = config
    mock_entry.unique_id = "001DC9A2C911"
    coordinator = SamsungClimateCoordinator(hass, controller, mock_entry)
    mock_entry.runtime_data = coordinator

    added_entities: list[Any] = []
    await async_setup_entry(hass, mock_entry, added_entities.extend)

    assert len(added_entities) == 3
    keys = [e.entity_description.key for e in added_entities]
    assert "error_status" in keys
    assert "error_code" in keys
    assert "vane_horizontal" in keys

    # Push a state update
    wmp_state = {
        "ONOFF": "ON",
        "ERRSTATUS": "ERR",
        "ERRCODE": "12",
        "VANELR": "SWING",
    }
    await controller.poller.async_update_properties_from_state(
        wmp_state, force_update=True
    )

    for entity in added_entities:
        entity._update_state()
        if entity.entity_description.key == "error_status":
            assert entity.native_value == "ERR"
        elif entity.entity_description.key == "error_code":
            assert entity.native_value == "12"
        elif entity.entity_description.key == "vane_horizontal":
            assert entity.native_value == "SWING"


@pytest.mark.asyncio
async def test_intesisbox_yaml_temperature_sentinel_and_idempotence(
    hass: HomeAssistant,
) -> None:
    """Verify intesisbox.yaml handles 32768 sentinel (None) and is idempotent against double division."""
    hass.data = {}
    hass.config.units.temperature_unit = "°C"
    config = {
        CONF_CONFIG_FILE: "intesisbox.yaml",
        CONF_DEVICE_TYPE: DEVICE_TYPE_INTESISBOX,
        CONF_IP_ADDRESS: "127.0.0.1",
        CONF_PORT: 3310,
        CONF_MAC: "001DC9A2C911",
        CONF_TOKEN: "001DC9A2C911",
    }
    controller = YamlController(config, logger=_LOGGER, hass=hass)
    assert await controller.loader.async_initialize() is True
    await controller.loader.async_finish_initialization()
    assert controller.loader.is_fully_initialized is True

    # 1. FAN mode: SETPTEMP=32768 sentinel should evaluate to None
    fan_state = {
        "ONOFF": "ON",
        "MODE": "FAN",
        "SETPTEMP": "32768",
        "AMBTEMP": "280",
    }
    controller.poller._pure_network_state = dict(fan_state)
    if controller.loader.state_getter:
        controller.loader.state_getter._value = fan_state
    await controller.poller.async_update_properties_from_state(
        fan_state, force_update=True
    )

    assert controller.get_property("temperature") is None
    assert controller.get_property("current_temperature") == 28.0

    # 2. DRY mode: SETPTEMP=260 should evaluate to 26.0
    dry_state = {
        "ONOFF": "ON",
        "MODE": "DRY",
        "SETPTEMP": "260",
        "AMBTEMP": "280",
    }
    controller.poller._pure_network_state = dict(dry_state)
    if controller.loader.state_getter:
        controller.loader.state_getter._value = dry_state
    await controller.poller.async_update_properties_from_state(
        dry_state, force_update=True
    )

    assert controller.get_property("temperature") == 26.0
    assert controller.get_property("current_temperature") == 28.0

    # 3. Idempotence test: If state in memory is already converted (26.0 and 28.0), NO double division!
    already_converted_state = {
        "ONOFF": "ON",
        "MODE": "DRY",
        "SETPTEMP": 26.0,
        "AMBTEMP": 28.0,
    }
    controller.poller._pure_network_state = dict(already_converted_state)
    if controller.loader.state_getter:
        controller.loader.state_getter._value = already_converted_state
    await controller.poller.async_update_properties_from_state(
        already_converted_state, force_update=True
    )

    assert controller.get_property("temperature") == 26.0
    assert controller.get_property("current_temperature") == 28.0


@pytest.mark.asyncio
async def test_intesisbox_dry_mode_fan_coercion_and_validation(
    hass: HomeAssistant,
) -> None:
    """Test that switching to DRY mode forces FANSP AUTO and restricts fan modes to auto."""
    hass.data = {}
    hass.config.units.temperature_unit = "°C"
    config = {
        CONF_CONFIG_FILE: "intesisbox.yaml",
        CONF_DEVICE_TYPE: DEVICE_TYPE_INTESISBOX,
        CONF_IP_ADDRESS: "127.0.0.1",
        CONF_PORT: 3310,
        CONF_MAC: "001DC9A2C911",
        CONF_TOKEN: "001DC9A2C911",
    }
    controller = YamlController(config, logger=_LOGGER, hass=hass)
    assert await controller.loader.async_initialize() is True
    await controller.loader.async_finish_initialization()

    # 1. COOL mode with fan_mode=low (FANSP=2) and _LIMITS_FANSP="[AUTO,2,3,4]"
    cool_state = {
        "ONOFF": "ON",
        "MODE": "COOL",
        "SETPTEMP": "240",
        "FANSP": "2",
        "AMBTEMP": "260",
        "_LIMITS_FANSP": "[AUTO,2,3,4]",
    }
    controller.poller._pure_network_state = dict(cool_state)
    if controller.loader.state_getter:
        controller.loader.state_getter._value = cool_state
    await controller.poller.async_update_properties_from_state(
        cool_state, force_update=True
    )

    # In COOL mode with [AUTO,2,3,4], quiet (1) is excluded
    fan_op = controller.loader.operations["fan_mode"]
    valid_fan_modes = fan_op.values
    assert "auto" in valid_fan_modes
    assert "low" in valid_fan_modes
    assert "medium" in valid_fan_modes
    assert "high" in valid_fan_modes
    assert "quiet" not in valid_fan_modes
    assert controller.get_property("fan_mode") == "low"

    # If _LIMITS_FANSP contains "1" (e.g. [AUTO,1,2,3,4]), quiet is included
    cool_state_with_quiet = dict(cool_state)
    cool_state_with_quiet["_LIMITS_FANSP"] = "[AUTO,1,2,3,4]"
    controller.poller._pure_network_state = dict(cool_state_with_quiet)
    if controller.loader.state_getter:
        controller.loader.state_getter._value = cool_state_with_quiet
    await controller.poller.async_update_properties_from_state(
        cool_state_with_quiet, force_update=True
    )
    valid_with_quiet = fan_op.values
    assert "quiet" in valid_with_quiet
    assert "low" in valid_with_quiet
    assert "medium" in valid_with_quiet
    assert "high" in valid_with_quiet

    # 2. When switching to DRY mode, verify command template emits SET,1:FANSP,AUTO then SET,1:MODE,DRY
    with patch.object(
        ConnectionIntesisBox, "async_execute", new_callable=AsyncMock
    ) as mock_exec:
        mock_exec.return_value = ("{}", {})
        res = await controller.async_set_property("hvac_mode", "dry")
        assert res is True
        sent_data = mock_exec.call_args[0][2]
        assert "SET,1:FANSP,AUTO" in sent_data
        assert "SET,1:MODE,DRY" in sent_data
        # Ensure FANSP,AUTO precedes MODE,DRY
        assert sent_data.index("SET,1:FANSP,AUTO") < sent_data.index("SET,1:MODE,DRY")

    # 3. DRY mode: only 'auto' is valid in fan_modes
    dry_state = {
        "ONOFF": "ON",
        "MODE": "DRY",
        "SETPTEMP": "240",
        "FANSP": "AUTO",
        "AMBTEMP": "260",
        "_LIMITS_FANSP": "[AUTO,2,3,4]",
    }
    controller.poller._pure_network_state = dict(dry_state)
    if controller.loader.state_getter:
        controller.loader.state_getter._value = dry_state
    await controller.poller.async_update_properties_from_state(
        dry_state, force_update=True
    )

    dry_fan_modes = fan_op.values
    assert dry_fan_modes == ["auto"]
    assert controller.get_property("fan_mode") == "auto"

    # 4. Even if device_state had FANSP='2' in DRY mode, status_template forces 'auto'
    inconsistent_dry_state = {
        "ONOFF": "ON",
        "MODE": "DRY",
        "SETPTEMP": "240",
        "FANSP": "2",
        "AMBTEMP": "260",
    }
    controller.poller._pure_network_state = dict(inconsistent_dry_state)
    if controller.loader.state_getter:
        controller.loader.state_getter._value = inconsistent_dry_state
    await controller.poller.async_update_properties_from_state(
        inconsistent_dry_state, force_update=True
    )
    assert controller.get_property("fan_mode") == "auto"

    # 5. Setting fan_mode to low while in DRY mode produces empty command (no-op)
    with patch.object(
        ConnectionIntesisBox, "async_execute", new_callable=AsyncMock
    ) as mock_exec:
        mock_exec.return_value = ("{}", {})
        await controller.async_set_property("fan_mode", "low")
        if mock_exec.called:
            sent = mock_exec.call_args[0][2]
            assert "SET,1:FANSP,2" not in sent

    # 6. Optimistic cascade check: when switching to dry, FANSP cascades to AUTO
    state_for_cascade = {"ONOFF": "ON", "MODE": "COOL", "FANSP": "2"}
    hvac_op = controller.loader.operations["hvac_mode"]
    hvac_op.apply_optimistic_cascades(state_for_cascade, "dry")
    assert state_for_cascade["FANSP"] == "AUTO"


@pytest.mark.asyncio
async def test_intesisbox_swing_mode_dynamic_limits(hass: HomeAssistant) -> None:
    """Test that swing_mode dynamically adapts to VANEUD and VANELR limits (Option A)."""
    hass.data = {}
    hass.config.units.temperature_unit = "°C"
    config = {
        CONF_CONFIG_FILE: "intesisbox.yaml",
        CONF_DEVICE_TYPE: DEVICE_TYPE_INTESISBOX,
        CONF_IP_ADDRESS: "192.168.1.101",
        CONF_PORT: 3310,
        CONF_MAC: "001DC982C938",
        CONF_TOKEN: "001DC982C938",
    }
    controller = YamlController(config, logger=_LOGGER, hass=hass)
    assert await controller.loader.async_initialize() is True
    await controller.loader.async_finish_initialization()

    # Scenario 1: Real AC with [AUTO,SWING,PULSE] on both VANEUD and VANELR
    state_real_ac = {
        "ONOFF": "ON",
        "MODE": "COOL",
        "SETPTEMP": "240",
        "FANSP": "AUTO",
        "VANEUD": "AUTO",
        "VANELR": "AUTO",
        "AMBTEMP": "260",
        "_LIMITS_VANEUD": "[AUTO,SWING,PULSE]",
        "_LIMITS_VANELR": "[AUTO,SWING,PULSE]",
    }
    controller.poller._pure_network_state = dict(state_real_ac)
    await controller.poller.async_update_properties_from_state(
        state_real_ac, force_update=True
    )

    climate_state = controller.climate_state
    # swing_modes must include off, vertical, horizontal, both, pulse, and EXCLUDE 1..5
    assert set(climate_state.swing_modes) == {
        "off",
        "vertical",
        "horizontal",
        "both",
        "pulse",
    }
    assert "1" not in climate_state.swing_modes
    assert "2" not in climate_state.swing_modes
    assert climate_state.swing_mode == "off"

    # Test status_template parsing of swing states
    state_real_ac["VANEUD"] = "SWING"
    state_real_ac["VANELR"] = "SWING"
    await controller.poller.async_update_properties_from_state(
        state_real_ac, force_update=True
    )
    assert controller.climate_state.swing_mode == "both"

    state_real_ac["VANEUD"] = "AUTO"
    state_real_ac["VANELR"] = "SWING"
    await controller.poller.async_update_properties_from_state(
        state_real_ac, force_update=True
    )
    assert controller.climate_state.swing_mode == "horizontal"

    state_real_ac["VANEUD"] = "PULSE"
    state_real_ac["VANELR"] = "AUTO"
    await controller.poller.async_update_properties_from_state(
        state_real_ac, force_update=True
    )
    assert controller.climate_state.swing_mode == "pulse"

    # Test command generation for Option A
    with patch.object(
        ConnectionIntesisBox, "async_execute", new_callable=AsyncMock
    ) as mock_exec:
        mock_exec.return_value = ("{}", {})

        # Vertical swing
        await controller.async_set_property("swing_mode", "vertical")
        sent = mock_exec.call_args[0][2]
        assert "SET,1:VANEUD,SWING" in sent

        # Both swing
        await controller.async_set_property("swing_mode", "both")
        sent = mock_exec.call_args[0][2]
        assert "SET,1:VANEUD,SWING" in sent
        assert "SET,1:VANELR,SWING" in sent

        # Horizontal swing
        await controller.async_set_property("swing_mode", "horizontal")
        sent = mock_exec.call_args[0][2]
        assert "SET,1:VANELR,SWING" in sent

        # Pulse mode
        await controller.async_set_property("swing_mode", "pulse")
        sent = mock_exec.call_args[0][2]
        assert "SET,1:VANEUD,PULSE" in sent

    # Scenario 2: Standard unit with fixed positions and no horizontal vane
    controller.poller._pending_updates.clear()
    state_positions_ac = {
        "ONOFF": "ON",
        "MODE": "COOL",
        "SETPTEMP": "240",
        "FANSP": "AUTO",
        "VANEUD": "1",
        "AMBTEMP": "260",
        "_LIMITS_VANEUD": "[AUTO,1,2,3,4,5,SWING]",
        "_LIMITS_VANELR": "",
    }
    controller.poller._pure_network_state = dict(state_positions_ac)
    await controller.poller.async_update_properties_from_state(
        state_positions_ac, force_update=True
    )

    climate_state2 = controller.climate_state
    assert set(climate_state2.swing_modes) == {
        "off",
        "vertical",
        "1",
        "2",
        "3",
        "4",
        "5",
    }
    assert "horizontal" not in climate_state2.swing_modes
    assert "both" not in climate_state2.swing_modes
    assert "pulse" not in climate_state2.swing_modes
    assert climate_state2.swing_mode == "1"
