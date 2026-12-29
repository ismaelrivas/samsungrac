# pylint: disable=protected-access,redefined-outer-name,unused-import,reimported,wrong-import-order,missing-function-docstring
"""Tests for the ClimateIP sensor platform and entity."""

from datetime import UTC, datetime
from decimal import Decimal
import json
import math
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
import yaml

from custom_components.climate_ip.coordinator import SamsungClimateCoordinator
from custom_components.climate_ip.entity import SamsungClimateEntity
from custom_components.climate_ip.helpers import parse_entity_category
from custom_components.climate_ip.properties import UniqueIdProperty, create_property
from custom_components.climate_ip.sensor import ClimateIpSensor, async_setup_entry
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntityDescription,
    SensorExtraStoredData,
    SensorStateClass,
)
from homeassistant.const import STATE_UNKNOWN, EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity


class DummyProperty:
    """Helper property class for deterministic attribute access in unit tests."""

    def __init__(
        self,
        prop_id: str = "target_temp",
        is_valid: bool = True,
        name: str | None = None,
        device_class: str | None = None,
        icon: str | None = None,
        unit: str | None = None,
        state_class: str | None = None,
        category: str | None = None,
        value_is_string: bool = False,
        options: list[str] | None = None,
        value: Any = None,
    ) -> None:
        self.id = prop_id
        self._valid = is_valid
        self.name = name
        self.device_class = device_class
        self.icon = icon
        self.unit_of_measurement = unit
        self.state_class = state_class
        self.entity_category = category
        self.value_is_string = value_is_string
        self.options = options
        self.value = value

    def is_valid(self, _state) -> bool:
        return self._valid


@pytest.fixture
def base_sensor_entity() -> ClimateIpSensor:
    """Fixture providing an isolated ClimateIpSensor instance."""
    mock_coord = MagicMock(spec=SamsungClimateCoordinator)
    mock_coord.unique_id = "test_mac_123"
    mock_coord.log_prefix = "[SENSOR_TEST]"
    mock_coord.device_info = {"identifiers": {("climate_ip", "test_mac_123")}}
    mock_coord.controller = MagicMock()
    mock_coord.controller.device_state = {"temp": 22.5}

    prop = DummyProperty(prop_id="target_temp", is_valid=True, value=22.5)

    desc = SensorEntityDescription(
        key="target_temp",
        translation_key="target_temp",
        device_class=None,
        icon="mdi:thermometer",
    )

    with patch.object(ClimateIpSensor, "_sync_data_from_coordinator"):
        sensor = ClimateIpSensor(
            coordinator=mock_coord, description=desc, property_object=prop
        )
    sensor.hass = MagicMock()
    sensor.async_write_ha_state = MagicMock()
    return sensor


# ============================================================
# PHASE 1: Entity Behavior & State Parsing
# ============================================================


def test_sensor_initialization_and_coordinator_updates(
    base_sensor_entity: ClimateIpSensor,
) -> None:
    """Verify entity initialization attributes, initial sync, and valid/invalid coordinator updates."""
    assert base_sensor_entity._attr_has_entity_name is True
    assert base_sensor_entity._attr_native_value is None
    assert base_sensor_entity._last_positive_total is None
    assert base_sensor_entity._attr_unique_id == "test_mac_123_target_temp"
    assert base_sensor_entity.device_info == {
        "identifiers": {("climate_ip", "test_mac_123")}
    }
    assert base_sensor_entity.log_prefix == "[SENSOR_TEST]"
    assert base_sensor_entity.entity_description.key == "target_temp"

    # Unpatched initialization synchronizes initial value from coordinator
    mock_coord = MagicMock(spec=SamsungClimateCoordinator)
    mock_coord.unique_id = "test_mac_123"
    mock_coord.log_prefix = "[SENSOR_TEST]"
    mock_coord.device_info = {"identifiers": {("climate_ip", "test_mac_123")}}
    mock_coord.controller = MagicMock()
    mock_coord.controller.device_state = {}

    prop = DummyProperty(prop_id="temp", is_valid=True, value="21.5")
    desc = SensorEntityDescription(key="temp")

    sensor = ClimateIpSensor(mock_coord, desc, prop)
    assert sensor.native_value == 21.5
    assert isinstance(sensor.native_value, float)

    # Valid coordinator update parses new value and writes HA state
    target_state = {"temp": 25.0}
    mock_coord.controller.device_state = target_state
    mock_prop = MagicMock(spec=DummyProperty)
    mock_prop.id = "temp"
    mock_prop.is_valid.return_value = True
    mock_prop.value_is_string = False
    mock_prop.value = "25.0"
    sensor._property = mock_prop

    with patch.object(sensor, "async_write_ha_state") as mock_write:
        sensor._handle_coordinator_update()
        assert sensor.native_value == 25.0
        assert isinstance(sensor.native_value, float)
        mock_write.assert_called_once()
        mock_prop.is_valid.assert_called_once_with(target_state)

    # Invalid coordinator update resets native value to None and writes state
    sensor._property = DummyProperty(prop_id="temp", is_valid=False)
    sensor._attr_native_value = 25.0

    with (
        patch.object(sensor, "async_write_ha_state") as mock_write,
        patch("custom_components.climate_ip.sensor._LOGGER.debug") as mock_logger_debug,
    ):
        sensor._handle_coordinator_update()
        assert sensor._attr_native_value is None
        mock_write.assert_called_once()
        mock_logger_debug.assert_called_once()


def test_update_state_value_parsing_paths(
    base_sensor_entity: ClimateIpSensor,
) -> None:
    """Verify _update_state parsing across UniqueId, string, None, unknown, error, and float paths."""
    # UniqueIdProperty casts raw value to string without float conversion
    uid_prop = DummyProperty(prop_id="mac", is_valid=True, value=12345)
    uid_prop.__class__ = UniqueIdProperty
    uid_prop._value = 12345
    base_sensor_entity._property = uid_prop

    base_sensor_entity._update_state()
    assert base_sensor_entity.native_value == "12345"
    assert isinstance(base_sensor_entity.native_value, str)

    # value_is_string reads self._property.value directly (avoids operation-name collision)
    base_sensor_entity._property = DummyProperty(
        prop_id="auto_clean",
        is_valid=True,
        device_class="enum",
        value_is_string=True,
        options=["on", "off"],
        value="off",
    )
    base_sensor_entity.entity_description = SensorEntityDescription(
        key="auto_clean",
        device_class=SensorDeviceClass.ENUM,
        options=["on", "off"],
    )
    base_sensor_entity.coordinator.controller.get_property.return_value = "Off"

    base_sensor_entity._update_state()
    assert base_sensor_entity.native_value == "off"
    assert isinstance(base_sensor_entity.native_value, str)
    base_sensor_entity.coordinator.controller.get_property.assert_not_called()

    # None resets native value without calling controller.get_property
    base_sensor_entity._property = DummyProperty(
        prop_id="target_temp", is_valid=True, value=None
    )
    base_sensor_entity._attr_native_value = 10.0
    base_sensor_entity.coordinator.controller.get_property.reset_mock()

    base_sensor_entity._update_state()
    assert base_sensor_entity._attr_native_value is None
    base_sensor_entity.coordinator.controller.get_property.assert_not_called()

    # STATE_UNKNOWN and ValueError/TypeError float conversion failures
    with patch(
        "custom_components.climate_ip.sensor._LOGGER.warning"
    ) as mock_logger_warning:
        base_sensor_entity._property.value = STATE_UNKNOWN
        base_sensor_entity._attr_native_value = 10.0
        base_sensor_entity._update_state()
        assert base_sensor_entity._attr_native_value is None
        mock_logger_warning.assert_not_called()

        base_sensor_entity._property.value_is_string = False

        base_sensor_entity._property.value = "not_a_number"
        base_sensor_entity._attr_native_value = 50.0
        base_sensor_entity._update_state()
        assert base_sensor_entity._attr_native_value is None

        base_sensor_entity._property.value = ["invalid_type"]
        base_sensor_entity._attr_native_value = 50.0
        base_sensor_entity._update_state()
        assert base_sensor_entity._attr_native_value is None
        assert mock_logger_warning.call_count == 2

    # Valid negative float on standard (non-total_increasing) sensor passes through
    base_sensor_entity._property.value = "-3.5"
    base_sensor_entity._property.value_is_string = False
    base_sensor_entity._update_state()
    assert base_sensor_entity._attr_native_value == -3.5
    assert isinstance(base_sensor_entity._attr_native_value, float)


def test_total_increasing_sensor_guards(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify total_increasing sensors reject transient zeros, negatives, and non-finite readings."""
    mock_coord = MagicMock(spec=SamsungClimateCoordinator)
    mock_coord.unique_id = "test_mac_123"
    mock_coord.log_prefix = "[SENSOR_TEST]"
    mock_coord.device_info = {"identifiers": {("climate_ip", "test_mac_123")}}
    mock_coord.controller = MagicMock()
    mock_coord.controller.device_state = {}

    prop = DummyProperty(
        prop_id="used_power",
        is_valid=True,
        device_class="energy",
        unit="kWh",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=0.0,
    )
    desc = SensorEntityDescription(
        key="used_power",
        translation_key="used_power",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement="kWh",
        state_class=SensorStateClass.TOTAL_INCREASING,
    )
    sensor = ClimateIpSensor(mock_coord, desc, prop)
    assert isinstance(sensor, RestoreSensor)

    # Brand-new sensor with no positive history allows legitimate 0.0
    assert sensor.native_value == 0.0
    assert sensor._last_positive_total is None

    # Positive update advances value and high-water mark
    prop.value = "416.2"
    sensor._update_state()
    assert sensor.native_value == 416.2
    assert sensor._last_positive_total == 416.2

    # Transient zero after positive reading is ignored (retains 416.2)
    prop.value = "0.0"
    with caplog.at_level("DEBUG"):
        sensor._update_state()
    assert sensor.native_value == 416.2
    assert sensor._last_positive_total == 416.2
    assert "Ignoring transient zero reading" in caplog.text

    # Negative reading is ignored (retains 416.2)
    caplog.clear()
    prop.value = "-5.0"
    with caplog.at_level("DEBUG"):
        sensor._update_state()
    assert sensor.native_value == 416.2
    assert "Ignoring negative reading" in caplog.text

    # Subsequent larger value updates normally
    prop.value = "416.3"
    sensor._update_state()
    assert sensor.native_value == 416.3
    assert sensor._last_positive_total == 416.3

    # Non-finite values (NaN / +Inf / -Inf) reset to None with warning
    for bad_float in ("nan", math.inf, -math.inf):
        caplog.clear()
        prop.value = bad_float
        with caplog.at_level("WARNING"):
            sensor._update_state()
        assert sensor.native_value is None
        assert "Ignoring non-finite sensor value" in caplog.text


# ============================================================
# PHASE 2: Factory / async_setup_entry & State Restoration
# ============================================================


@pytest.mark.asyncio
@patch("custom_components.climate_ip.sensor.ClimateIpSensor")
@patch("custom_components.climate_ip.sensor.SensorEntityDescription")
@patch("custom_components.climate_ip.sensor.parse_entity_category")
async def test_async_setup_entry_mapping_and_variants(
    mock_parse_category: MagicMock,
    mock_desc_class: MagicMock,
    mock_sensor_class: MagicMock,
) -> None:
    """Verify async_setup_entry mapping, icon fallbacks, single coordinator, and empty cases."""
    hass = MagicMock()
    entry = MagicMock()
    mock_coord = MagicMock()
    mock_coord.log_prefix = "[SETUP]"

    target_state = {"temp": 22}
    mock_coord.controller.device_state = target_state

    prop_full = MagicMock(spec=DummyProperty)
    prop_full.id = "sensor_valid"
    prop_full.is_valid.return_value = True
    prop_full.name = "Custom Name"
    prop_full.entity_category = "diagnostic"
    prop_full.device_class = "temperature"
    prop_full.icon = "mdi:thermometer"
    prop_full.unit_of_measurement = "°C"
    prop_full.state_class = "measurement"
    prop_full.options = ["On", "Off"]

    prop_fallback = DummyProperty(
        prop_id="sensor_fallback", is_valid=True, icon=None, device_class=None
    )
    prop_dc_no_fallback = DummyProperty(
        prop_id="sensor_dc", is_valid=True, icon=None, device_class="temperature"
    )
    prop_icon_only = DummyProperty(
        prop_id="sensor_icon_only",
        is_valid=True,
        icon="mdi:flash",
        device_class=None,
    )
    prop_invalid = DummyProperty(prop_id="invalid_prop", is_valid=False)

    mock_coord.controller.sensors = [
        prop_full,
        prop_fallback,
        prop_dc_no_fallback,
        prop_icon_only,
        prop_invalid,
    ]
    entry.runtime_data = {"dev_1": mock_coord}

    mock_parse_category.side_effect = ["parsed_diagnostic", None, None, None]
    mock_desc_class.side_effect = [
        "desc_full",
        "desc_fallback",
        "desc_dc",
        "desc_icon_only",
    ]
    mock_sensor_class.side_effect = [
        "s_full",
        "s_fallback",
        "s_dc",
        "s_icon_only",
    ]
    async_add_entities = MagicMock()

    await async_setup_entry(hass, entry, async_add_entities)

    prop_full.is_valid.assert_called_once_with(target_state)
    assert mock_parse_category.call_args_list == [
        call("diagnostic"),
        call(None),
        call(None),
        call(None),
    ]
    assert mock_desc_class.call_args_list == [
        call(
            key="sensor_valid",
            translation_key="sensor_valid",
            name="Custom Name",
            device_class="temperature",
            native_unit_of_measurement="°C",
            state_class="measurement",
            entity_category="parsed_diagnostic",
            icon="mdi:thermometer",
            options=["On", "Off"],
        ),
        call(
            key="sensor_fallback",
            translation_key="sensor_fallback",
            name=None,
            device_class=None,
            native_unit_of_measurement=None,
            state_class=None,
            entity_category=None,
            icon="mdi:eye",
            options=None,
        ),
        call(
            key="sensor_dc",
            translation_key="sensor_dc",
            name=None,
            device_class="temperature",
            native_unit_of_measurement=None,
            state_class=None,
            entity_category=None,
            icon=None,
            options=None,
        ),
        call(
            key="sensor_icon_only",
            translation_key="sensor_icon_only",
            name=None,
            device_class=None,
            native_unit_of_measurement=None,
            state_class=None,
            entity_category=None,
            icon="mdi:flash",
            options=None,
        ),
    ]
    assert mock_sensor_class.call_args_list == [
        call(mock_coord, "desc_full", prop_full),
        call(mock_coord, "desc_fallback", prop_fallback),
        call(mock_coord, "desc_dc", prop_dc_no_fallback),
        call(mock_coord, "desc_icon_only", prop_icon_only),
    ]
    async_add_entities.assert_called_once_with(
        ["s_full", "s_fallback", "s_dc", "s_icon_only"]
    )

    # Scenario 2: Single non-dict coordinator unpacks cleanly
    mock_parse_category.reset_mock(side_effect=True)
    mock_desc_class.reset_mock(side_effect=True)
    mock_sensor_class.reset_mock(side_effect=True)
    async_add_entities.reset_mock()

    single_coord = MagicMock()
    single_coord.log_prefix = "[SINGLE]"
    single_prop = DummyProperty(prop_id="temp", is_valid=True)
    single_coord.controller.device_state = {}
    single_coord.controller.sensors = [single_prop]
    entry.runtime_data = single_coord

    mock_parse_category.side_effect = [None]
    mock_desc_class.side_effect = ["desc_single"]
    mock_sensor_class.side_effect = ["sensor_single"]

    await async_setup_entry(hass, entry, async_add_entities)

    mock_sensor_class.assert_called_once_with(single_coord, "desc_single", single_prop)
    async_add_entities.assert_called_once_with(["sensor_single"])

    # Scenario 3: No valid sensors does not invoke async_add_entities
    mock_parse_category.reset_mock(side_effect=True)
    mock_desc_class.reset_mock(side_effect=True)
    mock_sensor_class.reset_mock(side_effect=True)
    async_add_entities.reset_mock()

    empty_coord = MagicMock()
    empty_coord.controller.device_state = {}
    empty_coord.controller.sensors = [DummyProperty(prop_id="invalid", is_valid=False)]
    entry.runtime_data = {"test_mac": empty_coord}

    await async_setup_entry(hass, entry, async_add_entities)

    mock_sensor_class.assert_not_called()
    async_add_entities.assert_not_called()


@pytest.mark.asyncio
async def test_total_increasing_sensor_restore_added_to_hass(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify async_added_to_hass restores positive watermarks and suppresses startup 0.0."""
    mock_coord = MagicMock(spec=SamsungClimateCoordinator)
    mock_coord.unique_id = "test_mac_123"
    mock_coord.log_prefix = "[SENSOR_TEST]"
    mock_coord.device_info = {"identifiers": {("climate_ip", "test_mac_123")}}
    mock_coord.controller = MagicMock()
    mock_coord.controller.device_state = {}

    desc = SensorEntityDescription(
        key="used_power",
        state_class=SensorStateClass.TOTAL_INCREASING,
    )

    # Case 1: Restored value lower than current watermark does not downgrade it; positive native_value preserved
    high_sensor = ClimateIpSensor(
        mock_coord,
        desc,
        DummyProperty(
            prop_id="used_power",
            is_valid=True,
            state_class=SensorStateClass.TOTAL_INCREASING,
            value="500.0",
        ),
    )
    assert high_sensor._last_positive_total == 500.0
    restored_lower = SensorExtraStoredData(
        native_value=100.0, native_unit_of_measurement="kWh"
    )
    with (
        patch.object(RestoreEntity, "async_added_to_hass", new_callable=AsyncMock),
        patch.object(
            high_sensor,
            "async_get_last_sensor_data",
            new_callable=AsyncMock,
            return_value=restored_lower,
        ),
    ):
        await high_sensor.async_added_to_hass()
    assert high_sensor._last_positive_total == 500.0
    assert high_sensor.native_value == 500.0

    # Case 2: Higher restored value updates existing positive watermark via max()
    low_sensor = ClimateIpSensor(
        mock_coord,
        desc,
        DummyProperty(
            prop_id="used_power",
            is_valid=True,
            state_class=SensorStateClass.TOTAL_INCREASING,
            value="100.0",
        ),
    )
    assert low_sensor._last_positive_total == 100.0
    restored_higher = SensorExtraStoredData(
        native_value=416.2, native_unit_of_measurement="kWh"
    )
    with (
        patch.object(RestoreEntity, "async_added_to_hass", new_callable=AsyncMock),
        patch.object(
            low_sensor,
            "async_get_last_sensor_data",
            new_callable=AsyncMock,
            return_value=restored_higher,
        ),
    ):
        await low_sensor.async_added_to_hass()
    assert low_sensor._last_positive_total == 416.2
    assert low_sensor.native_value == 100.0

    # Case 3: Startup 0.0 with None watermark restores Decimal watermark and suppresses 0.0
    prop = DummyProperty(
        prop_id="used_power",
        is_valid=True,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value="0.0",
    )
    sensor = ClimateIpSensor(mock_coord, desc, prop)
    assert sensor.native_value == 0.0
    assert sensor._last_positive_total is None

    restored_dec = SensorExtraStoredData(
        native_value=Decimal("416.2"), native_unit_of_measurement="kWh"
    )
    with (
        patch.object(RestoreEntity, "async_added_to_hass", new_callable=AsyncMock),
        patch.object(
            sensor,
            "async_get_last_sensor_data",
            new_callable=AsyncMock,
            return_value=restored_dec,
        ),
        caplog.at_level("DEBUG"),
    ):
        await sensor.async_added_to_hass()

    assert sensor._last_positive_total == 416.2
    assert sensor.native_value is None
    assert "Suppressing startup zero reading" in caplog.text

    # Case 4: Non-total_increasing sensors skip restoration
    meas_desc = SensorEntityDescription(
        key="temp", state_class=SensorStateClass.MEASUREMENT
    )
    meas_sensor = ClimateIpSensor(mock_coord, meas_desc, DummyProperty(value="0.0"))
    with (
        patch.object(RestoreEntity, "async_added_to_hass", new_callable=AsyncMock),
        patch.object(
            meas_sensor, "async_get_last_sensor_data", new_callable=AsyncMock
        ) as mock_last,
    ):
        await meas_sensor.async_added_to_hass()
    mock_last.assert_not_awaited()

    # Case 5: Invalid/non-positive/bool/None/NaN/Inf restored data are safely ignored
    for bad_data in (
        None,
        SensorExtraStoredData(native_value=None, native_unit_of_measurement="kWh"),
        SensorExtraStoredData(native_value=True, native_unit_of_measurement="kWh"),  # type: ignore[arg-type]
        SensorExtraStoredData(native_value="bad_num", native_unit_of_measurement="kWh"),
        SensorExtraStoredData(native_value=0.0, native_unit_of_measurement="kWh"),
        SensorExtraStoredData(native_value=-10.0, native_unit_of_measurement="kWh"),
        SensorExtraStoredData(native_value=math.nan, native_unit_of_measurement="kWh"),
        SensorExtraStoredData(native_value=math.inf, native_unit_of_measurement="kWh"),
    ):
        fresh = ClimateIpSensor(mock_coord, desc, DummyProperty(value="0.0"))
        with (
            patch.object(RestoreEntity, "async_added_to_hass", new_callable=AsyncMock),
            patch.object(
                fresh,
                "async_get_last_sensor_data",
                new_callable=AsyncMock,
                return_value=bad_data,
            ),
        ):
            await fresh.async_added_to_hass()
        assert fresh._last_positive_total is None
        assert fresh.native_value == 0.0


def test_samsung_climate_base_entity_properties() -> None:
    """Verify base SamsungClimateEntity attributes delegation."""
    mock_coord = MagicMock(spec=SamsungClimateCoordinator)
    mock_coord.log_prefix = "[BASE_TEST]"
    mock_coord.device_info = {"identifiers": {("climate_ip", "123")}}

    base_ent = SamsungClimateEntity(mock_coord)
    assert base_ent.has_entity_name is True
    assert base_ent.log_prefix == "[BASE_TEST]"
    assert base_ent.device_info == {"identifiers": {("climate_ip", "123")}}


@pytest.mark.parametrize(
    ("yaml_file", "section", "entity_key", "expected_raw", "expected_category"),
    [
        (
            "intesisbox.yaml",
            "sensors",
            "error_status",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        (
            "intesisbox.yaml",
            "sensors",
            "error_code",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        ("intesisbox.yaml", "sensors", "vane_horizontal", None, None),
        (
            "mim-h03_heatpump.yaml",
            "operations",
            "beep",
            "config",
            EntityCategory.CONFIG,
        ),
        (
            "samsung_2878.yaml",
            "sensors",
            "used_time",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        (
            "samsung_2878.yaml",
            "sensors",
            "filter_use_time",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        (
            "samsung_2878.yaml",
            "sensors",
            "filter_life",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        (
            "samsung_2878.yaml",
            "sensors",
            "device_clock",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        (
            "samsung_2878.yaml",
            "sensors",
            "wifi_connection_status",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        (
            "samsung_2878.yaml",
            "sensors",
            "internet_connection_status",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        (
            "samsung_2878.yaml",
            "sensors",
            "split_version",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        (
            "samsung_2878.yaml",
            "sensors",
            "external_unit_version",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        (
            "samsung_2878.yaml",
            "sensors",
            "error_code",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        ("samsung_2878.yaml", "sensors", "outdoor_temperature", None, None),
        ("samsung_2878.yaml", "sensors", "humidity", None, None),
        ("samsung_2878.yaml", "sensors", "used_power", None, None),
        ("samsung_2878.yaml", "sensors", "sleep_timer", None, None),
        ("samsung_2878.yaml", "sensors", "auto_clean", None, None),
        ("samsung_2878.yaml", "sensors", "purify", None, None),
        (
            "samsung_2878.yaml",
            "switches",
            "beep",
            "config",
            EntityCategory.CONFIG,
        ),
        ("samsung_2878.yaml", "switches", "auto_clean", None, None),
        ("samsung_2878.yaml", "switches", "purify", None, None),
        ("samsung_2878.yaml", "switches", "light", None, None),
        ("samsung_2878.yaml", "switches", "sterilize", None, None),
        ("samsung_2878.yaml", "switches", "smart_on", None, None),
        ("samsung_2878.yaml", "switches", "weather", None, None),
        ("samsung_smartthings_hvac.yaml", "sensors", "power_meter", None, None),
        ("samsung_smartthings_hvac.yaml", "sensors", "energy_meter", None, None),
        (
            "samsungrac.yaml",
            "sensors",
            "filter_clean_alarm",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        (
            "samsungrac.yaml",
            "sensors",
            "filter_time",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        (
            "samsungrac.yaml",
            "sensors",
            "filter_alarm_time",
            "diagnostic",
            EntityCategory.DIAGNOSTIC,
        ),
        ("samsungrac.yaml", "sensors", "outdoor_temperature", None, None),
        ("samsungrac.yaml", "sensors", "auto_clean", None, None),
        ("samsungrac.yaml", "sensors", "purify", None, None),
        (
            "samsungrac.yaml",
            "switches",
            "beep",
            "config",
            EntityCategory.CONFIG,
        ),
        ("samsungrac.yaml", "switches", "auto_clean", None, None),
        ("samsungrac.yaml", "switches", "purify", None, None),
    ],
)
def test_yaml_profiles_entity_category(
    yaml_file: str,
    section: str,
    entity_key: str,
    expected_raw: str | None,
    expected_category: EntityCategory | None,
) -> None:
    """Verify entity_category declarations across device YAML profiles."""
    yaml_path = Path(__file__).resolve().parent.parent / yaml_file
    data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    entity_def = data["device"][section][entity_key]
    raw_category = entity_def.get("entity_category")

    assert raw_category == expected_raw

    connection_base = MagicMock()
    controller = MagicMock()
    controller.hass = None
    prop = create_property(entity_key, entity_def, connection_base, controller)

    assert prop is not None
    assert prop.entity_category == expected_raw
    assert parse_entity_category(prop.entity_category) is expected_category


def test_yaml_profiles_sensor_device_classes_valid() -> None:
    """Verify all YAML sensor device_class and enum options values are valid for HA."""
    base_dir = Path(__file__).resolve().parent.parent
    connection_base = MagicMock()
    controller = MagicMock()
    controller.hass = None

    yaml_files = (
        "intesisbox.yaml",
        "mim-h03_heatpump.yaml",
        "samsung_2878.yaml",
        "samsung_smartthings_dhw.yaml",
        "samsung_smartthings_hvac.yaml",
        "samsungrac.yaml",
    )

    for yaml_file in yaml_files:
        data = yaml.safe_load((base_dir / yaml_file).read_text(encoding="utf-8"))
        sensors = data.get("device", {}).get("sensors") or {}
        for sensor_key, sensor_def in sensors.items():
            assert sensor_def.get("type") != "switch", (
                f"{yaml_file}:{sensor_key} uses type 'switch' under sensors; "
                "switches must be defined under device.switches"
            )
            prop = create_property(sensor_key, sensor_def, connection_base, controller)
            assert prop is not None, f"{yaml_file}:{sensor_key} failed create_property"

            if prop.device_class is not None:
                parsed_dc = SensorDeviceClass(prop.device_class)
                if parsed_dc == SensorDeviceClass.ENUM:
                    assert isinstance(prop.options, list) and prop.options, (
                        f"{yaml_file}:{sensor_key} enum sensor missing options"
                    )
                    assert all(opt == opt.lower() for opt in prop.options), (
                        f"{yaml_file}:{sensor_key} enum options must be lowercase: {prop.options}"
                    )

            if yaml_file == "samsungrac.yaml" and sensor_key == "filter_clean_alarm":
                assert prop.device_class == "enum"
                assert prop.options == ["on", "off"]


def test_yaml_sensor_templates_enum_casing_and_rounding() -> None:
    """Verify YAML status_template rendering for lowercase enum sensors and round() precedence."""
    base_dir = Path(__file__).resolve().parent.parent
    connection_base = MagicMock()
    controller = MagicMock()
    controller.hass = MagicMock(data={})

    yaml_2878 = yaml.safe_load(
        (base_dir / "samsung_2878.yaml").read_text(encoding="utf-8")
    )
    sensors_2878 = yaml_2878["device"]["sensors"]

    auto_clean_prop = create_property(
        "auto_clean", sensors_2878["auto_clean"], connection_base, controller
    )
    assert auto_clean_prop is not None
    assert auto_clean_prop.options == ["on", "off"]
    assert (
        auto_clean_prop.calculate_value_from_state({"AC_ADD_AUTOCLEAN": "Off"}) == "off"
    )
    assert (
        auto_clean_prop.calculate_value_from_state({"AC_ADD_AUTOCLEAN": "On"}) == "on"
    )

    purify_prop = create_property(
        "purify", sensors_2878["purify"], connection_base, controller
    )
    assert purify_prop is not None
    assert purify_prop.options == ["on", "off"]
    assert purify_prop.calculate_value_from_state({"AC_ADD_SPI": "Off"}) == "off"
    assert purify_prop.calculate_value_from_state({"AC_ADD_SPI": "On"}) == "on"

    used_time_prop = create_property(
        "used_time", sensors_2878["used_time"], connection_base, controller
    )
    assert used_time_prop is not None
    used_time_raw = used_time_prop.calculate_value_from_state(
        {"AC_ADD2_USEDTIME": 21940}
    )
    assert str(used_time_raw) == "2194.0"
    used_time_prop.value = used_time_raw
    assert used_time_prop.value == 2194.0
    used_time_tenths = used_time_prop.calculate_value_from_state(
        {"AC_ADD2_USEDTIME": 21965}
    )
    assert str(used_time_tenths) == "2196.5"

    filter_use_prop = create_property(
        "filter_use_time", sensors_2878["filter_use_time"], connection_base, controller
    )
    assert filter_use_prop is not None
    filter_raw_1 = filter_use_prop.calculate_value_from_state(
        {"AC_ADD2_FILTER_USE_TIME": 123}
    )
    assert str(filter_raw_1) == "12.3"
    filter_raw_2 = filter_use_prop.calculate_value_from_state(
        {"AC_ADD2_FILTER_USE_TIME": 123.45}
    )
    assert str(filter_raw_2) == "12.3"

    yaml_rac = yaml.safe_load(
        (base_dir / "samsungrac.yaml").read_text(encoding="utf-8")
    )
    filter_alarm_prop = create_property(
        "filter_clean_alarm",
        yaml_rac["device"]["sensors"]["filter_clean_alarm"],
        connection_base,
        controller,
    )
    assert filter_alarm_prop is not None
    assert filter_alarm_prop.options == ["on", "off"]
    assert (
        filter_alarm_prop.calculate_value_from_state(
            {"Mode": {"options": ["FilterCleanAlarm_0"]}}
        )
        == "off"
    )
    assert (
        filter_alarm_prop.calculate_value_from_state(
            {"Mode": {"options": ["FilterCleanAlarm_1"]}}
        )
        == "on"
    )


@pytest.mark.asyncio
async def test_yaml_2878_boot_frame_placeholder_protection() -> None:
    """Verify samsung_2878.yaml returns None (keeping prior values) for unsynced boot-frame zeros."""
    base_dir = Path(__file__).resolve().parent.parent
    yaml_2878 = yaml.safe_load(
        (base_dir / "samsung_2878.yaml").read_text(encoding="utf-8")
    )
    dev_cfg = yaml_2878["device"]
    sensors_2878 = dev_cfg["sensors"]
    attrs_2878 = dev_cfg["attributes"]

    connection_base = MagicMock()
    controller = MagicMock()
    controller.hass = MagicMock(data={})
    controller.hass.config.legacy_templates = False

    props = {
        "attr_used_power": create_property(
            "used_power", attrs_2878["used_power"], connection_base, controller
        ),
        "used_power": create_property(
            "used_power", sensors_2878["used_power"], connection_base, controller
        ),
        "used_time": create_property(
            "used_time", sensors_2878["used_time"], connection_base, controller
        ),
        "filter_use_time": create_property(
            "filter_use_time",
            sensors_2878["filter_use_time"],
            connection_base,
            controller,
        ),
        "split_version": create_property(
            "split_version", sensors_2878["split_version"], connection_base, controller
        ),
        "external_unit_version": create_property(
            "external_unit_version",
            sensors_2878["external_unit_version"],
            connection_base,
            controller,
        ),
    }
    assert all(p is not None for p in props.values())

    # 1. Normal synced frame populates real values
    synced_state = {
        "AC_ADD2_USEDPOWER": "4162",
        "AC_ADD2_USEDTIME": "21940",
        "AC_ADD2_FILTER_USE_TIME": "1250",
        "AC_ADD2_PANEL_VERSION": "131114",
        "AC_ADD2_OUT_VERSION": "1246985",
    }
    controller.pure_device_state = synced_state
    controller.device_state = synced_state
    for prop in props.values():
        assert prop is not None
        assert prop.is_valid(synced_state) is True
        await prop.async_update_state(synced_state)

    assert props["attr_used_power"].value == 416.2  # type: ignore[union-attr]
    assert props["used_power"].value == 416.2  # type: ignore[union-attr]
    assert props["used_time"].value == 2194.0  # type: ignore[union-attr]
    assert props["filter_use_time"].value == 125.0  # type: ignore[union-attr]
    assert str(props["split_version"].value) == "131114"  # type: ignore[union-attr]
    assert str(props["external_unit_version"].value) == "1246985"  # type: ignore[union-attr]

    # 2. Unsynced Wi-Fi boot frame (0 / 000000): remains valid, evaluates to None, keeps prior values
    boot_state = {
        "AC_ADD2_USEDPOWER": "0",
        "AC_ADD2_USEDTIME": "0",
        "AC_ADD2_FILTER_USE_TIME": "0",
        "AC_ADD2_PANEL_VERSION": "000000",
        "AC_ADD2_OUT_VERSION": "0",
    }
    controller.pure_device_state = boot_state
    controller.device_state = boot_state
    for key, prop in props.items():
        assert prop is not None
        assert prop.is_valid(boot_state) is True, f"{key} must stay valid on boot"
        assert prop.calculate_value_from_state(boot_state) is None, (
            f"{key} should render None on boot"
        )
        await prop.async_update_state(boot_state)

    assert props["attr_used_power"].value == 416.2  # type: ignore[union-attr]
    assert props["used_power"].value == 416.2  # type: ignore[union-attr]
    assert props["used_time"].value == 2194.0  # type: ignore[union-attr]
    assert props["filter_use_time"].value == 125.0  # type: ignore[union-attr]
    assert str(props["split_version"].value) == "131114"  # type: ignore[union-attr]
    assert str(props["external_unit_version"].value) == "1246985"  # type: ignore[union-attr]

    # 3. Legitimate zero (e.g. filter reset / brand-new unit) with real panel/out versions passes through
    legit_zero_state = {
        "AC_ADD2_USEDPOWER": "0",
        "AC_ADD2_USEDTIME": "0",
        "AC_ADD2_FILTER_USE_TIME": "0",
        "AC_ADD2_PANEL_VERSION": "131114",
        "AC_ADD2_OUT_VERSION": "1246985",
    }
    assert props["filter_use_time"].calculate_value_from_state(legit_zero_state) == 0.0  # type: ignore[union-attr]
    assert props["used_power"].calculate_value_from_state(legit_zero_state) == 0.0  # type: ignore[union-attr]
    assert props["used_time"].calculate_value_from_state(legit_zero_state) == 0.0  # type: ignore[union-attr]


def test_yaml_2878_step0_protocol_fixes() -> None:
    """Verify samsung_2878.yaml fixes for used_time, filter_use_time sentinel, and dual sleep_timer."""
    base_dir = Path(__file__).resolve().parent.parent
    yaml_2878 = yaml.safe_load(
        (base_dir / "samsung_2878.yaml").read_text(encoding="utf-8")
    )
    dev_cfg = yaml_2878["device"]
    sensors_2878 = dev_cfg["sensors"]
    attrs_2878 = dev_cfg["attributes"]

    connection_base = MagicMock()
    controller = MagicMock()
    controller.hass = MagicMock(data={})
    controller.hass.config.legacy_templates = False

    used_time_prop = create_property(
        "used_time", sensors_2878["used_time"], connection_base, controller
    )
    filter_prop = create_property(
        "filter_use_time",
        sensors_2878["filter_use_time"],
        connection_base,
        controller,
    )
    sleep_sensor_prop = create_property(
        "sleep_timer", sensors_2878["sleep_timer"], connection_base, controller
    )
    sleep_attr_prop = create_property(
        "sleep_timer", attrs_2878["sleep_timer"], connection_base, controller
    )
    assert used_time_prop is not None
    assert filter_prop is not None
    assert sleep_sensor_prop is not None
    assert sleep_attr_prop is not None

    # 1. AC_ADD2_USEDTIME: tenths of an hour, rejecting negative/non-numeric/missing
    assert used_time_prop.is_valid({"AC_ADD2_USEDTIME": "21940"}) is True
    assert (
        used_time_prop.calculate_value_from_state({"AC_ADD2_USEDTIME": "21940"})
        == 2194.0
    )
    assert (
        used_time_prop.calculate_value_from_state({"AC_ADD2_USEDTIME": "21965"})
        == 2196.5
    )
    assert used_time_prop.is_valid({"AC_ADD2_USEDTIME": "-1"}) is False
    assert used_time_prop.calculate_value_from_state({"AC_ADD2_USEDTIME": "-1"}) is None
    assert used_time_prop.is_valid({"AC_ADD2_USEDTIME": "NULL"}) is False
    assert (
        used_time_prop.calculate_value_from_state({"AC_ADD2_USEDTIME": "NULL"}) is None
    )
    assert used_time_prop.is_valid({}) is False
    assert used_time_prop.calculate_value_from_state({}) is None

    # 2. AC_ADD2_FILTER_USE_TIME: tenths of an hour, filtering 10000 sentinel and negatives
    assert filter_prop.is_valid({"AC_ADD2_FILTER_USE_TIME": "123"}) is True
    assert (
        filter_prop.calculate_value_from_state({"AC_ADD2_FILTER_USE_TIME": "123"})
        == 12.3
    )
    assert filter_prop.is_valid({"AC_ADD2_FILTER_USE_TIME": "9999"}) is True
    assert (
        filter_prop.calculate_value_from_state({"AC_ADD2_FILTER_USE_TIME": "9999"})
        == 999.9
    )
    assert filter_prop.is_valid({"AC_ADD2_FILTER_USE_TIME": "10000"}) is False
    assert (
        filter_prop.calculate_value_from_state({"AC_ADD2_FILTER_USE_TIME": "10000"})
        is None
    )
    assert filter_prop.is_valid({"AC_ADD2_FILTER_USE_TIME": "10001"}) is False
    assert (
        filter_prop.calculate_value_from_state({"AC_ADD2_FILTER_USE_TIME": "10001"})
        is None
    )
    assert filter_prop.is_valid({"AC_ADD2_FILTER_USE_TIME": "-1"}) is False
    assert (
        filter_prop.calculate_value_from_state({"AC_ADD2_FILTER_USE_TIME": "-1"})
        is None
    )
    zero_filter_state = {
        "AC_ADD2_FILTER_USE_TIME": "0",
        "AC_ADD2_PANEL_VERSION": "131114",
        "AC_ADD2_OUT_VERSION": "1246985",
    }
    assert filter_prop.is_valid(zero_filter_state) is True
    assert filter_prop.calculate_value_from_state(zero_filter_state) == 0.0

    # 3. AC_FUN_SLEEP: DPLUG-1.6 (half-hours), DRC-1.00 (minutes, Issue #29), fallback & invalid
    for prop in (sleep_sensor_prop, sleep_attr_prop):
        # DPLUG-1.6 half-hours
        assert (
            prop.calculate_value_from_state(
                {"_protocol_version": "DPLUG-1.6", "AC_FUN_SLEEP": "0"}
            )
            == 0.0
        )
        assert (
            prop.calculate_value_from_state(
                {"_protocol_version": "DPLUG-1.6", "AC_FUN_SLEEP": "1"}
            )
            == 0.5
        )
        assert (
            prop.calculate_value_from_state(
                {"_protocol_version": "DPLUG-1.6", "AC_FUN_SLEEP": "2"}
            )
            == 1.0
        )
        assert (
            prop.calculate_value_from_state(
                {"_protocol_version": "DPLUG-1.6", "AC_FUN_SLEEP": "24"}
            )
            == 12.0
        )

        # DRC-1.00 minutes (samsung_ac_dplug Issue #29)
        assert (
            prop.calculate_value_from_state(
                {"_protocol_version": "DRC-1.00", "AC_FUN_SLEEP": "0"}
            )
            == 0.0
        )
        assert (
            prop.calculate_value_from_state(
                {"_protocol_version": "DRC-1.00", "AC_FUN_SLEEP": "30"}
            )
            == 0.5
        )
        assert (
            prop.calculate_value_from_state(
                {"_protocol_version": "DRC-1.00", "AC_FUN_SLEEP": "15"}
            )
            == 0.25
        )
        assert (
            prop.calculate_value_from_state(
                {"_protocol_version": "DRC-1.00", "AC_FUN_SLEEP": "60"}
            )
            == 1.0
        )
        assert (
            prop.calculate_value_from_state(
                {"_protocol_version": "DRC-1.00", "AC_FUN_SLEEP": "90"}
            )
            == 1.5
        )
        assert (
            prop.calculate_value_from_state(
                {"_protocol_version": "DRC-1.00", "AC_FUN_SLEEP": "1440"}
            )
            == 24.0
        )

        # Absent _protocol_version: half-hours for < 30, minutes fallback for >= 30
        assert prop.calculate_value_from_state({"AC_FUN_SLEEP": "2"}) == 1.0
        assert prop.calculate_value_from_state({"AC_FUN_SLEEP": "30"}) == 0.5
        assert prop.calculate_value_from_state({"AC_FUN_SLEEP": "60"}) == 1.0

        # Negative / non-numeric
        assert prop.calculate_value_from_state({"AC_FUN_SLEEP": "-1"}) is None
        assert prop.calculate_value_from_state({"AC_FUN_SLEEP": "NULL"}) is None

    assert sleep_sensor_prop.is_valid({"AC_FUN_SLEEP": "2"}) is True
    assert sleep_sensor_prop.is_valid({"AC_FUN_SLEEP": "-1"}) is False
    assert sleep_sensor_prop.is_valid({"AC_FUN_SLEEP": "NULL"}) is False


def test_sensor_timestamp_device_class_parsing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify ClimateIpSensor parses TIMESTAMP values into UTC-aware datetimes."""
    coord = MagicMock(spec=SamsungClimateCoordinator)
    coord.unique_id = "test_mac_123"
    coord.log_prefix = "[SENSOR_TEST]"
    coord.device_info = {"identifiers": {("climate_ip", "test_mac_123")}}

    def _make_ts_sensor(val: Any) -> ClimateIpSensor:
        prop = DummyProperty(
            prop_id="device_clock", value=val, device_class="timestamp"
        )
        desc = SensorEntityDescription(
            key="device_clock",
            translation_key="device_clock",
            device_class=SensorDeviceClass.TIMESTAMP,
            entity_category=EntityCategory.DIAGNOSTIC,
        )
        return ClimateIpSensor(coord, desc, prop)  # type: ignore[arg-type]

    # 1. Aware ISO string
    s1 = _make_ts_sensor("2026-12-14T11:22:39+00:00")
    assert s1.native_value == datetime(2026, 12, 14, 11, 22, 39, tzinfo=UTC)

    # 2. Naive ISO string gets UTC attached
    s2 = _make_ts_sensor("2026-12-14T11:22:39")
    assert s2.native_value == datetime(2026, 12, 14, 11, 22, 39, tzinfo=UTC)

    # 3. Aware datetime preserved; naive datetime gets UTC attached
    aware_dt = datetime(2026, 12, 14, 11, 22, 39, tzinfo=UTC)
    naive_dt = datetime(2026, 12, 14, 11, 22, 39)
    assert _make_ts_sensor(aware_dt).native_value == aware_dt
    assert _make_ts_sensor(naive_dt).native_value == aware_dt

    # 4. Unparseable timestamp logs warning and sets None
    caplog.clear()
    with caplog.at_level("WARNING"):
        s_bad = _make_ts_sensor("not-a-timestamp")
    assert s_bad.native_value is None
    assert "Could not parse timestamp sensor value" in caplog.text


def test_yaml_2878_phase1_optioncode_clock_filter_life_and_outdoor_temp() -> None:
    """Verify AC_ADD2_OPTIONCODE gating, DlightCool, filter_life, device_clock, and outdoor_temp."""
    base_dir = Path(__file__).resolve().parent.parent
    yaml_2878 = yaml.safe_load(
        (base_dir / "samsung_2878.yaml").read_text(encoding="utf-8")
    )
    dev_cfg = yaml_2878["device"]
    sensors_2878 = dev_cfg["sensors"]
    switches_2878 = dev_cfg["switches"]
    ops_2878 = dev_cfg["operations"]
    attrs_2878 = dev_cfg["attributes"]

    connection_base = MagicMock()
    controller = MagicMock()
    controller.hass = MagicMock(data={})
    controller.hass.config.legacy_templates = False

    purify_sw = create_property(
        "purify", switches_2878["purify"], connection_base, controller
    )
    purify_sensor = create_property(
        "purify", sensors_2878["purify"], connection_base, controller
    )
    hvac_op = create_property("hvac", ops_2878["hvac"], connection_base, controller)
    preset_op = create_property(
        "preset", ops_2878["preset"], connection_base, controller
    )
    special_op = create_property(
        "special", ops_2878["special"], connection_base, controller
    )
    swing_op = create_property("swing", ops_2878["swing"], connection_base, controller)
    used_power_attr = create_property(
        "used_power", attrs_2878["used_power"], connection_base, controller
    )
    used_power_sensor = create_property(
        "used_power", sensors_2878["used_power"], connection_base, controller
    )
    filter_life_prop = create_property(
        "filter_life", sensors_2878["filter_life"], connection_base, controller
    )
    device_clock_prop = create_property(
        "device_clock", sensors_2878["device_clock"], connection_base, controller
    )
    outdoor_prop = create_property(
        "outdoor_temperature",
        sensors_2878["outdoor_temperature"],
        connection_base,
        controller,
    )
    assert all(
        p is not None
        for p in (
            purify_sw,
            purify_sensor,
            hvac_op,
            preset_op,
            special_op,
            swing_op,
            used_power_attr,
            used_power_sensor,
            filter_life_prop,
            device_clock_prop,
            outdoor_prop,
        )
    )
    assert purify_sw is not None
    assert purify_sensor is not None
    assert hvac_op is not None
    assert preset_op is not None
    assert special_op is not None
    assert swing_op is not None
    assert used_power_attr is not None
    assert used_power_sensor is not None
    assert filter_life_prop is not None
    assert device_clock_prop is not None
    assert outdoor_prop is not None

    # 1. Real BC8CCD5B54F6 option code (53432 = 8+16+32+128+4096+16384+32768)
    real_state = {
        "AC_ADD2_OPTIONCODE": "53432",
        "AC_ADD_SPI": "Off",
        "AC_ADD2_USEDPOWER": "4165",
    }
    assert purify_sw.is_valid(real_state) is False
    assert purify_sensor.is_valid(real_state) is False
    assert hvac_op.is_value_valid("heat", real_state) is True
    assert swing_op.is_value_valid("horizontal", real_state) is False
    assert swing_op.is_value_valid("both", real_state) is False
    assert swing_op.is_value_valid("vertical", real_state) is True
    assert swing_op.is_value_valid("off", real_state) is True
    for mode_key in ("Quiet", "smart", "comfort", "boost"):
        assert preset_op.is_value_valid(mode_key, real_state) is True
    assert preset_op.is_value_valid("dlight_cool", real_state) is False
    for mode_key in ("Quiet", "Smart", "comfort", "boost", "wind1", "wind2", "wind3"):
        assert special_op.is_value_valid(mode_key, real_state) is True
    assert special_op.is_value_valid("dlight_cool", real_state) is False
    assert used_power_attr.is_valid(real_state) is True
    assert used_power_sensor.is_valid(real_state) is True

    # 2. Full feature code (65535 - 64 = 65471 -> all bits set except COOL_ONLY)
    full_state = {
        "AC_ADD2_OPTIONCODE": "65471",
        "AC_ADD_SPI": "Off",
        "AC_ADD2_USEDPOWER": "10",
    }
    assert purify_sw.is_valid(full_state) is True
    assert purify_sensor.is_valid(full_state) is True
    assert hvac_op.is_value_valid("heat", full_state) is True
    assert swing_op.is_value_valid("horizontal", full_state) is True
    assert swing_op.is_value_valid("both", full_state) is True
    assert preset_op.is_value_valid("dlight_cool", full_state) is True
    assert special_op.is_value_valid("dlight_cool", full_state) is True
    assert used_power_attr.is_valid(full_state) is True
    assert used_power_sensor.is_valid(full_state) is True

    # 3. Cool-only minimal unit (64 = COOL_ONLY only)
    cool_only_state = {
        "AC_ADD2_OPTIONCODE": "64",
        "AC_ADD_SPI": "Off",
        "AC_ADD2_USEDPOWER": "0",
    }
    assert purify_sw.is_valid(cool_only_state) is False
    assert purify_sensor.is_valid(cool_only_state) is False
    assert hvac_op.is_value_valid("heat", cool_only_state) is False
    assert swing_op.is_value_valid("horizontal", cool_only_state) is False
    assert swing_op.is_value_valid("both", cool_only_state) is False
    for mode_key in ("Quiet", "smart", "comfort", "boost", "dlight_cool"):
        assert preset_op.is_value_valid(mode_key, cool_only_state) is False
    for mode_key in (
        "Quiet",
        "Smart",
        "comfort",
        "boost",
        "wind1",
        "wind2",
        "wind3",
        "dlight_cool",
    ):
        assert special_op.is_value_valid(mode_key, cool_only_state) is False
    assert used_power_attr.is_valid(cool_only_state) is False
    assert used_power_sensor.is_valid(cool_only_state) is False

    # 4. Missing / non-numeric AC_ADD2_OPTIONCODE (DRC-1.00 permissive fallback)
    for drc_state in (
        {"AC_ADD_SPI": "Off", "AC_ADD2_USEDPOWER": "10"},
        {"AC_ADD2_OPTIONCODE": "NULL", "AC_ADD_SPI": "Off", "AC_ADD2_USEDPOWER": "10"},
    ):
        assert purify_sw.is_valid(drc_state) is True
        assert purify_sensor.is_valid(drc_state) is True
        assert hvac_op.is_value_valid("heat", drc_state) is True
        assert swing_op.is_value_valid("horizontal", drc_state) is True
        assert swing_op.is_value_valid("both", drc_state) is True
        for mode_key in ("Quiet", "smart", "comfort", "boost"):
            assert preset_op.is_value_valid(mode_key, drc_state) is True
        for mode_key in (
            "Quiet",
            "Smart",
            "comfort",
            "boost",
            "wind1",
            "wind2",
            "wind3",
        ):
            assert special_op.is_value_valid(mode_key, drc_state) is True
        assert preset_op.is_value_valid("dlight_cool", drc_state) is False
        assert used_power_attr.is_valid(drc_state) is True
        assert used_power_sensor.is_valid(drc_state) is True

    assert (
        preset_op.is_value_valid("dlight_cool", {"AC_FUN_COMODE": "DlightCool"}) is True
    )

    # 5. filter_life (%)
    assert (
        filter_life_prop.calculate_value_from_state(
            {"AC_ADD2_FILTER_USE_TIME": "1250", "AC_ADD2_FILTERTIME": "500"}
        )
        == 75
    )
    assert (
        filter_life_prop.calculate_value_from_state(
            {
                "AC_ADD2_FILTER_USE_TIME": "0",
                "AC_ADD2_FILTERTIME": "500",
                "AC_ADD2_PANEL_VERSION": "131114",
                "AC_ADD2_OUT_VERSION": "1246985",
            }
        )
        == 100
    )
    assert (
        filter_life_prop.calculate_value_from_state(
            {"AC_ADD2_FILTER_USE_TIME": "5000", "AC_ADD2_FILTERTIME": "500"}
        )
        == 0
    )
    for bad_filter_state in (
        {"AC_ADD2_FILTER_USE_TIME": "10000", "AC_ADD2_FILTERTIME": "500"},
        {"AC_ADD2_FILTER_USE_TIME": "5010", "AC_ADD2_FILTERTIME": "500"},
        {"AC_ADD2_FILTER_USE_TIME": "1250"},
    ):
        assert filter_life_prop.is_valid(bad_filter_state) is False
        assert filter_life_prop.calculate_value_from_state(bad_filter_state) is None

    boot_filter_state = {
        "AC_ADD2_FILTER_USE_TIME": "0",
        "AC_ADD2_FILTERTIME": "500",
        "AC_ADD2_PANEL_VERSION": "000000",
    }
    assert filter_life_prop.is_valid(boot_filter_state) is True
    assert filter_life_prop.calculate_value_from_state(boot_filter_state) is None

    # 6. device_clock
    clk_state = {"_device_clock": "2026-12-14T11:22:39+00:00"}
    assert device_clock_prop.is_valid(clk_state) is True
    assert (
        device_clock_prop.calculate_value_from_state(clk_state)
        == "2026-12-14T11:22:39+00:00"
    )
    assert device_clock_prop.is_valid({}) is False
    assert device_clock_prop.is_valid({"_device_clock": ""}) is False

    # 7. outdoor_temperature multi-format decoding
    assert outdoor_prop.calculate_value_from_state({"AC_OUTDOOR_TEMP": "65"}) == 10
    assert outdoor_prop.calculate_value_from_state({"AC_OUTDOOR_TEMP": "52"}) == -3
    assert (
        outdoor_prop.calculate_value_from_state(
            {"AC_OUTDOOR_TEMP": "68", "AC_ADD2_OPTIONCODE": "4"}
        )
        == 20.0
    )
    assert outdoor_prop.calculate_value_from_state({"AC_OUTDOOR_TEMP": "200"}) == 22.2
    assert (
        outdoor_prop.calculate_value_from_state(
            {
                "AC_OUTDOOR_TEMP": "77",
                "AC_ADD2_OPTIONCODE": "53432",
                "_outdoor_temp_format": "fahrenheit",
            }
        )
        == 25.0
    )
    assert (
        outdoor_prop.calculate_value_from_state(
            {
                "AC_OUTDOOR_TEMP": "52",
                "AC_ADD2_OPTIONCODE": "4",
                "_outdoor_temp_format": "celsius_offset",
            }
        )
        == -3
    )
    assert outdoor_prop.calculate_value_from_state({"AC_OUTDOOR_TEMP": "NULL"}) is None
    assert outdoor_prop.calculate_value_from_state({}) is None


async def test_yaml_2878_optioncode_extended_capabilities() -> None:
    """Verify Points 1-5: FAHRENHEIT auto-bounds, COOL_ONLY Auto/warm fallback, Smart mode-aware, humidity sensor, wind gating."""
    from homeassistant.const import UnitOfTemperature

    base_dir = Path(__file__).resolve().parent.parent
    yaml_2878 = yaml.safe_load(
        (base_dir / "samsung_2878.yaml").read_text(encoding="utf-8")
    )
    dev_cfg = yaml_2878["device"]
    ops_2878 = dev_cfg["operations"]
    attrs_2878 = dev_cfg["attributes"]
    sensors_2878 = dev_cfg["sensors"]

    connection_base = MagicMock()
    controller = MagicMock()
    controller.hass = MagicMock(data={})
    controller.hass.config.legacy_templates = False

    temp_op = create_property(
        "temperature", ops_2878["temperature"], connection_base, controller
    )
    cur_temp_attr = create_property(
        "current_temperature",
        attrs_2878["current_temperature"],
        connection_base,
        controller,
    )
    min_temp_attr = create_property(
        "min_temp", attrs_2878["min_temp"], connection_base, controller
    )
    max_temp_attr = create_property(
        "max_temp", attrs_2878["max_temp"], connection_base, controller
    )
    hvac_op = create_property("hvac", ops_2878["hvac"], connection_base, controller)
    preset_op = create_property(
        "preset", ops_2878["preset"], connection_base, controller
    )
    special_op = create_property(
        "special", ops_2878["special"], connection_base, controller
    )
    humidity_sensor = create_property(
        "humidity", sensors_2878["humidity"], connection_base, controller
    )

    assert temp_op is not None
    assert cur_temp_attr is not None
    assert min_temp_attr is not None
    assert max_temp_attr is not None
    assert hvac_op is not None
    assert preset_op is not None
    assert special_op is not None
    assert humidity_sensor is not None

    # Point 1: Bit 4 (FAHRENHEIT) auto-detection & 60..86 F boundaries
    for prop in (temp_op, cur_temp_attr, min_temp_attr, max_temp_attr):
        prop.set_hass_unit(UnitOfTemperature.FAHRENHEIT)

    f_state = {
        "AC_ADD2_OPTIONCODE": "4",
        "AC_FUN_TEMPSET": "68",
        "AC_FUN_TEMPNOW": "72",
    }
    assert await temp_op.async_update_state(f_state) == 68.0
    assert await cur_temp_attr.async_update_state(f_state) == 72.0
    assert await min_temp_attr.async_update_state(f_state) == 60.0
    assert await max_temp_attr.async_update_state(f_state) == 86.0
    assert temp_op.convert_hass_to_dev(55.0) == 60.0
    assert temp_op.convert_hass_to_dev(90.0) == 86.0

    # With HA displaying Celsius and unit reporting Fahrenheit via Bit 4
    for prop in (temp_op, cur_temp_attr, min_temp_attr, max_temp_attr):
        prop.set_hass_unit(UnitOfTemperature.CELSIUS)
    assert await temp_op.async_update_state(f_state) == 20.0
    assert await cur_temp_attr.async_update_state(f_state) == pytest.approx(
        22.222, abs=0.01
    )
    assert await min_temp_attr.async_update_state(f_state) == pytest.approx(
        15.556, abs=0.01
    )
    assert await max_temp_attr.async_update_state(f_state) == 30.0
    assert temp_op.convert_hass_to_dev(20.0) == pytest.approx(68.0, abs=0.01)
    assert temp_op.convert_hass_to_dev(5.0) == 60.0

    # Real AC Celsius unit (53432) -> 8..30 C
    c_state = {
        "AC_ADD2_OPTIONCODE": "53432",
        "AC_FUN_TEMPSET": "22",
        "AC_FUN_TEMPNOW": "24",
    }
    assert await temp_op.async_update_state(c_state) == 22.0
    assert await cur_temp_attr.async_update_state(c_state) == 24.0
    assert await min_temp_attr.async_update_state(c_state) == 8.0
    assert await max_temp_attr.async_update_state(c_state) == 30.0

    # Missing OPTIONCODE (DRC-1.00) preserves previously configured unit
    temp_op.set_device_unit(UnitOfTemperature.CELSIUS)
    drc_temp_state = {"AC_FUN_TEMPSET": "21"}
    assert await temp_op.async_update_state(drc_temp_state) == 21.0
    assert temp_op._device_unit == UnitOfTemperature.CELSIUS

    # Point 2: Bit 64 (COOL_ONLY) + AC_WARM_CAPABILITY secondary hint hides heat AND heat_cool
    assert hvac_op.is_value_valid("heat", {"AC_ADD2_OPTIONCODE": "53432"}) is True
    assert hvac_op.is_value_valid("heat_cool", {"AC_ADD2_OPTIONCODE": "53432"}) is True
    assert hvac_op.is_value_valid("heat", {"AC_ADD2_OPTIONCODE": "64"}) is False
    assert hvac_op.is_value_valid("heat_cool", {"AC_ADD2_OPTIONCODE": "64"}) is False
    assert (
        hvac_op.is_value_valid(
            "heat_cool",
            {
                "AC_ADD2_OPTIONCODE": "64",
                "AC_FUN_POWER": "On",
                "AC_FUN_OPMODE": "Auto",
            },
        )
        is True
    )
    assert hvac_op.is_value_valid("heat", {"AC_WARM_CAPABILITY": "0"}) is False
    assert hvac_op.is_value_valid("heat_cool", {"AC_WARM_CAPABILITY": "0"}) is False
    assert hvac_op.is_value_valid("heat", {"AC_WARM_CAPABILITY": "33"}) is True
    assert hvac_op.is_value_valid("heat_cool", {"AC_WARM_CAPABILITY": "33"}) is True
    assert hvac_op.is_value_valid("heat", {}) is True
    assert hvac_op.is_value_valid("heat_cool", {}) is True

    # Point 3: Mode-aware Smart gating (16=ECORUN_HEATMODE, 4096=ECORUN_COOLMODE)
    for op_obj, key in ((preset_op, "smart"), (special_op, "Smart")):
        assert (
            op_obj.is_value_valid(
                key, {"AC_ADD2_OPTIONCODE": "16", "AC_FUN_OPMODE": "Heat"}
            )
            is True
        )
        assert (
            op_obj.is_value_valid(
                key, {"AC_ADD2_OPTIONCODE": "16", "AC_FUN_OPMODE": "Cool"}
            )
            is False
        )
        assert (
            op_obj.is_value_valid(
                key, {"AC_ADD2_OPTIONCODE": "16", "AC_FUN_OPMODE": "Auto"}
            )
            is True
        )
        assert (
            op_obj.is_value_valid(
                key, {"AC_ADD2_OPTIONCODE": "4096", "AC_FUN_OPMODE": "Cool"}
            )
            is True
        )
        assert (
            op_obj.is_value_valid(
                key, {"AC_ADD2_OPTIONCODE": "4096", "AC_FUN_OPMODE": "Heat"}
            )
            is False
        )
        assert (
            op_obj.is_value_valid(
                key, {"AC_ADD2_OPTIONCODE": "53432", "AC_FUN_OPMODE": "Cool"}
            )
            is True
        )
        assert (
            op_obj.is_value_valid(
                key, {"AC_ADD2_OPTIONCODE": "53432", "AC_FUN_OPMODE": "Heat"}
            )
            is True
        )
        assert (
            op_obj.is_value_valid(
                key, {"AC_ADD2_OPTIONCODE": "0", "AC_FUN_OPMODE": "Cool"}
            )
            is False
        )
        assert op_obj.is_value_valid(key, {"AC_FUN_OPMODE": "Cool"}) is True

    # Point 4: Humidity sensor (AC_ADD_HUMIDI gated by bit 2048)
    assert (
        humidity_sensor.is_valid({"AC_ADD2_OPTIONCODE": "2048", "AC_ADD_HUMIDI": "55"})
        is True
    )
    assert (
        humidity_sensor.calculate_value_from_state(
            {"AC_ADD2_OPTIONCODE": "2048", "AC_ADD_HUMIDI": "55"}
        )
        == 55
    )
    assert (
        humidity_sensor.is_valid({"AC_ADD2_OPTIONCODE": "53432", "AC_ADD_HUMIDI": "55"})
        is False
    )
    for bad_hum in ("-1", "101", "255", "NULL"):
        bad_state = {"AC_ADD2_OPTIONCODE": "2048", "AC_ADD_HUMIDI": bad_hum}
        assert humidity_sensor.is_valid(bad_state) is False
        assert humidity_sensor.calculate_value_from_state(bad_state) is None
    assert humidity_sensor.is_valid({"AC_ADD_HUMIDI": "48"}) is True
    assert humidity_sensor.calculate_value_from_state({"AC_ADD_HUMIDI": "48"}) == 48

    # Point 5: wind1/wind2/wind3 gating ONLY (no renaming in strings.json)
    for wkey in ("wind1", "wind2", "wind3"):
        assert special_op.is_value_valid(wkey, {"AC_ADD2_OPTIONCODE": "53432"}) is True
        assert special_op.is_value_valid(wkey, {"AC_ADD2_OPTIONCODE": "64"}) is False
        assert special_op.is_value_valid(wkey, {}) is True

    strings_data = json.loads((base_dir / "strings.json").read_text(encoding="utf-8"))
    preset_labels = strings_data["entity"]["climate"]["samsung_ac"]["state_attributes"][
        "preset_mode"
    ]["state"]
    assert not any(w in preset_labels for w in ("wind1", "wind2", "wind3"))
    assert strings_data["entity"]["sensor"]["humidity"]["name"] == "Humidity"


def test_yaml_2878_phase2_error_switches_and_fixed_vane_swing() -> None:
    """Verify diagnostic error_code, presence-gated switches, and dynamic fixed-vane swing_modes."""
    base_dir = Path(__file__).resolve().parent.parent
    yaml_2878 = yaml.safe_load(
        (base_dir / "samsung_2878.yaml").read_text(encoding="utf-8")
    )
    dev_cfg = yaml_2878["device"]
    sensors_2878 = dev_cfg["sensors"]
    switches_2878 = dev_cfg["switches"]
    ops_2878 = dev_cfg["operations"]

    connection_base = MagicMock()
    controller = MagicMock()
    controller.hass = MagicMock(data={})
    controller.hass.config.legacy_templates = False
    controller.get_property_object.return_value = None
    controller.get_property.return_value = None
    controller.loader = None

    # 1. error_code diagnostic sensor
    error_prop = create_property(
        "error_code", sensors_2878["error_code"], connection_base, controller
    )
    assert error_prop is not None
    assert error_prop.entity_category == "diagnostic"
    assert error_prop.is_valid({}) is False
    assert error_prop.is_valid({"AC_FUN_ERROR": "NULL"}) is True
    for normal_raw in ("NULL", "null", "0", "", "   ", None):
        assert (
            error_prop.calculate_value_from_state({"AC_FUN_ERROR": normal_raw}) == "OK"
        )
    assert error_prop.calculate_value_from_state({"AC_FUN_ERROR": " E101 "}) == "E101"
    assert error_prop.calculate_value_from_state({"AC_FUN_ERROR": "C121"}) == "C121"

    # 2. Presence-gated extra switches
    switch_attr_map = (
        ("light", "AC_ADD_LIGHT"),
        ("sterilize", "AC_ADD_STERILIZE"),
        ("smart_on", "AC_ADD_SMARTON"),
        ("weather", "AC_ADD_WEATHER"),
    )
    for sw_key, attr_name in switch_attr_map:
        sw_prop = create_property(
            sw_key, switches_2878[sw_key], connection_base, controller
        )
        assert sw_prop is not None
        assert sw_prop.is_valid({}) is False
        assert sw_prop.calculate_value_from_state({}) == ""
        assert sw_prop.is_valid({attr_name: "Off"}) is True
        assert sw_prop.calculate_value_from_state({attr_name: "On"}) == "on"
        assert sw_prop.calculate_value_from_state({attr_name: "Off"}) == "off"
        assert sw_prop.convert_hass_to_dev("on") == "On"
        assert sw_prop.convert_hass_to_dev("off") == "Off"

    # 3. Dynamic fixed-vane swing_modes surfaced only when active in AC_FUN_DIRECTION
    swing_op = create_property("swing", ops_2878["swing"], connection_base, controller)
    assert swing_op is not None

    for base_dir_val in ("SwingUD", "Fixed"):
        base_state = {
            "AC_ADD2_OPTIONCODE": "53432",
            "AC_FUN_DIRECTION": base_dir_val,
        }
        swing_op.set_device_state_for_values(base_state)
        assert swing_op.values == ["vertical", "off"]

    extra_vanes = (
        ("indirect", "Indirect"),
        ("direct", "Direct"),
        ("center", "Center"),
        ("wide", "Wide"),
        ("left", "Left"),
        ("right", "Right"),
        ("long", "Long"),
    )
    for ha_key, wire_val in extra_vanes:
        vane_state = {
            "AC_ADD2_OPTIONCODE": "53432",
            "AC_FUN_DIRECTION": wire_val,
        }
        swing_op.set_device_state_for_values(vane_state)
        assert swing_op.values == ["vertical", "off", ha_key]
        assert swing_op.calculate_value_from_state(vane_state) == ha_key
        assert swing_op.convert_hass_to_dev(ha_key) == wire_val

    swing_op.set_device_state_for_values(
        {"AC_ADD2_OPTIONCODE": "53432", "AC_FUN_DIRECTION": "SwingUD"}
    )
    assert swing_op.values == ["vertical", "off"]

    swing_op.set_device_state_for_values(
        {"AC_ADD2_OPTIONCODE": "1024", "AC_FUN_DIRECTION": "Wide"}
    )
    assert swing_op.values == ["horizontal", "vertical", "off", "both", "wide"]

    # 4. icons.json and strings.json entries
    icons_data = json.loads((base_dir / "icons.json").read_text(encoding="utf-8"))
    for sw_key, _ in switch_attr_map:
        assert sw_key in icons_data["entity"]["switch"]
    assert "error_code" in icons_data["entity"]["sensor"]

    strings_data = json.loads((base_dir / "strings.json").read_text(encoding="utf-8"))
    for sw_key, _ in switch_attr_map:
        assert sw_key in strings_data["entity"]["switch"]
    swing_states = strings_data["entity"]["climate"]["samsung_ac"]["state_attributes"][
        "swing_mode"
    ]["state"]
    assert set(swing_states) == {ha_key for ha_key, _ in extra_vanes}
    assert strings_data["entity"]["sensor"]["error_code"]["name"] == "Error Code"
