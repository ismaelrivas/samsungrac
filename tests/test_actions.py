# pylint: disable=protected-access,redefined-outer-name,unused-import,unused-variable,unnecessary-pass,import-outside-toplevel,unexpected-keyword-arg,not-context-manager,unused-argument,no-member,invalid-name,pointless-string-statement,reimported,ungrouped-imports,line-too-long,wrong-import-order,unsupported-membership-test
"""Tests for Climate IP actions (services.yaml) and entity service registration."""

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import yaml

from custom_components.climate_ip import SET_PROPERTY_SCHEMA, async_setup
from custom_components.climate_ip.climate import ClimateIP
from custom_components.climate_ip.const import DOMAIN, SERVICE_SET_PROPERTY
from custom_components.climate_ip.coordinator import SamsungClimateCoordinator
from homeassistant.components.climate import ClimateEntityDescription
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant


async def test_set_property_action(hass: HomeAssistant) -> None:
    """Test that set_property action correctly calls the entity method."""
    mock_coordinator = MagicMock(spec=SamsungClimateCoordinator)
    mock_coordinator.unique_id = "test_unique_id_001"
    mock_coordinator.log_prefix = "[ActionTest]"
    mock_coordinator.controller = MagicMock()
    mock_coordinator.controller.operations = {
        "hvac_mode": MagicMock(),
        "fan_mode": MagicMock(),
    }
    mock_coordinator.controller.state_attributes = {}
    mock_coordinator.attributes = []
    mock_coordinator.is_push_device = False
    mock_coordinator.poll = True
    mock_coordinator.temperature_unit = "°C"
    mock_coordinator.data = MagicMock(
        hvac_mode="cool",
        target_temperature=22.0,
        current_temperature=None,
        fan_mode="auto",
        swing_mode=None,
        preset_mode=None,
        hvac_modes=["cool", "heat"],
        fan_modes=["auto", "low"],
        swing_modes=[],
        preset_modes=[],
    )
    mock_coordinator.entry = MagicMock(options={}, data={})
    mock_coordinator.config_entry = mock_coordinator.entry
    mock_coordinator.device_info = MagicMock()
    mock_coordinator.async_set_property = AsyncMock()
    mock_coordinator.register_entity = MagicMock()
    mock_coordinator.coordinator = None

    description = ClimateEntityDescription(
        key="samsung_ac", translation_key="samsung_ac"
    )
    entity = ClimateIP(mock_coordinator, description)
    entity.hass = hass
    entity.entity_id = "climate.test_ac"
    entity.async_write_ha_state = MagicMock()

    mock_coordinator.controller.operations = ["AC_FUN_POWER"]
    scheduled_tasks: list[asyncio.Task[Any]] = []

    def _schedule_task(coro: Any, **_kw: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        scheduled_tasks.append(task)
        return task

    hass.async_create_task.side_effect = _schedule_task
    await entity.async_service_set_property("AC_FUN_POWER", "On")
    await asyncio.gather(*scheduled_tasks)

    mock_coordinator.async_set_property.assert_awaited_once_with("AC_FUN_POWER", "On")


async def test_async_setup_registers_services_and_services_yaml_valid(
    hass: HomeAssistant,
) -> None:
    """Verify async_setup registers set_property via platform entity service and services.yaml matches."""
    with patch(
        "custom_components.climate_ip.service.async_register_platform_entity_service"
    ) as mock_register_entity_service:
        assert await async_setup(hass, {}) is True

    mock_register_entity_service.assert_called_once_with(
        hass,
        DOMAIN,
        SERVICE_SET_PROPERTY,
        entity_domain=Platform.CLIMATE,
        schema=SET_PROPERTY_SCHEMA,
        func="async_service_set_property",
    )

    integration_root = Path(__file__).resolve().parent.parent
    assert not (integration_root / "actions.yaml").exists()

    services_data = yaml.safe_load(
        (integration_root / "services.yaml").read_text(encoding="utf-8")
    )
    assert isinstance(services_data, dict)
    assert {"reload", "set_property"} <= set(services_data)
    set_prop_def = services_data["set_property"]
    assert set_prop_def["target"]["entity"]["domain"] == Platform.CLIMATE
    assert set_prop_def["target"]["entity"]["integration"] == DOMAIN
    assert {"key", "value"} <= set(set_prop_def["fields"])
