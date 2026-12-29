"""DHCP discovery mixin and port probe helpers for Climate IP config flow."""

import asyncio
from contextlib import suppress
import logging
from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import SOURCE_IGNORE, ConfigFlowResult
from homeassistant.const import CONF_IP_ADDRESS, CONF_MAC
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .const import (
    CONF_DEVICE_TYPE,
    DEFAULT_DEVICE_NAME_PREFIX,
    DEVICE_TYPE_SAMSUNG_2878,
    DEVICE_TYPE_SAMSUNG_8888,
    PORT_SAMSUNG_2878,
    PORT_SAMSUNG_8888,
)

_LOGGER = logging.getLogger(__name__)

DHCP_PROBE_TIMEOUT: Final[float] = 2.0

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigFlow

    _FlowMixinBase = ConfigFlow
else:
    _FlowMixinBase = object


async def _async_tcp_port_open(ip_address: str, port: int) -> bool:
    """Return True if TCP connection to ip_address:port succeeds within timeout."""
    writer: asyncio.StreamWriter | None = None
    try:
        async with asyncio.timeout(DHCP_PROBE_TIMEOUT):
            _, writer = await asyncio.open_connection(ip_address, port)
    except OSError, TimeoutError:
        return False
    else:
        return True
    finally:
        if writer is not None:
            writer.close()
            with suppress(OSError):
                async with asyncio.timeout(0.5):
                    await writer.wait_closed()


async def async_probe_samsung_device_type(ip_address: str) -> str | None:
    """Probe Samsung AC control ports (2878 and 8888) and return matching device type."""
    port_2878_open, port_8888_open = await asyncio.gather(
        _async_tcp_port_open(ip_address, PORT_SAMSUNG_2878),
        _async_tcp_port_open(ip_address, PORT_SAMSUNG_8888),
    )
    if port_2878_open:
        return DEVICE_TYPE_SAMSUNG_2878
    if port_8888_open:
        return DEVICE_TYPE_SAMSUNG_8888
    return None


class ConfigFlowDhcpMixin(_FlowMixinBase):
    """Mixin implementing DHCP discovery for Climate IP config flow."""

    flow_data: dict[str, Any]

    if TYPE_CHECKING:

        async def async_step_samsung_2878(
            self, user_input: dict[str, Any] | None = None
        ) -> ConfigFlowResult:
            """Stub for Port 2878 setup step implemented in main flow."""

        async def async_step_samsung_8888(
            self, user_input: dict[str, Any] | None = None
        ) -> ConfigFlowResult:
            """Stub for Port 8888 setup step implemented in main flow."""

    def _resolve_dhcp_unique_id(self, normalized_mac: str) -> str:
        """Align discovered MAC against existing legacy colon-MAC or UUID entries."""
        entries = self._async_current_entries(include_ignore=True)
        for entry in entries:
            existing_uid = entry.unique_id
            if isinstance(existing_uid, str) and existing_uid:
                if (
                    existing_uid.replace(":", "").replace("-", "").upper()
                    == normalized_mac
                ):
                    return existing_uid

        for entry in entries:
            entry_mac = entry.data.get(CONF_MAC)
            existing_uid = entry.unique_id
            if (
                isinstance(entry_mac, str)
                and entry_mac
                and isinstance(existing_uid, str)
                and existing_uid
                and entry_mac.replace(":", "").replace("-", "").upper()
                == normalized_mac
            ):
                return existing_uid

        return normalized_mac

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle a Samsung AC discovered via DHCP."""
        ip_address = (discovery_info.ip or "").strip()
        raw_mac = (discovery_info.macaddress or "").strip()
        if not ip_address or not raw_mac:
            return self.async_abort(reason="no_mac_address_found")

        formatted_mac = dr.format_mac(raw_mac).upper()
        normalized_mac = formatted_mac.replace(":", "").replace("-", "")
        if not normalized_mac:
            return self.async_abort(reason="no_mac_address_found")

        unique_id = self._resolve_dhcp_unique_id(normalized_mac)
        existing_entry = await self.async_set_unique_id(unique_id)
        if existing_entry is not None and existing_entry.source == SOURCE_IGNORE:
            self._abort_if_unique_id_configured()
        else:
            self._abort_if_unique_id_configured(updates={CONF_IP_ADDRESS: ip_address})

        detected_device_type = await async_probe_samsung_device_type(ip_address)
        if detected_device_type is None:
            _LOGGER.debug(
                "DHCP candidate %s (%s) does not expose port 2878 or 8888",
                ip_address,
                formatted_mac,
            )
            return self.async_abort(reason="not_samsung_ac")

        self.flow_data[CONF_IP_ADDRESS] = ip_address
        self.flow_data[CONF_MAC] = normalized_mac
        self.flow_data[CONF_DEVICE_TYPE] = detected_device_type
        self.context["title_placeholders"] = {
            "name": f"{DEFAULT_DEVICE_NAME_PREFIX} {formatted_mac}"
        }
        return await self.async_step_dhcp_confirm()

    async def async_step_dhcp_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm setup of a DHCP-discovered Samsung AC unit."""
        if user_input is not None:
            if self.flow_data.get(CONF_DEVICE_TYPE) == DEVICE_TYPE_SAMSUNG_8888:
                return await self.async_step_samsung_8888()
            return await self.async_step_samsung_2878()

        self._set_confirm_only()
        mac_raw = str(self.flow_data.get(CONF_MAC, ""))
        mac_display = dr.format_mac(mac_raw).upper() if mac_raw else ""
        return self.async_show_form(
            step_id="dhcp_confirm",
            description_placeholders={
                "ip_address": str(self.flow_data.get(CONF_IP_ADDRESS, "")),
                "mac": mac_display,
                "device_type": str(
                    self.flow_data.get(CONF_DEVICE_TYPE, DEVICE_TYPE_SAMSUNG_2878)
                ),
            },
        )
