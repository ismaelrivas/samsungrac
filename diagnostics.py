"""Diagnostics support for climate_ip."""

from dataclasses import asdict
import re
from typing import TYPE_CHECKING, Any, Final, Protocol, cast, runtime_checkable

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_MAC
from homeassistant.core import HomeAssistant

from .coordinator import SamsungClimateCoordinator
from .helpers import (
    _can_use_icmp_privileged,
    async_get_network_diagnostics,
    get_last_network_diagnostic,
)

if TYPE_CHECKING:
    from . import ClimateIPConfigEntry

KEY_MAIN_DEVICE: Final = "main"
REDACTED_TOKEN: Final = "**REDACTED**"
ATTR_OPTION_CODE: Final = "AC_ADD2_OPTIONCODE"

OPTION_CODE_FLAGS: Final[tuple[tuple[str, int, bool], ...]] = (
    ("egypt", 1, False),
    ("spi", 2, False),
    ("fahrenheit", 4, False),
    ("turbo_softcool", 8, False),
    ("ecorun_heat", 16, False),
    ("quiet", 32, False),
    ("heater", 64, True),
    ("color_of_wind", 128, False),
    ("cold_area", 256, False),
    ("energy_simulator", 512, False),
    ("lr_swing", 1024, False),
    ("humid_sensor", 2048, False),
    ("ecorun_cool", 4096, False),
    ("dlight_cool", 8192, False),
    ("power_consumption", 16384, False),
    ("inverter", 32768, False),
)

# Keys containing sensitive data that must be redacted from diagnostic payloads.
# Kept in sync with helpers.mask_sensitive_data — any new sensitive field should
# be added to BOTH lists.
TO_REDACT: set[str] = {
    "token",
    "mac",
    "ip_address",
    "host",
    "unique_id",
    "password",
    "uuid",
    "duid",
    "DUID",  # Samsung uses uppercase in some protocol responses
    "Authorization",
    "DeviceToken",
    "access_token",
    "refresh_token",
    "serial_number",  # Future-proofing: Samsung REST API may expose this
    "serialNumber",  # Samsung camelCase variant
    "cert",
}

# Regex to detect 12-char hex DUID or 17-char colon/dash MAC addresses
RE_MAC_DUID = re.compile(
    r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b|\b[0-9A-Fa-f]{12}\b"
)


@runtime_checkable
class DiagnosticController(Protocol):
    """Protocol for controllers providing diagnostic data."""

    @property
    def connection_diagnostics(self) -> dict[str, Any]:
        """Return connection telemetry diagnostics."""

    def get_diagnostics(self) -> dict[str, Any]:
        """Return diagnostic data."""

    @property
    def connection(self) -> Any:
        """Return the underlying connection."""


def _get_mac_threat_patterns(entry: ClimateIPConfigEntry) -> set[str]:
    """Extract MAC address and DUID variants to build threat patterns for substring redaction."""
    patterns: set[str] = set()

    # Retrieve explicit MAC configuration values securely
    raw_mac = entry.data.get(CONF_MAC)
    candidates: list[str] = []

    if isinstance(raw_mac, str):
        candidates.append(raw_mac)

    # Also inspect title and unique_id for embedded MAC patterns
    for item in (entry.title, entry.unique_id):
        if isinstance(item, str):
            candidates.extend(RE_MAC_DUID.findall(item))

    for candidate in candidates:
        stripped = candidate.strip()
        clean = stripped.replace(":", "").replace("-", "")
        if len(clean) == 12:
            patterns.add(clean.lower())
            patterns.add(clean.upper())
            formatted_colon = ":".join(clean[i : i + 2] for i in range(0, 12, 2))
            formatted_dash = "-".join(clean[i : i + 2] for i in range(0, 12, 2))
            patterns.add(formatted_colon.lower())
            patterns.add(formatted_colon.upper())
            patterns.add(formatted_dash.lower())
            patterns.add(formatted_dash.upper())
        elif len(stripped) > 5:
            patterns.add(stripped.lower())
            patterns.add(stripped.upper())

    return {p for p in patterns if p}


def _deep_redact_substrings(val: Any, threat_patterns: set[str]) -> Any:
    """Recursively traverse data structures and redact threat patterns embedded in strings."""
    if not threat_patterns:
        return val

    # Sort patterns by length descending so longer MAC formats are replaced first
    # and filter out any empty strings to prevent infinite loops during find()
    sorted_patterns = [p for p in sorted(threat_patterns, key=len, reverse=True) if p]

    if isinstance(val, str):
        result = val
        for pattern in sorted_patterns:
            target_len = len(pattern)
            target_lower = pattern.lower()
            res_lower = result.lower()
            start = 0
            chunks: list[str] = []
            while True:
                idx = res_lower.find(target_lower, start)
                if idx == -1:
                    chunks.append(result[start:])
                    break
                chunks.append(result[start:idx])
                chunks.append(REDACTED_TOKEN)
                start = idx + target_len
            result = "".join(chunks)
        return result

    if isinstance(val, dict):
        return {k: _deep_redact_substrings(v, threat_patterns) for k, v in val.items()}

    if isinstance(val, list):
        return [_deep_redact_substrings(v, threat_patterns) for v in val]

    if isinstance(val, tuple):
        return tuple(_deep_redact_substrings(v, threat_patterns) for v in val)

    return val


def _extract_controller_diagnostics(controller: DiagnosticController) -> dict[str, Any]:
    """Safely extract connection telemetry diagnostics strictly enforcing the Protocol."""
    try:
        return controller.connection_diagnostics
    except AttributeError:
        pass

    try:
        return controller.get_diagnostics()
    except AttributeError:
        pass

    try:
        return cast(dict[str, Any], controller.connection.get_diagnostics())
    except AttributeError:
        return {}


def _extract_raw_device_state(coordinator: SamsungClimateCoordinator) -> dict[str, Any]:
    """Extract raw payload/state representation of the AC unit."""
    devices_state: dict[str, Any] = {}

    devices = getattr(coordinator, "devices", None)
    if isinstance(devices, dict):
        for device_id, device in devices.items():
            st = getattr(device, "raw_state", None) or getattr(
                device, "device_state", None
            )
            if st is not None:
                devices_state[device_id] = st

    if not devices_state:
        ctrl = coordinator.controller
        st = (
            getattr(ctrl, "raw_state", None)
            or getattr(ctrl, "device_state", None)
            or getattr(ctrl, "last_poll_data", None)
        )
        if st is not None:
            devices_state[KEY_MAIN_DEVICE] = st

    return devices_state


def decode_option_code(raw_code: Any) -> dict[str, Any] | None:
    """Decode AC_ADD2_OPTIONCODE integer bitmask into boolean capability flags."""
    if raw_code is None or isinstance(raw_code, bool):
        return None
    try:
        code = int(str(raw_code).strip())
    except ValueError:
        return None
    if code < 0:
        return None

    flags = {
        name: (not bool(code & mask)) if inverted else bool(code & mask)
        for name, mask, inverted in OPTION_CODE_FLAGS
    }
    return {"raw": code, "flags": flags}


def _extract_decoded_option_code(
    last_poll: Any, raw_state: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    """Locate and decode AC_ADD2_OPTIONCODE from poll or raw device state payloads."""
    if (
        isinstance(last_poll, dict)
        and ATTR_OPTION_CODE in last_poll
        and (decoded := decode_option_code(last_poll[ATTR_OPTION_CODE])) is not None
    ):
        return decoded

    if isinstance(raw_state, dict):
        if (
            ATTR_OPTION_CODE in raw_state
            and (decoded := decode_option_code(raw_state[ATTR_OPTION_CODE])) is not None
        ):
            return decoded
        for state_dict in raw_state.values():
            if (
                isinstance(state_dict, dict)
                and ATTR_OPTION_CODE in state_dict
                and (decoded := decode_option_code(state_dict[ATTR_OPTION_CODE]))
                is not None
            ):
                return decoded

    return None


async def async_get_config_entry_diagnostics(  # noqa: C901
    hass: HomeAssistant, entry: ClimateIPConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""

    # Retrieve coordinator(s) from runtime_data
    entry_data = getattr(entry, "runtime_data", None)  # pragma: no mutate

    filtered_entry_data: dict[str, Any] = {
        "title": entry.title,
        "domain": entry.domain,
        "unique_id": entry.unique_id,
        "data": dict(entry.data),
        "options": dict(entry.options),
    }

    diagnostics_data: dict[str, Any] = {
        "entry": filtered_entry_data,
        "bootstrapping": {
            "total_devices_discovered": getattr(
                entry_data, "discovered_devices_count", 0
            ),
            "skipped_devices_missing_info": getattr(
                entry_data, "skipped_devices_count", 0
            ),
            "active_entities": (
                len(entities)
                if (entities := getattr(entry_data, "entities", None)) is not None
                and isinstance(entities, list | set | dict)
                else 0
            ),
        },
        "connection_telemetry": {},
        "raw_device_state": {},
    }

    if isinstance(entry_data, SamsungClimateCoordinator):
        if entry_data.data:
            diagnostics_data["coordinator_data"] = asdict(entry_data.data)
        state_attrs = getattr(entry_data.controller, "state_attributes", None)
        if state_attrs is not None:
            diagnostics_data["controller_state"] = state_attrs

        last_poll = getattr(entry_data.controller, "last_poll_data", None)
        if last_poll is not None:
            diagnostics_data["last_poll_response"] = last_poll

        conn_diag = _extract_controller_diagnostics(entry_data.controller)
        if conn_diag:
            diagnostics_data["connection_diagnostics"] = conn_diag
            diagnostics_data["connection_telemetry"] = conn_diag

        raw_state = _extract_raw_device_state(entry_data)
        if raw_state:
            diagnostics_data["raw_device_state"] = raw_state

        decoded_opt = _extract_decoded_option_code(last_poll, raw_state)
        if decoded_opt is not None:
            diagnostics_data["decoded_option_code"] = decoded_opt

    elif isinstance(entry_data, dict):
        diagnostics_data["coordinators"] = {}
        total_discovered = 0
        total_skipped = 0
        total_entities = 0

        for device_id, coordinator in entry_data.items():
            if isinstance(coordinator, SamsungClimateCoordinator):
                coordinator_diag: dict[str, Any] = {}

                state_attrs = getattr(coordinator.controller, "state_attributes", None)
                if state_attrs is not None:
                    coordinator_diag["controller_state"] = state_attrs

                last_poll = getattr(coordinator.controller, "last_poll_data", None)
                if last_poll is not None:
                    coordinator_diag["last_poll_response"] = last_poll

                conn_diag = _extract_controller_diagnostics(coordinator.controller)
                if conn_diag:
                    coordinator_diag["connection_diagnostics"] = conn_diag

                if coordinator.data:
                    coordinator_diag["coordinator_data"] = asdict(coordinator.data)

                coord_raw_state = _extract_raw_device_state(coordinator)
                decoded_opt = _extract_decoded_option_code(last_poll, coord_raw_state)
                if decoded_opt is not None:
                    coordinator_diag["decoded_option_code"] = decoded_opt

                diagnostics_data["coordinators"][device_id] = coordinator_diag

                total_discovered += getattr(coordinator, "discovered_devices_count", 1)
                total_skipped += getattr(coordinator, "skipped_devices_count", 0)
                entities = getattr(coordinator, "entities", None)
                if entities is not None and isinstance(entities, list | set | dict):
                    total_entities += len(entities)

        diagnostics_data["bootstrapping"]["total_devices_discovered"] = total_discovered
        diagnostics_data["bootstrapping"]["skipped_devices_missing_info"] = (
            total_skipped
        )
        diagnostics_data["bootstrapping"]["active_entities"] = total_entities

    # Determine target host for active probe and runtime telemetry lookup
    target_host: str | None = entry.data.get("host") or entry.data.get("ip_address")
    if not target_host:
        target_host = entry.options.get("host") or entry.options.get("ip_address")
    if not target_host and isinstance(entry_data, SamsungClimateCoordinator):
        ctrl = entry_data.controller
        target_host = (
            getattr(ctrl, "ip_address", None)
            or getattr(ctrl, "host", None)
            or getattr(getattr(ctrl, "_cfg", None), "host", None)
        )
    elif not target_host and isinstance(entry_data, dict):
        for coordinator in entry_data.values():
            if isinstance(coordinator, SamsungClimateCoordinator):
                ctrl = coordinator.controller
                target_host = (
                    getattr(ctrl, "ip_address", None)
                    or getattr(ctrl, "host", None)
                    or getattr(getattr(ctrl, "_cfg", None), "host", None)
                )
                if target_host:
                    break

    # Extract historical runtime ICMP telemetry
    last_runtime_check: dict[str, Any] | None = None
    if "connection_diagnostics" in diagnostics_data:
        last_runtime_check = diagnostics_data["connection_diagnostics"].get(
            "network_reachability"
        )
    if not last_runtime_check and "coordinators" in diagnostics_data:
        for coord_diag in diagnostics_data["coordinators"].values():
            conn_diag = coord_diag.get("connection_diagnostics", {})
            if "network_reachability" in conn_diag:
                last_runtime_check = conn_diag["network_reachability"]
                break
    if not last_runtime_check and target_host:
        last_runtime_check = get_last_network_diagnostic(target_host)

    # Perform on-demand live active probe with quick 1.0s timeout
    active_probe: dict[str, Any]
    if target_host:
        active_probe = await async_get_network_diagnostics(
            target_host, ping_timeout=1.0
        )
    else:
        active_probe = {
            "is_reachable": None,
            "status": "no_host_configured",
        }

    diagnostics_data["network_diagnostics"] = {
        "privileged_probe_support": _can_use_icmp_privileged(),
        "last_runtime_check": last_runtime_check
        or {
            "is_reachable": None,
            "status": "not_recorded",
        },
        "active_probe": active_probe,
    }

    # Apply Home Assistant's native async_redact_data to recursively clean
    # the entire diagnostic tree (including nested YAML dictionaries or raw responses).
    redacted_data = async_redact_data(diagnostics_data, TO_REDACT)

    # Apply deep substring walker to redact embedded MAC / DUID patterns from strings
    threat_patterns = _get_mac_threat_patterns(entry)
    return cast(dict[str, Any], _deep_redact_substrings(redacted_data, threat_patterns))
