# pylint: disable=protected-access,redefined-outer-name,unused-import,reimported,wrong-import-order,missing-function-docstring
"""Tests for the ClimateIP sensor platform and entity."""

from decimal import Decimal
import math
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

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


def test_sensor_initialization(base_sensor_entity: ClimateIpSensor) -> None:
    """Verify entity initialization attributes and naming flag."""
    assert base_sensor_entity._attr_has_entity_name is True
    assert base_sensor_entity._attr_native_value is None
    assert base_sensor_entity._attr_unique_id == "test_mac_123_target_temp"
    assert base_sensor_entity.device_info == {
        "identifiers": {("climate_ip", "test_mac_123")}
    }
    assert base_sensor_entity.log_prefix == "[SENSOR_TEST]"
    assert base_sensor_entity.entity_description.key == "target_temp"


def test_sensor_sync_data_on_init() -> None:
    """Verify unpatched initialization synchronizes data from the coordinator."""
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


def test_update_state_none_value(base_sensor_entity: ClimateIpSensor) -> None:
    """Verify None value resets native value without calling controller.get_property."""
    base_sensor_entity._property.value = None
    base_sensor_entity.coordinator.controller.get_property.return_value = "stale_switch"
    base_sensor_entity._attr_native_value = 10.0

    base_sensor_entity._update_state()
    assert base_sensor_entity._attr_native_value is None
    base_sensor_entity.coordinator.controller.get_property.assert_not_called()


def test_update_state_avoids_operation_name_collision(
    base_sensor_entity: ClimateIpSensor,
) -> None:
    """Verify sensor reads self._property.value directly instead of colliding with operations."""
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
    base_sensor_entity.coordinator.controller.get_property.assert_not_called()


@patch("custom_components.climate_ip.sensor._LOGGER.warning")
def test_update_state_unknown_value(
    mock_logger_warning: MagicMock, base_sensor_entity: ClimateIpSensor
) -> None:
    """Verify STATE_UNKNOWN resets native value and bypasses float conversion."""
    base_sensor_entity._property.value = STATE_UNKNOWN
    base_sensor_entity._attr_native_value = 10.0

    base_sensor_entity._update_state()
    assert base_sensor_entity._attr_native_value is None
    mock_logger_warning.assert_not_called()


def test_update_state_unique_id_property(base_sensor_entity: ClimateIpSensor) -> None:
    """Verify UniqueIdProperty casts raw value to string without float conversion."""
    prop = DummyProperty(prop_id="mac", is_valid=True, value=12345)
    prop.__class__ = UniqueIdProperty
    prop._value = 12345
    base_sensor_entity._property = prop

    base_sensor_entity._update_state()
    assert base_sensor_entity.native_value == "12345"
    assert isinstance(base_sensor_entity.native_value, str)


def test_update_state_string_property(base_sensor_entity: ClimateIpSensor) -> None:
    """Verify value_is_string casts raw value to string without float conversion."""
    base_sensor_entity._property.value_is_string = True
    base_sensor_entity._property.value = "auto_mode"

    base_sensor_entity._update_state()
    assert base_sensor_entity.native_value == "auto_mode"
    assert isinstance(base_sensor_entity.native_value, str)


def test_update_state_valid_float(base_sensor_entity: ClimateIpSensor) -> None:
    """Verify numeric string is parsed as float."""
    base_sensor_entity._property.value = "23.7"
    base_sensor_entity._property.value_is_string = False

    base_sensor_entity._update_state()
    assert base_sensor_entity._attr_native_value == 23.7
    assert isinstance(base_sensor_entity._attr_native_value, float)


@patch("custom_components.climate_ip.sensor._LOGGER.warning")
def test_update_state_float_parsing_failure(
    mock_logger_warning: MagicMock, base_sensor_entity: ClimateIpSensor
) -> None:
    """Verify both ValueError and TypeError in float conversion reset value to None and log warning."""
    base_sensor_entity._property.value_is_string = False

    # Test ValueError
    base_sensor_entity._property.value = "not_a_number"
    base_sensor_entity._attr_native_value = 50.0
    base_sensor_entity._update_state()
    assert base_sensor_entity._attr_native_value is None

    # Test TypeError
    base_sensor_entity._property.value = ["invalid_type"]
    base_sensor_entity._attr_native_value = 50.0
    base_sensor_entity._update_state()
    assert base_sensor_entity._attr_native_value is None

    assert mock_logger_warning.call_count == 2


def test_sensor_handle_coordinator_update_valid(
    base_sensor_entity: ClimateIpSensor,
) -> None:
    """Verify valid update triggers _update_state and async_write_ha_state."""
    target_state = {"temp": 25.0}
    base_sensor_entity.coordinator.controller.device_state = target_state
    mock_prop = MagicMock(spec=DummyProperty)
    mock_prop.id = "target_temp"
    mock_prop.is_valid.return_value = True
    mock_prop.value_is_string = False
    mock_prop.value = "25.0"
    base_sensor_entity._property = mock_prop

    with patch.object(base_sensor_entity, "async_write_ha_state") as mock_write:
        base_sensor_entity._handle_coordinator_update()
        assert base_sensor_entity.native_value == 25.0
        mock_write.assert_called_once()
        mock_prop.is_valid.assert_called_once_with(target_state)


@patch("custom_components.climate_ip.sensor._LOGGER.debug")
def test_sensor_handle_coordinator_update_invalid(
    mock_logger_debug: MagicMock, base_sensor_entity: ClimateIpSensor
) -> None:
    """Verify invalid state resets native value to None and writes state."""
    base_sensor_entity._property = DummyProperty(prop_id="target_temp", is_valid=False)
    base_sensor_entity._attr_native_value = 25.0

    with patch.object(base_sensor_entity, "async_write_ha_state") as mock_write:
        base_sensor_entity._handle_coordinator_update()
        assert base_sensor_entity._attr_native_value is None
        mock_write.assert_called_once()
        mock_logger_debug.assert_called_once()


# ============================================================
# PHASE 2: Factory / async_setup_entry
# ============================================================


@pytest.mark.asyncio
@patch("custom_components.climate_ip.sensor.ClimateIpSensor")
@patch("custom_components.climate_ip.sensor.SensorEntityDescription")
@patch("custom_components.climate_ip.sensor.parse_entity_category")
async def test_async_setup_entry_strict_mapping(
    mock_parse_category: MagicMock,
    mock_desc_class: MagicMock,
    mock_sensor_class: MagicMock,
) -> None:
    """Verify mapping of sensor properties into SensorEntityDescription kwargs."""
    hass = MagicMock()
    entry = MagicMock()
    mock_coord = MagicMock()

    target_state = {"temp": 22}
    mock_coord.controller.device_state = target_state

    prop = DummyProperty(
        prop_id="sensor_valid",
        is_valid=True,
        category="diagnostic",
        device_class="temperature",
        icon="mdi:thermometer",
        unit="°C",
        state_class="measurement",
        options=["On", "Off"],
    )
    mock_coord.controller.sensors = [prop]
    entry.runtime_data = {"dev_1": mock_coord}

    mock_parse_category.return_value = "parsed_diagnostic"
    mock_desc_class.return_value = "sentinel_desc"
    mock_sensor_class.return_value = "sentinel_sensor"
    async_add_entities = MagicMock()

    await async_setup_entry(hass, entry, async_add_entities)

    mock_parse_category.assert_called_once_with("diagnostic")
    mock_desc_class.assert_called_once_with(
        key="sensor_valid",
        translation_key="sensor_valid",
        name=None,
        device_class="temperature",
        native_unit_of_measurement="°C",
        state_class="measurement",
        entity_category="parsed_diagnostic",
        icon="mdi:thermometer",
        options=["On", "Off"],
    )
    mock_sensor_class.assert_called_once_with(mock_coord, "sentinel_desc", prop)
    async_add_entities.assert_called_once_with(["sentinel_sensor"])


@pytest.mark.asyncio
@patch("custom_components.climate_ip.sensor.SensorEntityDescription")
@patch("custom_components.climate_ip.sensor.parse_entity_category")
async def test_async_setup_entry_fallback_icon(
    mock_parse_category: MagicMock, mock_desc_class: MagicMock
) -> None:
    """Verify fallback icon 'mdi:eye' when neither icon nor device_class is provided."""
    hass = MagicMock()
    entry = MagicMock()
    mock_coord = MagicMock()

    mock_coord.controller.device_state = {}
    mock_coord.controller.sensors = [
        DummyProperty(
            prop_id="sensor_fallback", is_valid=True, icon=None, device_class=None
        )
    ]
    entry.runtime_data = {"dev_1": mock_coord}
    mock_parse_category.return_value = None
    async_add_entities = MagicMock()

    await async_setup_entry(hass, entry, async_add_entities)

    mock_desc_class.assert_called_once_with(
        key="sensor_fallback",
        translation_key="sensor_fallback",
        name=None,
        device_class=None,
        native_unit_of_measurement=None,
        state_class=None,
        entity_category=None,
        icon="mdi:eye",
        options=None,
    )


@pytest.mark.asyncio
@patch("custom_components.climate_ip.sensor.SensorEntityDescription")
@patch("custom_components.climate_ip.sensor.parse_entity_category")
async def test_async_setup_entry_device_class_no_fallback_icon(
    mock_parse_category: MagicMock, mock_desc_class: MagicMock
) -> None:
    """Verify that having device_class prevents fallback to 'mdi:eye' even if icon is None."""
    hass = MagicMock()
    entry = MagicMock()
    mock_coord = MagicMock()

    mock_coord.controller.device_state = {}
    mock_coord.controller.sensors = [
        DummyProperty(
            prop_id="sensor_dc",
            is_valid=True,
            icon=None,
            device_class="temperature",
        )
    ]
    entry.runtime_data = {"dev_1": mock_coord}
    mock_parse_category.return_value = None
    async_add_entities = MagicMock()

    await async_setup_entry(hass, entry, async_add_entities)

    assert mock_desc_class.call_args.kwargs["icon"] is None


@pytest.mark.asyncio
@patch("custom_components.climate_ip.sensor.ClimateIpSensor")
async def test_async_setup_entry_single_coordinator(
    mock_sensor_class: MagicMock,
) -> None:
    """Verify single coordinator in runtime_data (non-dict) unpacks and registers correctly."""
    hass = MagicMock()
    entry = MagicMock()
    mock_coord = MagicMock()

    prop = DummyProperty(prop_id="temp", is_valid=True)
    mock_coord.controller.device_state = {}
    mock_coord.controller.sensors = [prop]
    entry.runtime_data = mock_coord
    mock_sensor_class.return_value = "sensor_instance"
    async_add_entities = MagicMock()

    await async_setup_entry(hass, entry, async_add_entities)

    assert mock_sensor_class.call_count == 1
    async_add_entities.assert_called_once_with(["sensor_instance"])


@pytest.mark.asyncio
async def test_async_setup_entry_custom_yaml_name() -> None:
    """Verify YAML custom name is propagated to SensorEntityDescription."""
    entry = MagicMock()
    mock_coord = MagicMock()

    prop = DummyProperty(prop_id="test_sensor", is_valid=True, name="Custom Name")
    mock_coord.controller.device_state = {}
    mock_coord.controller.sensors = [prop]
    mock_coord.unique_id = "test_mac"
    entry.runtime_data = {"test_mac": mock_coord}

    added_entities = []
    await async_setup_entry(MagicMock(), entry, added_entities.extend)

    assert len(added_entities) == 1
    assert added_entities[0].entity_description.name == "Custom Name"


@pytest.mark.asyncio
async def test_async_setup_entry_no_valid_sensors() -> None:
    """Verify async_add_entities is not called when no sensors are valid."""
    entry = MagicMock()
    mock_coord = MagicMock()

    prop = DummyProperty(prop_id="invalid_prop", is_valid=False)
    mock_coord.controller.device_state = {}
    mock_coord.controller.sensors = [prop]
    entry.runtime_data = {"test_mac": mock_coord}

    mock_add_entities = MagicMock()
    await async_setup_entry(MagicMock(), entry, mock_add_entities)

    mock_add_entities.assert_not_called()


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
        ("samsung_2878.yaml", "sensors", "outdoor_temperature", None, None),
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
    assert str(used_time_raw) == "365.67"
    used_time_prop.value = used_time_raw
    assert used_time_prop.value == 365.67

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

    # Non-finite values (NaN / Inf) reset to None with warning
    for bad_float in ("nan", math.inf):
        caplog.clear()
        prop.value = bad_float
        with caplog.at_level("WARNING"):
            sensor._update_state()
        assert sensor.native_value is None
        assert "Ignoring non-finite sensor value" in caplog.text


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

    prop = DummyProperty(
        prop_id="used_power",
        is_valid=True,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value="0.0",
    )
    desc = SensorEntityDescription(
        key="used_power",
        state_class=SensorStateClass.TOTAL_INCREASING,
    )
    sensor = ClimateIpSensor(mock_coord, desc, prop)
    assert sensor.native_value == 0.0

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

    # Restored value lower than current watermark does not downgrade it; positive native_value preserved
    prop.value = "500.0"
    sensor._update_state()
    restored_lower = SensorExtraStoredData(
        native_value=100.0, native_unit_of_measurement="kWh"
    )
    with (
        patch.object(RestoreEntity, "async_added_to_hass", new_callable=AsyncMock),
        patch.object(
            sensor,
            "async_get_last_sensor_data",
            new_callable=AsyncMock,
            return_value=restored_lower,
        ),
    ):
        await sensor.async_added_to_hass()
    assert sensor._last_positive_total == 500.0
    assert sensor.native_value == 500.0

    # Non-total_increasing sensors skip restoration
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

    # Invalid/non-positive/bool/None restored data are safely ignored
    for bad_data in (
        None,
        SensorExtraStoredData(native_value=None, native_unit_of_measurement="kWh"),
        SensorExtraStoredData(native_value=True, native_unit_of_measurement="kWh"),  # type: ignore[arg-type]
        SensorExtraStoredData(native_value="bad_num", native_unit_of_measurement="kWh"),
        SensorExtraStoredData(native_value=0.0, native_unit_of_measurement="kWh"),
        SensorExtraStoredData(native_value=-10.0, native_unit_of_measurement="kWh"),
        SensorExtraStoredData(native_value=math.nan, native_unit_of_measurement="kWh"),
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
        "AC_ADD2_FILTER_USE_TIME": "10000",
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
    assert props["used_time"].value == 365.67  # type: ignore[union-attr]
    assert props["filter_use_time"].value == 1000.0  # type: ignore[union-attr]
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
    assert props["used_time"].value == 365.67  # type: ignore[union-attr]
    assert props["filter_use_time"].value == 1000.0  # type: ignore[union-attr]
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
