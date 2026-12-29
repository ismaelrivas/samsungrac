"""Syrupy platform snapshot tests across climate, sensor, switch, and binary_sensor."""

from datetime import datetime
import logging
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import MockConfigEntry
from syrupy.assertion import SnapshotAssertion

from custom_components.climate_ip import binary_sensor, climate, sensor, switch
from custom_components.climate_ip.const import (
    CONF_CONFIG_FILE,
    CONF_DEVICE_TYPE,
    DEVICE_TYPE_INTESISBOX,
    DEVICE_TYPE_SAMSUNG_2878,
    DOMAIN,
)
from custom_components.climate_ip.controller_yaml import YamlController
from custom_components.climate_ip.coordinator import SamsungClimateCoordinator
from homeassistant.const import (
    CONF_IP_ADDRESS,
    CONF_MAC,
    CONF_NAME,
    CONF_PORT,
    CONF_TOKEN,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant

_FROZEN_TIME = "2026-06-15 12:00:00+00:00"

# Option bits enabled: SPI/purify (2) + ECORUN_HEAT (16) + horizontal swing (1024)
# + humidity (2048) + ECORUN_COOL (4096) + used_power (16384) = 23570.
_SAMSUNG_2878_OPTIONCODE = str(2 | 16 | 1024 | 2048 | 4096 | 16384)

_SAMSUNG_2878_CONFIG: dict[str, Any] = {
    CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
    CONF_CONFIG_FILE: "samsung_2878.yaml",
    CONF_IP_ADDRESS: "127.0.0.1",
    CONF_PORT: 2878,
    CONF_MAC: "AA:BB:CC:DD:EE:01",
    CONF_TOKEN: "snapshot-token",
    CONF_NAME: "Living Room AC",
}

_SAMSUNG_2878_SAMPLE_STATE: dict[str, Any] = {
    "AC_FUN_POWER": "On",
    "AC_FUN_OPMODE": "Cool",
    "AC_FUN_TEMPSET": "22",
    "AC_FUN_TEMPNOW": "24",
    "AC_FUN_WINDLEVEL": "Auto",
    "AC_FUN_DIRECTION": "SwingUD",
    "AC_FUN_COMODE": "Off",
    "AC_FUN_SLEEP": "2",
    "AC_FUN_ERROR": "NULL",
    "AC_ADD_SPI": "On",
    "AC_ADD_BEEP": "Off",
    "AC_ADD_AUTOCLEAN": "On",
    "AC_ADD_LIGHT": "Off",
    "AC_ADD_STERILIZE": "Off",
    "AC_ADD_SMARTON": "On",
    "AC_ADD_WEATHER": "Off",
    "AC_ADD_HUMIDI": "52",
    "AC_ADD2_OPTIONCODE": _SAMSUNG_2878_OPTIONCODE,
    "AC_ADD2_USEDPOWER": "125",
    "AC_ADD2_USEDTIME": "345",
    "AC_ADD2_FILTER_USE_TIME": "120",
    "AC_ADD2_FILTERTIME": "500",
    "AC_ADD2_PANEL_VERSION": "201801",
    "AC_ADD2_OUT_VERSION": "191205",
    "AC_OUTDOOR_TEMP": "82",
    "AC_SG_WIFI": "Connected",
    "AC_SG_INTERNET": "Disconnected",
    "_protocol_version": "DPLUG-1.6",
    "_device_clock": "2026-06-15T12:00:00+00:00",
}

_INTESISBOX_CONFIG: dict[str, Any] = {
    CONF_DEVICE_TYPE: DEVICE_TYPE_INTESISBOX,
    CONF_CONFIG_FILE: "intesisbox.yaml",
    CONF_IP_ADDRESS: "127.0.0.1",
    CONF_PORT: 3310,
    CONF_MAC: "AA:BB:CC:DD:EE:02",
    CONF_NAME: "Bedroom IntesisBox",
}

_INTESISBOX_SAMPLE_STATE: dict[str, Any] = {
    "ONOFF": "ON",
    "MODE": "COOL",
    "SETPTEMP": "225",
    "AMBTEMP": "240",
    "FANSP": "2",
    "VANEUD": "SWING",
    "VANELR": "AUTO",
    "ERRSTATUS": "OK",
    "ERRCODE": "0",
    "_LIMITS_FANSP": "[AUTO,1,2,3,4]",
    "_LIMITS_VANEUD": "[AUTO,SWING,1,2,3]",
    "_LIMITS_VANELR": "[AUTO,SWING]",
}


def _normalize_value(value: Any) -> Any:
    """Convert non-primitive Home Assistant types to deterministic snapshot values."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, set):
        return sorted(_normalize_value(v) for v in value)
    if isinstance(value, tuple):
        return [_normalize_value(v) for v in value]
    if isinstance(value, list):
        return [_normalize_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _normalize_value(v) for k, v in sorted(value.items())}
    if hasattr(value, "value") and not isinstance(value, (int, float, str, bool)):
        return value.value
    return value


def _serialize_climate(entity: climate.ClimateIP) -> dict[str, Any]:
    """Extract deterministic platform attributes from a ClimateIP entity."""
    return {
        "unique_id": entity.unique_id,
        "translation_key": entity.translation_key,
        "has_entity_name": entity.has_entity_name,
        "name": entity.name,
        "device_info": _normalize_value(dict(entity.device_info or {})),
        "supported_features": int(entity.supported_features),
        "temperature_unit": entity.temperature_unit,
        "precision": entity.precision,
        "target_temperature_step": entity.target_temperature_step,
        "min_temp": entity.min_temp,
        "max_temp": entity.max_temp,
        "hvac_mode": _normalize_value(entity.hvac_mode),
        "hvac_modes": _normalize_value(entity.hvac_modes),
        "hvac_action": _normalize_value(entity.hvac_action),
        "current_temperature": entity.current_temperature,
        "target_temperature": entity.target_temperature,
        "fan_mode": entity.fan_mode,
        "fan_modes": entity.fan_modes,
        "swing_mode": entity.swing_mode,
        "swing_modes": entity.swing_modes,
        "preset_mode": entity.preset_mode,
        "preset_modes": entity.preset_modes,
        "extra_state_attributes": _normalize_value(entity.extra_state_attributes),
    }


def _serialize_sensor(entity: sensor.ClimateIpSensor) -> dict[str, Any]:
    """Extract deterministic platform attributes from a ClimateIpSensor entity."""
    desc = entity.entity_description
    return {
        "unique_id": entity.unique_id,
        "key": desc.key,
        "translation_key": desc.translation_key,
        "name": desc.name,
        "has_entity_name": entity.has_entity_name,
        "device_class": _normalize_value(desc.device_class),
        "state_class": _normalize_value(desc.state_class),
        "native_unit_of_measurement": desc.native_unit_of_measurement,
        "entity_category": _normalize_value(desc.entity_category),
        "icon": desc.icon,
        "options": desc.options,
        "native_value": _normalize_value(entity.native_value),
        "available": entity.available,
        "device_info": _normalize_value(dict(entity.device_info or {})),
    }


def _serialize_switch(entity: switch.SamsungClimateSwitch) -> dict[str, Any]:
    """Extract deterministic platform attributes from a SamsungClimateSwitch entity."""
    desc = entity.entity_description
    return {
        "unique_id": entity.unique_id,
        "key": desc.key,
        "translation_key": desc.translation_key,
        "has_entity_name": entity.has_entity_name,
        "device_class": _normalize_value(desc.device_class),
        "entity_category": _normalize_value(desc.entity_category),
        "icon": desc.icon,
        "is_on": entity.is_on,
        "available": entity.available,
        "device_info": _normalize_value(dict(entity.device_info or {})),
    }


def _serialize_binary_sensor(
    entity: binary_sensor.ClimateIPConnectivitySensor,
) -> dict[str, Any]:
    """Extract deterministic platform attributes from a connectivity binary sensor."""
    desc = entity.entity_description
    return {
        "unique_id": entity.unique_id,
        "key": desc.key,
        "translation_key": desc.translation_key,
        "has_entity_name": entity.has_entity_name,
        "device_class": _normalize_value(desc.device_class),
        "entity_category": _normalize_value(desc.entity_category),
        "available": entity.available,
        "is_on": entity.is_on,
        "device_info": _normalize_value(dict(entity.device_info or {})),
    }


async def _build_snapshot_entry(
    hass: HomeAssistant,
    config: dict[str, Any],
    sample_state: dict[str, Any],
    entry_id: str,
) -> tuple[MockConfigEntry, SamsungClimateCoordinator]:
    """Initialize a real YAML controller and coordinator against deterministic state."""
    hass.config.legacy_templates = False
    hass.config.units.temperature_unit = UnitOfTemperature.CELSIUS
    hass.data = {}

    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=entry_id,
        title=config[CONF_NAME],
        unique_id=config[CONF_MAC].replace(":", ""),
        data=dict(config),
        options={},
    )
    controller = YamlController(
        dict(config), logging.getLogger("test_snapshots"), hass=hass
    )
    assert await controller.loader.async_initialize() is True
    await controller.loader.async_finish_initialization()
    assert controller.loader.is_fully_initialized is True
    await controller.poller.async_update_properties_from_state(
        dict(sample_state), force_update=True
    )

    coordinator = SamsungClimateCoordinator(hass, controller, entry)
    coordinator.data = coordinator._create_device_state()
    coordinator.last_update_success = True
    entry.runtime_data = {controller.unique_id: coordinator}
    return entry, coordinator


async def test_climate_platform_snapshot(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    snapshot: SnapshotAssertion,
) -> None:
    """Snapshot ClimateIP entity metadata, modes, and state for Samsung 2878."""
    freezer.move_to(_FROZEN_TIME)
    entry, _ = await _build_snapshot_entry(
        hass, _SAMSUNG_2878_CONFIG, _SAMSUNG_2878_SAMPLE_STATE, "snap_samsung_climate"
    )
    added: list[climate.ClimateIP] = []
    await climate.async_setup_entry(hass, entry, added.extend)
    for entity in added:
        entity.hass = hass

    assert [_serialize_climate(e) for e in added] == snapshot


async def test_sensor_platform_snapshot(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    snapshot: SnapshotAssertion,
) -> None:
    """Snapshot ClimateIpSensor descriptions and values for Samsung 2878."""
    freezer.move_to(_FROZEN_TIME)
    entry, _ = await _build_snapshot_entry(
        hass, _SAMSUNG_2878_CONFIG, _SAMSUNG_2878_SAMPLE_STATE, "snap_samsung_sensor"
    )
    added: list[sensor.ClimateIpSensor] = []
    await sensor.async_setup_entry(hass, entry, added.extend)

    ordered = sorted(added, key=lambda e: e.entity_description.key)
    assert [_serialize_sensor(e) for e in ordered] == snapshot


async def test_switch_platform_snapshot(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    snapshot: SnapshotAssertion,
) -> None:
    """Snapshot SamsungClimateSwitch descriptions and states for Samsung 2878."""
    freezer.move_to(_FROZEN_TIME)
    entry, _ = await _build_snapshot_entry(
        hass, _SAMSUNG_2878_CONFIG, _SAMSUNG_2878_SAMPLE_STATE, "snap_samsung_switch"
    )
    added: list[switch.SamsungClimateSwitch] = []
    await switch.async_setup_entry(hass, entry, added.extend)

    ordered = sorted(added, key=lambda e: e.entity_description.key)
    assert [_serialize_switch(e) for e in ordered] == snapshot


async def test_binary_sensor_platform_snapshot(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    snapshot: SnapshotAssertion,
) -> None:
    """Snapshot ClimateIPConnectivitySensor in online and offline states."""
    freezer.move_to(_FROZEN_TIME)
    entry, coordinator = await _build_snapshot_entry(
        hass, _SAMSUNG_2878_CONFIG, _SAMSUNG_2878_SAMPLE_STATE, "snap_samsung_binary"
    )
    added: list[binary_sensor.ClimateIPConnectivitySensor] = []
    await binary_sensor.async_setup_entry(hass, entry, added.extend)

    online = [_serialize_binary_sensor(e) for e in added]
    coordinator.last_update_success = False
    offline = [_serialize_binary_sensor(e) for e in added]
    assert {"online": online, "offline": offline} == snapshot


async def test_intesisbox_all_platforms_snapshot(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    snapshot: SnapshotAssertion,
) -> None:
    """Snapshot climate, sensor, switch, and binary_sensor for IntesisBox."""
    freezer.move_to(_FROZEN_TIME)
    entry, _ = await _build_snapshot_entry(
        hass, _INTESISBOX_CONFIG, _INTESISBOX_SAMPLE_STATE, "snap_intesisbox"
    )

    climate_entities: list[climate.ClimateIP] = []
    sensor_entities: list[sensor.ClimateIpSensor] = []
    switch_entities: list[switch.SamsungClimateSwitch] = []
    binary_entities: list[binary_sensor.ClimateIPConnectivitySensor] = []

    await climate.async_setup_entry(hass, entry, climate_entities.extend)
    await sensor.async_setup_entry(hass, entry, sensor_entities.extend)
    await switch.async_setup_entry(hass, entry, switch_entities.extend)
    await binary_sensor.async_setup_entry(hass, entry, binary_entities.extend)

    for entity in climate_entities:
        entity.hass = hass

    payload = {
        "climate": [_serialize_climate(e) for e in climate_entities],
        "sensor": [
            _serialize_sensor(e)
            for e in sorted(sensor_entities, key=lambda e: e.entity_description.key)
        ],
        "switch": [
            _serialize_switch(e)
            for e in sorted(switch_entities, key=lambda e: e.entity_description.key)
        ],
        "binary_sensor": [_serialize_binary_sensor(e) for e in binary_entities],
    }
    assert payload == snapshot
