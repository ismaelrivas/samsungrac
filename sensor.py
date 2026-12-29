"""Platform that offers support for IP controlled climate device sensors.

This file defines the Home Assistant sensor entities, adapted for DataUpdateCoordinator.
"""

from datetime import datetime
from decimal import Decimal
import logging
import math

from homeassistant import const
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import ClimateIPConfigEntry
from .coordinator import SamsungClimateCoordinator
from .entity import SamsungClimateEntity
from .helpers import parse_entity_category
from .properties import DeviceProperty, UniqueIdProperty

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ClimateIPConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensor entities from a config entry."""
    coordinator_data = entry.runtime_data

    entities_to_add: list[ClimateIpSensor] = []
    coordinators: list[SamsungClimateCoordinator] = (
        list(coordinator_data.values())
        if isinstance(coordinator_data, dict)
        else [coordinator_data]
    )

    for coordinator in coordinators:
        raw_device_state = coordinator.controller.device_state

        for sensor_prop in coordinator.controller.sensors:
            if sensor_prop.is_valid(raw_device_state):
                parsed_category = parse_entity_category(
                    getattr(sensor_prop, "entity_category", None)
                )

                device_class = getattr(sensor_prop, "device_class", None)
                icon = getattr(sensor_prop, "icon", None)
                if not icon and not device_class:
                    icon = "mdi:eye"
                yaml_name = getattr(
                    sensor_prop, "name", None
                )  # Explicit name from YAML (can be empty)
                # Build a modern SensorEntityDescription from the YAML property.
                # Instantiated in the platform, not inside the entity class.
                description = SensorEntityDescription(
                    key=sensor_prop.id,
                    translation_key=sensor_prop.id,
                    name=yaml_name,
                    device_class=device_class,
                    native_unit_of_measurement=getattr(
                        sensor_prop, "unit_of_measurement", None
                    ),
                    state_class=getattr(sensor_prop, "state_class", None),
                    entity_category=parsed_category,
                    icon=icon,
                    options=getattr(sensor_prop, "options", None),
                )

                entities_to_add.append(
                    ClimateIpSensor(coordinator, description, sensor_prop)
                )

    if entities_to_add:
        msg = (
            "%s Adding %d YAML-defined sensors to Home Assistant."  # pragma: no mutate
        )
        _LOGGER.debug(
            msg,
            coordinators[0].log_prefix if coordinators else "[ClimateIP]",
            len(entities_to_add),
        )  # pragma: no mutate
        async_add_entities(entities_to_add)


class ClimateIpSensor(SamsungClimateEntity, RestoreSensor):
    """Representation of a Climate IP sensor defined by YAML."""

    _attr_native_value: str | float | datetime | None

    def __init__(
        self,
        coordinator: SamsungClimateCoordinator,
        description: SensorEntityDescription,
        property_object: DeviceProperty,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        # Inject the standardised description provided by the platform setup.
        self.entity_description = description
        self._property = property_object

        # _attr_has_entity_name = True lets HA build the display name as
        # "Device Name ▸ EntityDescription Name" without double-prefixing.
        self._attr_has_entity_name = True
        self._attr_native_value = None
        self._last_positive_total: float | None = None
        self._attr_unique_id = f"{coordinator.unique_id}_{description.key}"

        # Ensure initial state from coordinator to prevent being unavailable on startup.
        self._sync_data_from_coordinator()

    async def async_added_to_hass(self) -> None:
        """Restore previous watermark for total_increasing sensors across restarts."""
        await super().async_added_to_hass()
        if self.entity_description.state_class != SensorStateClass.TOTAL_INCREASING:
            return

        last_sensor_data = await self.async_get_last_sensor_data()
        if last_sensor_data is None:
            return

        native_val = last_sensor_data.native_value
        if not isinstance(native_val, (int, float, Decimal, str)) or isinstance(
            native_val, bool
        ):
            return

        try:
            restored_val = float(native_val)
        except ValueError, TypeError:
            return

        if not math.isfinite(restored_val) or restored_val <= 0.0:
            return

        if self._last_positive_total is None:
            self._last_positive_total = restored_val
        else:
            self._last_positive_total = max(self._last_positive_total, restored_val)

        if self._attr_native_value == 0.0:
            _LOGGER.debug(
                "%s Suppressing startup zero reading for total_increasing sensor '%s' (restored watermark: %s)",
                self.log_prefix,
                self.entity_description.key,
                restored_val,
            )  # pragma: no mutate
            self._attr_native_value = None

    @property
    def log_prefix(self) -> str:
        """Return the log prefix from the coordinator for consistency."""
        return self.coordinator.log_prefix

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information for the device registry."""
        return self.coordinator.device_info

    def _sync_data_from_coordinator(self) -> None:
        """Synchronize the entity's state with the latest data from the coordinator."""
        self._update_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        raw_device_state = self.coordinator.controller.device_state
        is_valid = self._property.is_valid(raw_device_state)

        if is_valid:
            self._update_state()
            self.async_write_ha_state()
        else:
            self._attr_native_value = None
            msg = "%s Marking sensor '%s' as unavailable because it is no longer valid."  # pragma: no mutate
            _LOGGER.debug(
                msg, self.log_prefix, self.entity_description.key
            )  # pragma: no mutate
            self.async_write_ha_state()

    def _update_state(self) -> None:
        """Update the state of the sensor from the coordinator data."""
        value = self._property.value

        if value is None or value == const.STATE_UNKNOWN:
            self._attr_native_value = None
            return

        if self.entity_description.device_class == SensorDeviceClass.TIMESTAMP:
            if isinstance(value, datetime):
                self._attr_native_value = (
                    value
                    if value.tzinfo is not None
                    else value.replace(tzinfo=dt_util.UTC)
                )
                return
            parsed_dt = dt_util.parse_datetime(str(value))
            if parsed_dt is None:
                self._attr_native_value = None
                _LOGGER.warning(
                    "%s Could not parse timestamp sensor value for %s: %s",
                    self.log_prefix,
                    self.entity_description.key,
                    value,
                )  # pragma: no mutate
                return
            if parsed_dt.tzinfo is None:
                parsed_dt = parsed_dt.replace(tzinfo=dt_util.UTC)
            self._attr_native_value = parsed_dt
            return

        # fmt: off
        is_str = getattr(self._property, "value_is_string", False)  # pragma: no mutate
        # fmt: on
        if isinstance(self._property, UniqueIdProperty) or is_str:
            self._attr_native_value = str(value)
        else:
            try:
                parsed_value = float(value)
            except ValueError, TypeError:
                self._attr_native_value = None
                msg = "%s Could not parse sensor value for %s: %s"  # pragma: no mutate
                _LOGGER.warning(
                    msg, self.log_prefix, self.entity_description.key, value
                )  # pragma: no mutate
                return

            if not math.isfinite(parsed_value):
                self._attr_native_value = None
                _LOGGER.warning(
                    "%s Ignoring non-finite sensor value for %s: %s",
                    self.log_prefix,
                    self.entity_description.key,
                    value,
                )  # pragma: no mutate
                return

            if self.entity_description.state_class == SensorStateClass.TOTAL_INCREASING:
                if parsed_value < 0.0:
                    _LOGGER.debug(
                        "%s Ignoring negative reading %s for total_increasing sensor '%s'",
                        self.log_prefix,
                        parsed_value,
                        self.entity_description.key,
                    )  # pragma: no mutate
                    return
                if parsed_value == 0.0 and self._last_positive_total is not None:
                    _LOGGER.debug(
                        "%s Ignoring transient zero reading for total_increasing sensor '%s' (last valid: %s)",
                        self.log_prefix,
                        self.entity_description.key,
                        self._last_positive_total,
                    )  # pragma: no mutate
                    return
                if parsed_value > 0.0:
                    self._last_positive_total = parsed_value

            self._attr_native_value = parsed_value
