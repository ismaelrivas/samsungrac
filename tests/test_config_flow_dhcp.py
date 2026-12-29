# pylint: disable=protected-access,line-too-long
"""Tests for DHCP discovery, ignored devices, and manual flow coordination."""

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.climate_ip.config_flow import ClimateIpConfigFlow
from custom_components.climate_ip.config_flow_dhcp import (
    _async_tcp_port_open,
    async_probe_samsung_device_type,
)
from custom_components.climate_ip.const import (
    CONF_DEVICE_TYPE,
    DEVICE_TYPE_SAMSUNG_2878,
    DEVICE_TYPE_SAMSUNG_8888,
    DOMAIN,
    PORT_SAMSUNG_2878,
    PORT_SAMSUNG_8888,
)
from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_IGNORE,
    SOURCE_USER,
    ConfigEntryState,
)
from homeassistant.const import CONF_IP_ADDRESS, CONF_MAC, CONF_TOKEN
from homeassistant.data_entry_flow import AbortFlow, FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo


def _make_writer(*, wait_closed_error: Exception | None = None) -> MagicMock:
    """Create a minimal mock StreamWriter."""
    writer = MagicMock()
    writer.close = MagicMock()
    if wait_closed_error is not None:
        writer.wait_closed = AsyncMock(side_effect=wait_closed_error)
    else:
        writer.wait_closed = AsyncMock(return_value=None)
    return writer


def _make_flow(
    entries: list[Any] | None = None,
    *,
    source: str = SOURCE_DHCP,
    in_progress: list[dict[str, Any]] | None = None,
    flow_id: str = "flow_current",
) -> tuple[ClimateIpConfigFlow, dict[str, dict[str, Any]]]:
    """Create a ClimateIpConfigFlow wired to realistic Core config_entries state."""
    flow = ClimateIpConfigFlow()
    flow.flow_id = flow_id
    flow.handler = DOMAIN
    flow.hass = MagicMock()
    flow.context = {"source": source}
    flow.flow_data = {}

    entry_list = list(entries or [])
    entry_data_by_id: dict[str, dict[str, Any]] = {
        e.entry_id: dict(e.data) for e in entry_list
    }
    progress_list = list(in_progress or [])

    def _async_entries(
        _domain: str | None = None, include_ignore: bool = False
    ) -> list[MockConfigEntry]:
        return [
            e
            for e in entry_list
            if include_ignore or getattr(e, "source", None) != SOURCE_IGNORE
        ]

    flow.hass.config_entries.async_entries.side_effect = _async_entries
    flow.hass.config_entries.async_entry_for_domain_unique_id.side_effect = (
        lambda _domain, uid: next((e for e in entry_list if e.unique_id == uid), None)
    )

    def _update_entry(
        entry: MockConfigEntry, *, data: dict[str, Any] | None = None
    ) -> bool:
        if data is None or entry_data_by_id.get(entry.entry_id) == dict(data):
            return False
        entry_data_by_id[entry.entry_id] = dict(data)
        return True

    flow.hass.config_entries.async_update_entry.side_effect = _update_entry

    def _progress_by_handler(
        _handler: str,
        include_uninitialized: bool = False,
        match_context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        _ = include_uninitialized
        if not match_context:
            return list(progress_list)
        return [
            item
            for item in progress_list
            if all(
                item.get("context", {}).get(k) == v for k, v in match_context.items()
            )
        ]

    flow.hass.config_entries.flow.async_progress_by_handler.side_effect = (
        _progress_by_handler
    )
    return flow, entry_data_by_id


@pytest.mark.asyncio
async def test_async_tcp_port_open_variants() -> None:
    """Verify _async_tcp_port_open handles success, wait_closed errors, OSError, and TimeoutError."""
    ok_writer = _make_writer()
    with (
        patch(
            "asyncio.open_connection",
            new_callable=AsyncMock,
            return_value=(MagicMock(), ok_writer),
        ) as mock_open,
        patch("asyncio.timeout", wraps=asyncio.timeout) as mock_timeout,
    ):
        assert await _async_tcp_port_open("192.0.2.10", PORT_SAMSUNG_2878) is True
    mock_open.assert_awaited_once_with("192.0.2.10", PORT_SAMSUNG_2878)
    assert [c.args for c in mock_timeout.call_args_list] == [(2.0,), (0.5,)]
    ok_writer.close.assert_called_once_with()
    ok_writer.wait_closed.assert_awaited_once_with()

    for close_err in (OSError("reset on close"), TimeoutError("close timeout")):
        noisy_writer = _make_writer(wait_closed_error=close_err)
        with patch(
            "asyncio.open_connection",
            new_callable=AsyncMock,
            return_value=(MagicMock(), noisy_writer),
        ):
            assert await _async_tcp_port_open("192.0.2.10", PORT_SAMSUNG_2878) is True
        noisy_writer.close.assert_called_once_with()
        noisy_writer.wait_closed.assert_awaited_once_with()

    with patch(
        "asyncio.open_connection",
        new_callable=AsyncMock,
        side_effect=OSError("connection refused"),
    ):
        assert await _async_tcp_port_open("192.0.2.10", PORT_SAMSUNG_2878) is False

    with patch(
        "asyncio.open_connection",
        new_callable=AsyncMock,
        side_effect=TimeoutError,
    ):
        assert await _async_tcp_port_open("192.0.2.10", PORT_SAMSUNG_2878) is False

    with (
        patch(
            "asyncio.open_connection",
            new_callable=AsyncMock,
            side_effect=asyncio.CancelledError,
        ),
        pytest.raises(asyncio.CancelledError),
    ):
        await _async_tcp_port_open("192.0.2.10", PORT_SAMSUNG_2878)


@pytest.mark.asyncio
async def test_async_probe_samsung_device_type() -> None:
    """Verify port probing precedence: 2878 first, then 8888, else None."""
    with patch(
        "custom_components.climate_ip.config_flow_dhcp._async_tcp_port_open",
        new_callable=AsyncMock,
        side_effect=lambda _ip, port: port in (PORT_SAMSUNG_2878, PORT_SAMSUNG_8888),
    ) as mock_port_open:
        assert (
            await async_probe_samsung_device_type("192.0.2.10")
            == DEVICE_TYPE_SAMSUNG_2878
        )
    assert mock_port_open.await_args_list == [
        call("192.0.2.10", PORT_SAMSUNG_2878),
        call("192.0.2.10", PORT_SAMSUNG_8888),
    ]

    with patch(
        "custom_components.climate_ip.config_flow_dhcp._async_tcp_port_open",
        new_callable=AsyncMock,
        side_effect=lambda _ip, port: port == PORT_SAMSUNG_8888,
    ) as mock_port_open:
        assert (
            await async_probe_samsung_device_type("192.0.2.11")
            == DEVICE_TYPE_SAMSUNG_8888
        )
    assert mock_port_open.await_args_list == [
        call("192.0.2.11", PORT_SAMSUNG_2878),
        call("192.0.2.11", PORT_SAMSUNG_8888),
    ]

    with patch(
        "custom_components.climate_ip.config_flow_dhcp._async_tcp_port_open",
        new_callable=AsyncMock,
        return_value=False,
    ) as mock_port_open:
        assert await async_probe_samsung_device_type("192.0.2.12") is None
    assert mock_port_open.await_args_list == [
        call("192.0.2.12", PORT_SAMSUNG_2878),
        call("192.0.2.12", PORT_SAMSUNG_8888),
    ]


@pytest.mark.asyncio
async def test_dhcp_invalid_or_missing_identity() -> None:
    """Missing IP, missing MAC, or separator-only MAC must abort immediately."""
    flow, _ = _make_flow()

    for bad_info in (
        DhcpServiceInfo(ip="", hostname="samsung-ac", macaddress="f8042e000001"),
        DhcpServiceInfo(ip="192.0.2.10", hostname="samsung-ac", macaddress=""),
        MagicMock(ip="192.0.2.10", macaddress="---"),
    ):
        res = await flow.async_step_dhcp(bad_info)
        assert res["type"] == FlowResultType.ABORT
        assert res["reason"] == "no_mac_address_found"


@pytest.mark.asyncio
async def test_dhcp_moved_to_new_ip_updates_and_reloads() -> None:
    """Already-configured same IP skips reload; moved devices update IP and reload without probing."""
    same_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="F8042E000001",
        data={CONF_IP_ADDRESS: "192.0.2.10", CONF_MAC: "F8042E000001"},
        state=ConfigEntryState.LOADED,
    )
    same_flow, same_data_map = _make_flow([same_entry], source=SOURCE_DHCP)

    same_info = DhcpServiceInfo(
        ip="192.0.2.10", hostname="samsung-ac", macaddress="f8042e000001"
    )
    with (
        patch(
            "custom_components.climate_ip.config_flow_dhcp.async_probe_samsung_device_type",
            new_callable=AsyncMock,
        ) as mock_probe,
        pytest.raises(AbortFlow, match="already_configured"),
    ):
        await same_flow.async_step_dhcp(same_info)

    mock_probe.assert_not_awaited()
    assert same_data_map[same_entry.entry_id][CONF_IP_ADDRESS] == "192.0.2.10"
    same_flow.hass.config_entries.async_schedule_reload.assert_not_called()

    non_str_uid = SimpleNamespace(
        entry_id="legacy_non_str", unique_id=12345, data={}, source=SOURCE_USER
    )
    unrelated = MockConfigEntry(
        domain=DOMAIN,
        unique_id="001122334455",
        data={CONF_IP_ADDRESS: "192.0.2.99", CONF_MAC: "001122334455"},
    )
    for uid, extra_data, dhcp_mac, new_ip in (
        ("F8042E000001", {}, "f8042e000001", "192.0.2.50"),
        ("f4:7b:5e:00:00:03", {}, "f47b5e000003", "192.0.2.51"),
        (
            "mim-uuid-1234",
            {CONF_MAC: "84:25:DB:00:00:04"},
            "8425db000004",
            "192.0.2.52",
        ),
    ):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=uid,
            data={CONF_IP_ADDRESS: "192.0.2.10", **extra_data},
            state=ConfigEntryState.LOADED,
        )
        flow, data_map = _make_flow([non_str_uid, unrelated, entry], source=SOURCE_DHCP)

        service_info = DhcpServiceInfo(
            ip=new_ip, hostname="samsung-ac", macaddress=dhcp_mac
        )
        with (
            patch(
                "custom_components.climate_ip.config_flow_dhcp.async_probe_samsung_device_type",
                new_callable=AsyncMock,
            ) as mock_probe,
            pytest.raises(AbortFlow, match="already_configured"),
        ):
            await flow.async_step_dhcp(service_info)

        mock_probe.assert_not_awaited()
        assert flow.unique_id == uid
        assert data_map[entry.entry_id][CONF_IP_ADDRESS] == new_ip
        flow.hass.config_entries.async_schedule_reload.assert_called_once_with(
            entry.entry_id
        )


@pytest.mark.asyncio
async def test_dhcp_ignored_device_aborts_without_mutating_or_probing() -> None:
    """Ignored entries must abort DHCP discovery cleanly without updating IP or probing."""
    for ignored_uid in ("F8042E000001", "f8:04:2e:00:00:01"):
        ignored_entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=ignored_uid,
            data={},
            source=SOURCE_IGNORE,
        )
        flow, _ = _make_flow([ignored_entry], source=SOURCE_DHCP)

        service_info = DhcpServiceInfo(
            ip="192.0.2.10", hostname="samsung-ac", macaddress="f8042e000001"
        )
        with (
            patch(
                "custom_components.climate_ip.config_flow_dhcp.async_probe_samsung_device_type",
                new_callable=AsyncMock,
            ) as mock_probe,
            pytest.raises(AbortFlow, match="already_configured"),
        ):
            await flow.async_step_dhcp(service_info)

        mock_probe.assert_not_awaited()
        assert flow.unique_id == ignored_uid
        flow.hass.config_entries.async_update_entry.assert_not_called()
        flow.hass.config_entries.async_schedule_reload.assert_not_called()


@pytest.mark.asyncio
async def test_manual_setup_replaces_ignored_device() -> None:
    """Manual SOURCE_USER setup can configure a previously ignored device."""
    ignored_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="f8:04:2e:00:00:01",
        data={},
        source=SOURCE_IGNORE,
    )
    flow, _ = _make_flow([ignored_entry], source=SOURCE_USER)
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_IP_ADDRESS: "192.0.2.10",
        CONF_TOKEN: "valid_tok",
    }

    err = await flow._async_resolve_mac_and_set_unique_id(
        "192.0.2.10", "F8:04:2E:00:00:01"
    )
    assert err is None
    assert flow.unique_id == "f8:04:2e:00:00:01"

    with patch.object(
        flow,
        "async_create_entry",
        side_effect=lambda **kw: {"type": FlowResultType.CREATE_ENTRY, **kw},
    ):
        res = await flow._create_entry()
    assert res["type"] == FlowResultType.CREATE_ENTRY


@pytest.mark.asyncio
async def test_dhcp_new_device_2878_and_8888_and_second_setup_aborts() -> None:
    """New 2878/8888 DHCP discoveries create entries and a second setup aborts."""
    # 1. Port 2878 flow -> confirm -> create_entry
    flow_2878, _ = _make_flow(source=SOURCE_DHCP)
    dhcp_2878 = DhcpServiceInfo(
        ip="192.0.2.10",
        hostname="samsung-ac",
        macaddress="f8042e000002",
    )
    with patch(
        "custom_components.climate_ip.config_flow_dhcp.async_probe_samsung_device_type",
        new_callable=AsyncMock,
        return_value=DEVICE_TYPE_SAMSUNG_2878,
    ) as mock_probe_2878:
        res = await flow_2878.async_step_dhcp(dhcp_2878)
    mock_probe_2878.assert_awaited_once_with("192.0.2.10")

    assert res["type"] == FlowResultType.FORM
    assert res["step_id"] == "dhcp_confirm"
    assert res["description_placeholders"] == {
        "ip_address": "192.0.2.10",
        "mac": "F8:04:2E:00:00:02",
        "device_type": DEVICE_TYPE_SAMSUNG_2878,
    }
    assert flow_2878.context["title_placeholders"] == {
        "name": "Samsung AC F8:04:2E:00:00:02"
    }

    with patch.object(
        flow_2878,
        "async_step_samsung_2878",
        new_callable=AsyncMock,
        return_value={
            "type": FlowResultType.CREATE_ENTRY,
            "data": {CONF_MAC: "F8042E000002"},
        },
    ) as mock_2878:
        res_next = await flow_2878.async_step_dhcp_confirm({})
    assert res_next["type"] == FlowResultType.CREATE_ENTRY
    mock_2878.assert_awaited_once_with()

    # Second setup of the same configured device aborts for both DHCP and manual USER
    configured_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="F8042E000002",
        data={CONF_IP_ADDRESS: "192.0.2.10", CONF_MAC: "F8042E000002"},
        source=SOURCE_DHCP,
        state=ConfigEntryState.LOADED,
    )
    second_dhcp, _ = _make_flow([configured_entry], source=SOURCE_DHCP)
    with pytest.raises(AbortFlow, match="already_configured"):
        await second_dhcp.async_step_dhcp(dhcp_2878)

    second_manual, _ = _make_flow([configured_entry], source=SOURCE_USER)
    with pytest.raises(AbortFlow, match="already_configured"):
        await second_manual._async_resolve_mac_and_set_unique_id(
            "192.0.2.10", "F8:04:2E:00:00:02"
        )

    # 2. Port 8888 flow -> confirm
    flow_8888, _ = _make_flow(source=SOURCE_DHCP)
    with patch(
        "custom_components.climate_ip.config_flow_dhcp.async_probe_samsung_device_type",
        new_callable=AsyncMock,
        return_value=DEVICE_TYPE_SAMSUNG_8888,
    ) as mock_probe_8888:
        res_8888 = await flow_8888.async_step_dhcp(
            DhcpServiceInfo(
                ip="192.0.2.11",
                hostname="samsung-ac-new",
                macaddress="5cf6dc000005",
            )
        )
    mock_probe_8888.assert_awaited_once_with("192.0.2.11")
    assert res_8888["type"] == FlowResultType.FORM
    assert res_8888["step_id"] == "dhcp_confirm"
    assert res_8888["description_placeholders"] == {
        "ip_address": "192.0.2.11",
        "mac": "5C:F6:DC:00:00:05",
        "device_type": DEVICE_TYPE_SAMSUNG_8888,
    }

    with patch.object(
        flow_8888,
        "async_step_samsung_8888",
        new_callable=AsyncMock,
        return_value={"type": FlowResultType.FORM, "step_id": "samsung_8888"},
    ) as mock_8888:
        res_next_8888 = await flow_8888.async_step_dhcp_confirm({})
    assert res_next_8888["step_id"] == "samsung_8888"
    mock_8888.assert_awaited_once_with()

    # 3. Empty flow_data fallback placeholders for dhcp_confirm
    empty_flow, _ = _make_flow(source=SOURCE_DHCP)
    res_empty = await empty_flow.async_step_dhcp_confirm()
    assert res_empty["type"] == FlowResultType.FORM
    assert res_empty["step_id"] == "dhcp_confirm"
    assert res_empty["description_placeholders"] == {
        "ip_address": "",
        "mac": "",
        "device_type": DEVICE_TYPE_SAMSUNG_2878,
    }

    # 4. Incoming SOURCE_DHCP while another SOURCE_DHCP or SOURCE_USER is in progress aborts
    for active in (
        {
            "flow_id": "dhcp_pending_1",
            "context": {"source": SOURCE_DHCP, "unique_id": "F8042E000001"},
        },
        {
            "flow_id": "user_flow_0",
            "context": {"source": SOURCE_USER, "unique_id": "F8042E000001"},
        },
    ):
        dhcp_flow, _ = _make_flow(
            source=SOURCE_DHCP, in_progress=[active], flow_id="dhcp_flow_2"
        )
        with pytest.raises(AbortFlow, match="already_in_progress"):
            await dhcp_flow.async_step_dhcp(
                DhcpServiceInfo(
                    ip="192.0.2.10",
                    hostname="samsung-ac",
                    macaddress="f8042e000001",
                )
            )


@pytest.mark.asyncio
async def test_dhcp_not_samsung_ac_and_is_matching_dedup() -> None:
    """Unresponsive candidates abort cleanly, and duplicate DHCP flows match by MAC."""
    flow, _ = _make_flow(source=SOURCE_DHCP)

    with patch(
        "custom_components.climate_ip.config_flow_dhcp.async_probe_samsung_device_type",
        new_callable=AsyncMock,
        return_value=None,
    ) as mock_probe:
        res = await flow.async_step_dhcp(
            DhcpServiceInfo(
                ip="192.0.2.77", hostname="phone", macaddress="f8042e000006"
            )
        )
    mock_probe.assert_awaited_once_with("192.0.2.77")
    assert res["type"] == FlowResultType.ABORT
    assert res["reason"] == "not_samsung_ac"

    other, _ = _make_flow(source=SOURCE_DHCP)
    flow.flow_data = {CONF_MAC: "F8042E000006", CONF_IP_ADDRESS: "192.0.2.77"}
    other.flow_data = {CONF_MAC: "f8042e000006", CONF_IP_ADDRESS: "192.0.2.78"}
    assert flow.is_matching(other) is True


@pytest.mark.asyncio
async def test_manual_user_consumes_pending_dhcp_discovery_and_concurrency_guards() -> (
    None
):
    """Manual SOURCE_USER consumes pending DHCP discovery only at completion; other overlaps abort."""
    pending_dhcp = {
        "flow_id": "dhcp_pending_1",
        "context": {"source": SOURCE_DHCP, "unique_id": "F8042E000001"},
    }

    # 1. Pending DHCP + manual SOURCE_USER completes and aborts pending DHCP on entry creation
    manual_flow, _ = _make_flow(
        source=SOURCE_USER, in_progress=[pending_dhcp], flow_id="user_flow_1"
    )
    manual_flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_IP_ADDRESS: "192.0.2.10",
        CONF_TOKEN: "manual_tok",
    }

    err = await manual_flow._async_resolve_mac_and_set_unique_id(
        "192.0.2.10", "F8:04:2E:00:00:01"
    )
    assert err is None
    manual_flow.hass.config_entries.flow.async_abort.assert_not_called()

    # Even when final_unique_id becomes a MIM-H03 UUID while CONF_MAC matches pending DHCP
    manual_flow.flow_data["unique_id"] = "mim-uuid-5555"
    with patch.object(
        manual_flow,
        "async_create_entry",
        side_effect=lambda **kw: {"type": FlowResultType.CREATE_ENTRY, **kw},
    ):
        res = await manual_flow._create_entry()

    assert res["type"] == FlowResultType.CREATE_ENTRY
    manual_flow.hass.config_entries.flow.async_abort.assert_called_once_with(
        "dhcp_pending_1"
    )

    # 2. Concurrent SOURCE_USER flows with same MAC must still abort with already_in_progress
    existing_user = {
        "flow_id": "user_flow_0",
        "context": {"source": SOURCE_USER, "unique_id": "F8042E000001"},
    }
    second_user, _ = _make_flow(
        source=SOURCE_USER,
        in_progress=[pending_dhcp, existing_user],
        flow_id="user_flow_2",
    )
    with pytest.raises(AbortFlow, match="already_in_progress"):
        await second_user._async_resolve_mac_and_set_unique_id(
            "192.0.2.10", "F8:04:2E:00:00:01"
        )
    second_user.hass.config_entries.flow.async_abort.assert_not_called()
