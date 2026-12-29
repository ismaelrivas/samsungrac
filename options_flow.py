# custom_components/climate_ip/options_flow.py
"""Options flow handler for Climate IP."""

from typing import Any

import probatio

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_CONN_METHOD,
    CONF_DEVICE_TYPE,
    CONF_ENABLE_POLLING,
    CONF_OUTDOOR_TEMP_FORMAT,
    CONF_POLL_INTERVAL,
    CONF_TARGET_TEMP_STEP,
    CONF_TEMP_NATIVE_CURRENT,
    CONF_TEMP_NATIVE_TARGET,
    CONN_METHOD_AIOHTTP,
    CONN_METHOD_RAW,
    CONN_METHOD_REQUESTS,
    DEFAULT_CONF_TEMP_UNIT,
    DEFAULT_ENABLE_POLLING,
    DEFAULT_OUTDOOR_TEMP_FORMAT,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_TARGET_TEMP_STEP,
    DEVICE_TYPE_AIOHTTP_SUPPORTED,
    DEVICE_TYPE_SAMSUNG_2878,
    OUTDOOR_TEMP_FORMAT_AUTO,
    OUTDOOR_TEMP_FORMAT_CELSIUS_OFFSET,
    OUTDOOR_TEMP_FORMAT_FAHRENHEIT,
)
from .helpers import format_poll_interval, validate_poll_interval


class OptionsFlowHandler(OptionsFlowWithReload):
    """Handle options flow for Climate IP."""

    _config_entry: ConfigEntry | None = None

    def __init__(self, config_entry: ConfigEntry | None = None) -> None:
        """Initialize the options flow."""
        if config_entry is not None:
            self._config_entry = config_entry

    @property
    def _entry(self) -> ConfigEntry:
        """Return the config entry, supporting both manual injection and HA runner."""
        if self._config_entry is not None:
            return self._config_entry
        return self.config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        schema = self._get_options_schema()

        if user_input is not None:
            payload = dict(user_input)
            if (
                CONF_POLL_INTERVAL in payload
                and payload[CONF_POLL_INTERVAL] is not None
            ):
                try:
                    seconds = validate_poll_interval(payload[CONF_POLL_INTERVAL])
                    payload[CONF_POLL_INTERVAL] = seconds
                except ValueError:
                    errors[CONF_POLL_INTERVAL] = "invalid_poll_interval"
                    return self.async_show_form(
                        step_id="init",
                        data_schema=schema,
                        errors=errors,
                    )

            if CONF_TARGET_TEMP_STEP in payload:
                try:
                    payload[CONF_TARGET_TEMP_STEP] = float(
                        payload[CONF_TARGET_TEMP_STEP]
                    )
                except ValueError, TypeError:
                    payload[CONF_TARGET_TEMP_STEP] = DEFAULT_TARGET_TEMP_STEP

            return self.async_create_entry(title="", data=payload)

        return self.async_show_form(step_id="init", data_schema=schema)

    def _get_options_schema(self) -> probatio.Schema:
        """Return the schema for the options flow."""
        schema_dict: dict[probatio.Marker, Any] = {}
        entry = self._entry
        data = entry.data
        options = entry.options

        if data.get(CONF_DEVICE_TYPE) in DEVICE_TYPE_AIOHTTP_SUPPORTED:
            opt_conn = options.get(
                CONF_CONN_METHOD, data.get(CONF_CONN_METHOD, CONN_METHOD_AIOHTTP)
            )  # pragma: no mutate

            schema_dict[probatio.Required(CONF_CONN_METHOD, default=opt_conn)] = (
                SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(
                                value=CONN_METHOD_REQUESTS,
                                label="Legacy (Obsolete)",
                            ),
                            SelectOptionDict(
                                value=CONN_METHOD_AIOHTTP,
                                label="Modern (aiohttp)",
                            ),
                            SelectOptionDict(
                                value=CONN_METHOD_RAW,
                                label="Robust (raw socket)",
                            ),
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key="connection_method",
                    )
                )
            )

        if data.get(CONF_DEVICE_TYPE) == DEVICE_TYPE_SAMSUNG_2878:
            opt_outdoor = options.get(
                CONF_OUTDOOR_TEMP_FORMAT,
                data.get(CONF_OUTDOOR_TEMP_FORMAT, DEFAULT_OUTDOOR_TEMP_FORMAT),
            )  # pragma: no mutate

            schema_dict[
                probatio.Optional(CONF_OUTDOOR_TEMP_FORMAT, default=opt_outdoor)
            ] = SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(
                            value=OUTDOOR_TEMP_FORMAT_AUTO,
                            label="Auto (detect from unit)",
                        ),
                        SelectOptionDict(
                            value=OUTDOOR_TEMP_FORMAT_CELSIUS_OFFSET,
                            label="Celsius offset (raw - 55)",
                        ),
                        SelectOptionDict(
                            value=OUTDOOR_TEMP_FORMAT_FAHRENHEIT,
                            label="Fahrenheit (raw °F)",
                        ),
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="outdoor_temp_format",
                )
            )

        opt_poll = options.get(
            CONF_POLL_INTERVAL, data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
        )  # pragma: no mutate

        current_str = format_poll_interval(opt_poll, DEFAULT_POLL_INTERVAL)

        temp_selector = SelectSelector(
            SelectSelectorConfig(
                options=[
                    str(UnitOfTemperature.CELSIUS),
                    str(UnitOfTemperature.FAHRENHEIT),
                ],
                mode=SelectSelectorMode.DROPDOWN,
            )
        )

        opt_curr = options.get(
            CONF_TEMP_NATIVE_CURRENT, DEFAULT_CONF_TEMP_UNIT
        )  # pragma: no mutate
        opt_targ = options.get(
            CONF_TEMP_NATIVE_TARGET, DEFAULT_CONF_TEMP_UNIT
        )  # pragma: no mutate
        opt_polling = options.get(
            CONF_ENABLE_POLLING, DEFAULT_ENABLE_POLLING
        )  # pragma: no mutate

        opt_step = (
            options.get(CONF_TARGET_TEMP_STEP)
            or data.get(CONF_TARGET_TEMP_STEP)
            or DEFAULT_TARGET_TEMP_STEP
        )  # pragma: no mutate

        schema_dict |= {
            probatio.Required(CONF_POLL_INTERVAL, default=current_str): TextSelector(
                TextSelectorConfig(type=TextSelectorType.TEXT)
            ),
            probatio.Required(
                CONF_TEMP_NATIVE_CURRENT, default=opt_curr
            ): temp_selector,
            probatio.Required(CONF_TEMP_NATIVE_TARGET, default=opt_targ): temp_selector,
            probatio.Optional(CONF_ENABLE_POLLING, default=bool(opt_polling)): bool,
            probatio.Optional(
                CONF_TARGET_TEMP_STEP, default=str(opt_step)
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value="0.1", label="0.1°"),
                        SelectOptionDict(value="0.5", label="0.5°"),
                        SelectOptionDict(value="1.0", label="1.0°"),
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
        }

        return probatio.Schema(schema_dict)
