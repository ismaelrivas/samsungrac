# pylint: disable=protected-access,too-many-locals,line-too-long,too-many-statements,redefined-outer-name
"""Tests for ConfigFlowHelpersMixin in config_flow_helpers.py."""

import asyncio
import inspect
import os
import ssl
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.climate_ip.config_flow import ClimateIpConfigFlow
from custom_components.climate_ip.config_flow_helpers import _AUTH_FLOW_CACHE
from custom_components.climate_ip.connection_aiohttp import ConnectionAiohttp8888
from custom_components.climate_ip.const import (
    CONF_CERT,
    CONF_CONFIG_FILE,
    CONF_DEVICE_ID,
    CONF_DEVICE_TYPE,
    CONF_DISCOVERED_DEVICES,
    CONF_NAME,
    CONF_POLL_INTERVAL,
    CONFIG_DEVICE_NAME,
    DEVICE_TYPE_INTESISBOX,
    DEVICE_TYPE_MIM_H03,
    DEVICE_TYPE_SAMSUNG_2878,
    DEVICE_TYPE_SAMSUNG_8888,
    DEVICE_TYPE_SMARTTHINGS_DHW,
    DEVICE_TYPE_SMARTTHINGS_HVAC,
    DEVICE_TYPE_TO_CONFIG_FILE,
    DOMAIN,
    PORT_SAMSUNG_2878,
    PORT_SAMSUNG_8888,
)
from custom_components.climate_ip.exceptions import (
    AuthError,
    AuthTurnedOffError,
    CannotConnect,
    TokenAcquisitionError,
)
from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    SOURCE_USER,
)
from homeassistant.const import CONF_IP_ADDRESS, CONF_MAC, CONF_TOKEN
from homeassistant.data_entry_flow import AbortFlow, FlowResultType
from homeassistant.util.yaml import load_yaml


@pytest.fixture
def hass_mock():
    """Mock Home Assistant object."""
    return MagicMock()


@pytest.fixture
def auth_flow_cache():
    """Provide direct access to _AUTH_FLOW_CACHE and clean up after."""
    _AUTH_FLOW_CACHE.clear()
    yield _AUTH_FLOW_CACHE
    _AUTH_FLOW_CACHE.clear()


def _new_flow(hass_mock: MagicMock | None = None) -> ClimateIpConfigFlow:
    """Create a fresh ClimateIpConfigFlow instance with clean state."""
    flow = ClimateIpConfigFlow()
    if hass_mock is not None:
        flow.hass = hass_mock
    flow.flow_data = {}
    flow.acquirer = None
    flow.reauth_entry = None
    flow.task = None
    return flow


# -----------------------------------------------------------------------------
# 1. ARP & MAC Resolution Helpers
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cf_helpers_force_arp_update(hass_mock):
    """Test _async_force_arp_update opens connections to both ports and closes writers."""
    flow = _new_flow(hass_mock)

    mock_writer = AsyncMock()
    mock_writer.close = MagicMock()
    mock_writer.wait_closed = AsyncMock()

    with (
        patch(
            "asyncio.open_connection",
            new_callable=AsyncMock,
            return_value=(MagicMock(), mock_writer),
        ) as mock_open,
        patch("asyncio.wait_for", wraps=asyncio.wait_for) as mock_wait_for,
    ):
        await flow._async_force_arp_update("1.2.3.4")

        assert mock_open.call_count == 2
        called_args = {c.args for c in mock_open.call_args_list}
        assert called_args == {
            ("1.2.3.4", PORT_SAMSUNG_2878),
            ("1.2.3.4", PORT_SAMSUNG_8888),
        }
        assert mock_writer.close.call_count == 2
        assert mock_writer.wait_closed.call_count == 2
        assert mock_wait_for.call_count == 2
        for wait_call in mock_wait_for.call_args_list:
            assert len(wait_call.args) == 1
            assert wait_call.kwargs.get("timeout") == 0.5


@pytest.mark.asyncio
async def test_cf_helpers_passive_discovery_and_unique_id_alignment(hass_mock) -> None:
    """Cover _resolve_existing_unique_id_for_mac, _iter_matching_in_progress, and passive discovery abort hooks."""
    # 1. None hass and non-list guards for _async_current_entries and _async_in_progress
    no_hass_flow = _new_flow()
    assert (
        no_hass_flow._resolve_existing_unique_id_for_mac("F8042E000001")
        == "F8042E000001"
    )
    assert no_hass_flow._iter_matching_in_progress("F8042E000001") == []

    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_USER}
    with (
        patch.object(flow, "_async_current_entries", return_value=MagicMock()),
        patch.object(flow, "_async_in_progress", return_value=MagicMock()),
    ):
        assert (
            flow._resolve_existing_unique_id_for_mac("F8042E000001") == "F8042E000001"
        )
        assert flow._iter_matching_in_progress("F8042E000001") == []

    # 2. _resolve_existing_unique_id_for_mac aligns legacy colon-MAC entries and skips empties
    ignored_legacy = MockConfigEntry(
        domain=DOMAIN, unique_id="f8:04:2e:00:00:01", data={}
    )
    blank_entry = MockConfigEntry(domain=DOMAIN, unique_id="", data={})
    with patch.object(
        flow, "_async_current_entries", return_value=[blank_entry, ignored_legacy]
    ) as mock_current_entries:
        assert (
            flow._resolve_existing_unique_id_for_mac("F8042E000001")
            == "f8:04:2e:00:00:01"
        )
        assert (
            flow._resolve_existing_unique_id_for_mac("001122334455") == "001122334455"
        )
    assert mock_current_entries.call_args_list == [
        call(include_ignore=True),
        call(include_ignore=True),
    ]
    assert mock_current_entries.call_args.kwargs["include_ignore"] is True

    # 3. _iter_matching_in_progress filters malformed items and matches normalized MACs
    flow.flow_data = {CONF_MAC: "F8042E000001"}
    in_progress_items = [
        "not_a_dict",
        {"flow_id": "bad_ctx", "context": "not_a_dict"},
        {"flow_id": "missing_uid", "context": {"source": SOURCE_DHCP}},
        {"flow_id": "empty_uid", "context": {"source": SOURCE_DHCP, "unique_id": ""}},
        {
            "flow_id": "non_str_uid",
            "context": {"source": SOURCE_DHCP, "unique_id": 12345},
        },
        {
            "flow_id": "other_uid",
            "context": {"source": SOURCE_DHCP, "unique_id": "112233445566"},
        },
        {
            "flow_id": "dhcp_match",
            "context": {"source": SOURCE_DHCP, "unique_id": "f8:04:2e:00:00:01"},
        },
        {
            "flow_id": "",
            "context": {"source": SOURCE_DHCP, "unique_id": "F8042E000001"},
        },
        {
            "flow_id": "user_other",
            "context": {"source": SOURCE_USER, "unique_id": "F8042E000001"},
        },
    ]
    with patch.object(
        flow, "_async_in_progress", return_value=in_progress_items
    ) as mock_in_progress:
        matches = flow._iter_matching_in_progress("mim-uuid-1")
    assert [m["flow_id"] for m in matches] == ["dhcp_match", "", "user_other"]
    mock_in_progress.assert_called_once_with(include_uninitialized=True)
    assert mock_in_progress.call_args.kwargs["include_uninitialized"] is True

    norm_flow = _new_flow(hass_mock)
    with patch.object(
        norm_flow,
        "_async_in_progress",
        return_value=[
            {
                "flow_id": "uid_norm_match",
                "context": {"source": SOURCE_DHCP, "unique_id": "AA-BB:CC:DD:EE:FF"},
            }
        ],
    ):
        assert [
            m["flow_id"]
            for m in norm_flow._iter_matching_in_progress("aa:bb-cc:dd:ee:ff")
        ] == ["uid_norm_match"]

    non_str_mac_flow = _new_flow(hass_mock)
    non_str_mac_flow.flow_data = {CONF_MAC: 12345}
    with patch.object(non_str_mac_flow, "_async_in_progress", return_value=[]):
        assert non_str_mac_flow._iter_matching_in_progress("AABBCCDDEEFF") == []

    empty_uid_flow = _new_flow(hass_mock)
    with patch.object(
        empty_uid_flow,
        "_async_in_progress",
        return_value=[
            {
                "flow_id": "empty_uid",
                "context": {"source": SOURCE_DHCP, "unique_id": ""},
            }
        ],
    ):
        assert empty_uid_flow._iter_matching_in_progress("") == []

    # 4. _async_set_unique_id_for_flow coordinates SOURCE_USER / reauth / SOURCE_RECONFIGURE
    sentinel_entry = object()

    # 4a. SOURCE_USER + passive SOURCE_DHCP only -> bypasses progress lock & returns result
    user_passive_flow = _new_flow(hass_mock)
    user_passive_flow.context = {"source": SOURCE_USER}
    with (
        patch.object(
            user_passive_flow,
            "_async_in_progress",
            return_value=[
                {
                    "flow_id": "d_passive",
                    "context": {"source": SOURCE_DHCP, "unique_id": "AABBCCDDEEFF"},
                }
            ],
        ),
        patch.object(
            user_passive_flow,
            "async_set_unique_id",
            new_callable=AsyncMock,
            return_value=sentinel_entry,
        ) as mock_set_uid,
    ):
        res_user_passive = await user_passive_flow._async_set_unique_id_for_flow(
            "AABBCCDDEEFF"
        )
    assert res_user_passive is sentinel_entry
    mock_set_uid.assert_awaited_once_with("AABBCCDDEEFF", raise_on_progress=False)
    assert mock_set_uid.call_args.kwargs["raise_on_progress"] is False

    # 4b. SOURCE_USER + passive SOURCE_DHCP + non-blocking SOURCE_REAUTH -> bypasses lock
    user_reauth_flow = _new_flow(hass_mock)
    user_reauth_flow.context = {"source": SOURCE_USER}
    with (
        patch.object(
            user_reauth_flow,
            "_async_in_progress",
            return_value=[
                {
                    "flow_id": "d_passive",
                    "context": {"source": SOURCE_DHCP, "unique_id": "AABBCCDDEEFF"},
                },
                {
                    "flow_id": "r_nonblock",
                    "context": {"source": SOURCE_REAUTH, "unique_id": "AABBCCDDEEFF"},
                },
            ],
        ),
        patch.object(
            user_reauth_flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_uid,
    ):
        await user_reauth_flow._async_set_unique_id_for_flow("AABBCCDDEEFF")
    mock_set_uid.assert_awaited_once_with("AABBCCDDEEFF", raise_on_progress=False)
    assert mock_set_uid.call_args.kwargs["raise_on_progress"] is False

    # 4c. SOURCE_USER + passive SOURCE_DHCP + blocking SOURCE_USER -> raises on progress
    user_blocked_flow = _new_flow(hass_mock)
    user_blocked_flow.context = {"source": SOURCE_USER}
    with (
        patch.object(
            user_blocked_flow,
            "_async_in_progress",
            return_value=[
                {
                    "flow_id": "d_passive",
                    "context": {"source": SOURCE_DHCP, "unique_id": "AABBCCDDEEFF"},
                },
                {
                    "flow_id": "u_block",
                    "context": {"source": SOURCE_USER, "unique_id": "AABBCCDDEEFF"},
                },
            ],
        ),
        patch.object(
            user_blocked_flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_uid,
    ):
        await user_blocked_flow._async_set_unique_id_for_flow("AABBCCDDEEFF")
    mock_set_uid.assert_awaited_once_with("AABBCCDDEEFF")

    # 4d. SOURCE_USER + SOURCE_REAUTH only (no passive discovery) -> standard call
    user_no_passive_flow = _new_flow(hass_mock)
    user_no_passive_flow.context = {"source": SOURCE_USER}
    with (
        patch.object(
            user_no_passive_flow,
            "_async_in_progress",
            return_value=[
                {
                    "flow_id": "r_only",
                    "context": {"source": SOURCE_REAUTH, "unique_id": "AABBCCDDEEFF"},
                }
            ],
        ),
        patch.object(
            user_no_passive_flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_uid,
    ):
        await user_no_passive_flow._async_set_unique_id_for_flow("AABBCCDDEEFF")
    mock_set_uid.assert_awaited_once_with("AABBCCDDEEFF")

    # 4e. SOURCE_REAUTH with reauth_entry + passive SOURCE_DHCP -> bypasses lock
    reauth_passive_flow = _new_flow(hass_mock)
    reauth_passive_flow.context = {"source": SOURCE_REAUTH}
    reauth_passive_flow.reauth_entry = MockConfigEntry(
        domain=DOMAIN, unique_id="AABBCCDDEEFF", data={}
    )
    with (
        patch.object(
            reauth_passive_flow,
            "_async_in_progress",
            return_value=[
                {
                    "flow_id": "d_passive",
                    "context": {"source": SOURCE_DHCP, "unique_id": "AABBCCDDEEFF"},
                }
            ],
        ),
        patch.object(
            reauth_passive_flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_uid,
    ):
        await reauth_passive_flow._async_set_unique_id_for_flow("AABBCCDDEEFF")
    mock_set_uid.assert_awaited_once_with("AABBCCDDEEFF", raise_on_progress=False)
    assert mock_set_uid.call_args.kwargs["raise_on_progress"] is False

    # 4f. SOURCE_RECONFIGURE + passive SOURCE_DHCP -> bypasses lock & returns result
    reconf_flow = _new_flow(hass_mock)
    reconf_flow.context = {"source": SOURCE_RECONFIGURE}
    with (
        patch.object(
            reconf_flow,
            "_async_in_progress",
            return_value=[
                {
                    "flow_id": "d1",
                    "context": {"source": SOURCE_DHCP, "unique_id": "AABBCCDDEEFF"},
                }
            ],
        ),
        patch.object(
            reconf_flow,
            "async_set_unique_id",
            new_callable=AsyncMock,
            return_value=sentinel_entry,
        ) as mock_set_uid,
    ):
        res_reconf = await reconf_flow._async_set_unique_id_for_flow("AABBCCDDEEFF")
    assert res_reconf is sentinel_entry
    mock_set_uid.assert_awaited_once_with("AABBCCDDEEFF", raise_on_progress=False)
    assert mock_set_uid.call_args.kwargs["raise_on_progress"] is False

    # 4g. Non-user/non-reconfigure source (SOURCE_DHCP) + passive SOURCE_DHCP -> standard call
    dhcp_flow = _new_flow(hass_mock)
    dhcp_flow.context = {"source": SOURCE_DHCP}
    with (
        patch.object(
            dhcp_flow,
            "_async_in_progress",
            return_value=[
                {
                    "flow_id": "d_other",
                    "context": {"source": SOURCE_DHCP, "unique_id": "AABBCCDDEEFF"},
                }
            ],
        ),
        patch.object(
            dhcp_flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_uid,
    ):
        await dhcp_flow._async_set_unique_id_for_flow("AABBCCDDEEFF")
    mock_set_uid.assert_awaited_once_with("AABBCCDDEEFF")

    # Non-SOURCE_USER does not abort passive discoveries
    reconf_flow._abort_matching_passive_discoveries("AABBCCDDEEFF")
    hass_mock.config_entries.flow.async_abort.assert_not_called()

    # 5. _abort_matching_passive_discoveries only aborts DISCOVERY_SOURCES with valid flow_id
    with patch.object(flow, "_async_in_progress", return_value=in_progress_items):
        flow._abort_matching_passive_discoveries("mim-uuid-1")
    hass_mock.config_entries.flow.async_abort.assert_called_once_with("dhcp_match")


@pytest.mark.asyncio
async def test_cf_helpers_resolve_mac_and_set_unique_id(hass_mock):
    """Test _async_resolve_mac_and_set_unique_id across cache hit, ARP fallback, manual, failure, and reauth/reconfigure."""
    # 1. Cached MAC skips ARP
    flow = _new_flow(hass_mock)
    flow.context = {"source": "user"}
    with (
        patch(
            "custom_components.climate_ip.helpers.async_get_mac_address",
            new_callable=AsyncMock,
            return_value="00:11:22:33:44:55",
        ) as mock_get_mac,
        patch.object(
            flow, "_async_force_arp_update", new_callable=AsyncMock
        ) as mock_force_arp,
        patch.object(
            flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_id,
        patch.object(flow, "_abort_if_unique_id_configured") as mock_abort,
    ):
        result = await flow._async_resolve_mac_and_set_unique_id("1.1.1.1", None)
        assert result is None
        assert flow.flow_data[CONF_MAC] == "001122334455"
        assert "unique_id" not in flow.flow_data
        mock_force_arp.assert_not_called()
        mock_get_mac.assert_called_once_with("1.1.1.1")
        mock_set_id.assert_called_once_with("001122334455")
        mock_abort.assert_called_once()

    # 2. Forces ARP if initial discovery returns None
    flow = _new_flow(hass_mock)
    flow.context = {"source": "user"}
    with (
        patch(
            "custom_components.climate_ip.helpers.async_get_mac_address",
            new_callable=AsyncMock,
            side_effect=[None, "aa:bb:cc:11:22:33"],
        ) as mock_get_mac,
        patch.object(
            flow, "_async_force_arp_update", new_callable=AsyncMock
        ) as mock_force_arp,
        patch.object(
            flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_id,
        patch.object(flow, "_abort_if_unique_id_configured") as mock_abort,
    ):
        result = await flow._async_resolve_mac_and_set_unique_id("192.168.1.50", None)
        assert result is None
        assert flow.flow_data[CONF_MAC] == "AABBCC112233"
        mock_force_arp.assert_called_once_with("192.168.1.50")
        assert mock_get_mac.call_count == 2
        mock_get_mac.assert_has_calls([call("192.168.1.50"), call("192.168.1.50")])
        mock_set_id.assert_called_once_with("AABBCC112233")
        mock_abort.assert_called_once()

    # 3. MAC provided by user
    flow = _new_flow(hass_mock)
    flow.context = {"source": "user"}
    with (
        patch.object(
            flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_id,
        patch.object(flow, "_abort_if_unique_id_configured") as mock_abort,
    ):
        result = await flow._async_resolve_mac_and_set_unique_id(
            "1.1.1.1", "aa:bb:cc:dd:ee:ff"
        )
        assert result is None
        assert flow.flow_data[CONF_MAC] == "AABBCCDDEEFF"
        mock_set_id.assert_called_once_with("AABBCCDDEEFF")
        mock_abort.assert_called_once()

    # 4. Discovery failure returns mac_resolve_failed
    flow = _new_flow(hass_mock)
    flow.context = {"source": "user"}
    with (
        patch(
            "custom_components.climate_ip.helpers.async_get_mac_address",
            new_callable=AsyncMock,
            return_value=None,
        ) as mock_get_mac,
        patch.object(
            flow, "_async_force_arp_update", new_callable=AsyncMock
        ) as mock_force_arp,
        patch.object(
            flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_id,
    ):
        result = await flow._async_resolve_mac_and_set_unique_id("1.1.1.1", None)
        assert result == "mac_resolve_failed"
        mock_force_arp.assert_called_once_with("1.1.1.1")
        assert mock_get_mac.call_count == 2
        mock_set_id.assert_not_called()

    # 5. Reauth or SOURCE_RECONFIGURE skips _abort_if_unique_id_configured
    flow = _new_flow(hass_mock)
    with (
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_abort_if_unique_id_configured") as mock_abort,
    ):
        flow.reauth_entry = MagicMock()
        flow.context = {"source": "user"}
        await flow._async_resolve_mac_and_set_unique_id("1.1.1.1", "11:22:33:44:55:66")
        mock_abort.assert_not_called()

        flow.reauth_entry = None
        flow.context = {"source": SOURCE_RECONFIGURE}
        await flow._async_resolve_mac_and_set_unique_id("1.1.1.1", "11:22:33:44:55:66")
        mock_abort.assert_not_called()

    # 6. Legacy colon-MAC alignment stores candidate_uid in flow_data["unique_id"]
    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_USER}
    legacy_entry = MockConfigEntry(
        domain=DOMAIN, unique_id="aa:bb:cc:dd:ee:ff", data={}
    )
    with (
        patch.object(flow, "_async_current_entries", return_value=[legacy_entry]),
        patch.object(
            flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_id,
        patch.object(flow, "_abort_if_unique_id_configured") as mock_abort,
    ):
        result = await flow._async_resolve_mac_and_set_unique_id(
            "1.1.1.1", "AA:BB:CC:DD:EE:FF"
        )
        assert result is None
        assert flow.flow_data[CONF_MAC] == "AABBCCDDEEFF"
        assert flow.flow_data["unique_id"] == "aa:bb:cc:dd:ee:ff"
        mock_set_id.assert_called_once_with("aa:bb:cc:dd:ee:ff")
        mock_abort.assert_called_once()


# -----------------------------------------------------------------------------
# 2. Certificate & SSL Helpers
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cf_helpers_validate_cert_path(hass_mock):
    """Test _async_validate_cert_path handles empty paths, None resolution, and disk checks."""
    flow = _new_flow(hass_mock)
    assert await flow._async_validate_cert_path(None) is True
    assert await flow._async_validate_cert_path("") is True

    with patch(
        "custom_components.climate_ip.helpers.resolve_cert_path", return_value=None
    ):
        assert await flow._async_validate_cert_path("invalid_path") is True

    hass_mock.async_add_executor_job = AsyncMock(return_value=True)
    with patch(
        "custom_components.climate_ip.helpers.resolve_cert_path",
        return_value="/certs/cert.pem",
    ):
        res_exists = await flow._async_validate_cert_path("/certs/cert.pem")
        assert res_exists is True
        hass_mock.async_add_executor_job.assert_called_with(
            os.path.exists, "/certs/cert.pem"
        )

    hass_mock.async_add_executor_job = AsyncMock(return_value=False)
    with patch(
        "custom_components.climate_ip.helpers.resolve_cert_path",
        return_value="/certs/missing.pem",
    ):
        res_missing = await flow._async_validate_cert_path("/certs/missing.pem")
        assert res_missing is False


def test_cf_helpers_build_ssl_context():
    """Test the flow uses the shared 8888 context builder (TLSv1 + client cert)."""
    assert (
        ClimateIpConfigFlow._build_ssl_context
        is ConnectionAiohttp8888.build_8888_ssl_context
    )
    ctx_empty = ClimateIpConfigFlow._build_ssl_context("")
    assert ctx_empty.check_hostname is False
    assert ctx_empty.verify_mode == ssl.CERT_NONE
    assert ctx_empty.minimum_version == ssl.TLSVersion.TLSv1


# -----------------------------------------------------------------------------
# 3. Safe Pairing, Token Wait, and Connection Test Wrappers
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cf_helpers_initiate_pairing_and_wait_token_safe(hass_mock):
    """Test _initiate_pairing_safe and _wait_token_safe across null acquirer, success, and exceptions."""
    flow = _new_flow(hass_mock)
    assert await flow._initiate_pairing_safe() == {
        "ok": False,
        "error": "unknown_error",
    }
    assert await flow._wait_token_safe() == {"ok": False, "error": "unknown_error"}

    mock_acquirer = MagicMock()
    mock_acquirer.async_initiate_pairing = AsyncMock(return_value={"port": 8888})
    mock_acquirer.async_wait_for_token = AsyncMock(return_value="token123")
    flow.acquirer = mock_acquirer
    assert await flow._initiate_pairing_safe() == {
        "ok": True,
        "config": {"port": 8888},
    }
    assert await flow._wait_token_safe() == {"ok": True, "token": "token123"}

    # Exception branches for _initiate_pairing_safe
    flow.flow_data = {CONF_IP_ADDRESS: "1.2.3.4"}
    mock_acquirer.async_initiate_pairing = AsyncMock(
        side_effect=CannotConnect("refused")
    )
    res = await flow._initiate_pairing_safe()
    assert res["ok"] is False
    assert res["error"] == "pairing_connection_failed"
    assert "refused" in res["error_details"]

    for exc, expected_err in (
        (AuthError("bad auth"), "pairing_connection_failed"),
        (TokenAcquisitionError("bad token"), "pairing_connection_failed"),
        (TimeoutError(), "timeout_connect"),
    ):
        mock_acquirer.async_initiate_pairing = AsyncMock(side_effect=exc)
        res = await flow._initiate_pairing_safe()
        assert res["ok"] is False
        assert res["error"] == expected_err

    mock_acquirer.async_initiate_pairing = AsyncMock(
        side_effect=AbortFlow("already_configured")
    )
    with pytest.raises(AbortFlow) as exc_info:
        await flow._initiate_pairing_safe()
    assert exc_info.value.reason == "already_configured"

    mock_acquirer.async_initiate_pairing = AsyncMock(
        side_effect=RuntimeError("unexpected")
    )
    assert await flow._initiate_pairing_safe() == {
        "ok": False,
        "error": "unknown_error",
    }

    # Exception branches for _wait_token_safe
    mock_acquirer.async_wait_for_token = AsyncMock(side_effect=TimeoutError())
    res = await flow._wait_token_safe()
    assert res["ok"] is False
    assert res["error"] == "timeout_connect"

    for exc in (
        TokenAcquisitionError("error"),
        AuthTurnedOffError("auth off"),
    ):
        mock_acquirer.async_wait_for_token = AsyncMock(side_effect=exc)
        assert await flow._wait_token_safe() == {
            "ok": False,
            "error": "token_acquisition_failed",
        }

    mock_acquirer.async_wait_for_token = AsyncMock(side_effect=AbortFlow("aborted"))
    with pytest.raises(AbortFlow) as exc_info:
        await flow._wait_token_safe()
    assert exc_info.value.reason == "aborted"

    mock_acquirer.async_wait_for_token = AsyncMock(side_effect=RuntimeError("crash"))
    assert await flow._wait_token_safe() == {"ok": False, "error": "unknown_error"}


@pytest.mark.asyncio
async def test_cf_helpers_test_connection_safe(hass_mock):
    """Test _test_connection_safe across 8888, 2878, unknown device types, and exceptions."""
    # 1. 8888 success
    flow = _new_flow(hass_mock)
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_8888,
        CONF_IP_ADDRESS: "1.1.1.1",
        CONF_TOKEN: "tok8888",
        CONF_CERT: "ca.pem",
    }
    mock_ssl_ctx = MagicMock()
    hass_mock.async_add_executor_job = AsyncMock(return_value=mock_ssl_ctx)
    with patch(
        "homeassistant.helpers.aiohttp_client.async_get_clientsession"
    ) as mock_sess:
        mock_response = AsyncMock()
        mock_response.status = 200
        mock_response.__aenter__.return_value = mock_response
        mock_get = MagicMock(return_value=mock_response)
        mock_sess.return_value.get = mock_get

        res = await flow._test_connection_safe()
        assert res == {"ok": True}
        hass_mock.async_add_executor_job.assert_called_once_with(
            flow._build_ssl_context, "ca.pem"
        )
        mock_get.assert_called_once()
        assert mock_get.call_args.args[0] == "https://1.1.1.1:8888/devices"
        assert mock_get.call_args.kwargs["ssl"] is mock_ssl_ctx
        assert mock_get.call_args.kwargs["headers"] == {
            "Authorization": "Bearer tok8888",
            "Content-Type": "application/json",
            "Accept-Encoding": "identity",
        }

    # 2. 8888 status failure
    flow = _new_flow(hass_mock)
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_8888,
        CONF_IP_ADDRESS: "1.1.1.1",
    }
    hass_mock.async_add_executor_job = AsyncMock(return_value=None)
    with patch(
        "homeassistant.helpers.aiohttp_client.async_get_clientsession"
    ) as mock_sess:
        mock_response = AsyncMock()
        mock_response.status = 401
        mock_response.__aenter__.return_value = mock_response
        mock_sess.return_value.get.return_value = mock_response

        assert await flow._test_connection_safe() == {
            "ok": False,
            "error": "cannot_connect",
        }

    # 3. 2878 full injection
    flow = _new_flow(hass_mock)
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_IP_ADDRESS: "192.168.1.100",
        CONF_MAC: "AA:BB:CC:DD:EE:FF",
    }
    with (
        patch(
            "homeassistant.helpers.aiohttp_client.async_get_clientsession",
            return_value="mock_session",
        ),
        patch(
            "custom_components.climate_ip.controller_yaml.YamlController"
        ) as mock_ctrl_cls,
    ):
        mock_ctrl = MagicMock()
        mock_ctrl.initialize = AsyncMock(return_value=True)
        mock_ctrl.loader = MagicMock()
        mock_ctrl.loader.state_getter = MagicMock()
        mock_ctrl.loader.state_getter.async_update_state = AsyncMock(
            return_value={"state": "on"}
        )
        mock_ctrl.async_shutdown = AsyncMock()
        mock_ctrl_cls.return_value = mock_ctrl

        res = await flow._test_connection_safe()
        assert res == {"ok": True}
        mock_ctrl_cls.assert_called_once()
        assert mock_ctrl_cls.call_args.kwargs["logger"] is not None
        passed_config = mock_ctrl_cls.call_args.kwargs["config"]
        assert passed_config["unique_id"] == "AA:BB:CC:DD:EE:FF"
        assert (
            passed_config[CONF_CONFIG_FILE]
            == DEVICE_TYPE_TO_CONFIG_FILE[DEVICE_TYPE_SAMSUNG_2878]
        )
        assert mock_ctrl._session == "mock_session"
        assert mock_ctrl.hass is hass_mock
        mock_ctrl.initialize.assert_called_once()
        mock_ctrl.loader.state_getter.async_update_state.assert_called_once_with(
            None, False
        )
        mock_ctrl.async_shutdown.assert_called_once()

    # 4. 2878 fallback empty MAC & logger
    flow = _new_flow(hass_mock)
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_IP_ADDRESS: "192.168.1.100",
    }
    with (
        patch(
            "homeassistant.helpers.aiohttp_client.async_get_clientsession",
            return_value="mock_session",
        ),
        patch(
            "custom_components.climate_ip.controller_yaml.YamlController"
        ) as mock_ctrl_cls,
    ):
        mock_ctrl = MagicMock()
        mock_ctrl.initialize = AsyncMock(return_value=True)
        mock_ctrl.loader = MagicMock()
        mock_ctrl.loader.state_getter = MagicMock()
        mock_ctrl.loader.state_getter.async_update_state = AsyncMock(
            return_value={"state": "on"}
        )
        mock_ctrl.async_shutdown = AsyncMock()
        mock_ctrl_cls.return_value = mock_ctrl

        res = await flow._test_connection_safe()
        assert res == {"ok": True}
        mock_ctrl_cls.assert_called_once()
        assert mock_ctrl_cls.call_args.kwargs["logger"] is not None
        passed_config = mock_ctrl_cls.call_args.kwargs["config"]
        assert passed_config["unique_id"] == ""
        assert isinstance(passed_config["unique_id"], str)
        assert (
            passed_config[CONF_CONFIG_FILE]
            == DEVICE_TYPE_TO_CONFIG_FILE[DEVICE_TYPE_SAMSUNG_2878]
        )

    # 5. 2878 custom unique_id and config_file preserved
    flow = _new_flow(hass_mock)
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_IP_ADDRESS: "192.168.1.100",
        "unique_id": "custom_unique_id",
        CONF_CONFIG_FILE: "custom_ac.yaml",
    }
    with patch(
        "custom_components.climate_ip.controller_yaml.YamlController"
    ) as mock_ctrl_cls:
        mock_ctrl = MagicMock()
        mock_ctrl.initialize = AsyncMock(return_value=True)
        mock_ctrl.loader = MagicMock()
        mock_ctrl.loader.state_getter = MagicMock()
        mock_ctrl.loader.state_getter.async_update_state = AsyncMock(
            return_value={"state": "on"}
        )
        mock_ctrl.async_shutdown = AsyncMock()
        mock_ctrl_cls.return_value = mock_ctrl

        res = await flow._test_connection_safe()
        assert res == {"ok": True}
        assert "logger" in mock_ctrl_cls.call_args.kwargs
        passed_config = mock_ctrl_cls.call_args.kwargs["config"]
        assert passed_config["unique_id"] == "custom_unique_id"
        assert passed_config[CONF_CONFIG_FILE] == "custom_ac.yaml"

    # 6. 2878 state_data is None & initialize returns False
    flow = _new_flow(hass_mock)
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_IP_ADDRESS: "1.1.1.1",
    }
    with patch(
        "custom_components.climate_ip.controller_yaml.YamlController"
    ) as mock_ctrl_cls:
        mock_ctrl = MagicMock()
        mock_ctrl.initialize = AsyncMock(return_value=True)
        mock_ctrl.loader = MagicMock()
        mock_ctrl.loader.state_getter = MagicMock()
        mock_ctrl.loader.state_getter.async_update_state = AsyncMock(return_value=None)
        mock_ctrl.async_shutdown = AsyncMock()
        mock_ctrl_cls.return_value = mock_ctrl
        assert await flow._test_connection_safe() == {"ok": False}

    with patch(
        "custom_components.climate_ip.controller_yaml.YamlController"
    ) as mock_ctrl_cls:
        mock_ctrl = MagicMock()
        mock_ctrl.initialize = AsyncMock(return_value=False)
        mock_ctrl.async_shutdown = AsyncMock()
        mock_ctrl_cls.return_value = mock_ctrl
        assert await flow._test_connection_safe() == {
            "ok": False,
            "error": "cannot_connect",
        }

    # 7. Unknown device types
    for unknown_data in (
        {CONF_DEVICE_TYPE: "unknown_future_device"},
        {CONF_DEVICE_TYPE: "nonexistent_type", CONF_IP_ADDRESS: "1.1.1.1"},
    ):
        flow = _new_flow(hass_mock)
        flow.flow_data = unknown_data
        res = await flow._test_connection_safe()
        assert res == {"ok": False, "error": "cannot_connect"}

    # 8. Exception mapping
    flow = _new_flow(hass_mock)
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_8888,
        CONF_IP_ADDRESS: "1.1.1.1",
    }
    with patch(
        "homeassistant.helpers.aiohttp_client.async_get_clientsession",
        side_effect=CannotConnect("network down"),
    ):
        res = await flow._test_connection_safe()
        assert res["ok"] is False
        assert res["error"] == "pairing_connection_failed"
        assert "network down" in res["error_details"]

    with patch(
        "homeassistant.helpers.aiohttp_client.async_get_clientsession",
        side_effect=TimeoutError(),
    ):
        res = await flow._test_connection_safe()
        assert res["ok"] is False
        assert res["error"] == "timeout_connect"

    with patch(
        "homeassistant.helpers.aiohttp_client.async_get_clientsession",
        side_effect=AuthError("bad token"),
    ):
        res = await flow._test_connection_safe()
        assert res["ok"] is False
        assert res["error"] == "invalid_auth"
        assert "bad token" in res["error_details"]

    with (
        patch(
            "homeassistant.helpers.aiohttp_client.async_get_clientsession",
            side_effect=AbortFlow("reauth_successful"),
        ),
        pytest.raises(AbortFlow) as exc_info,
    ):
        await flow._test_connection_safe()
    assert exc_info.value.reason == "reauth_successful"

    with patch(
        "homeassistant.helpers.aiohttp_client.async_get_clientsession",
        side_effect=RuntimeError("unexpected crash"),
    ):
        assert await flow._test_connection_safe() == {
            "ok": False,
            "error": "cannot_connect",
        }


# -----------------------------------------------------------------------------
# 4. Auth YAML Config Loader & Task Consumption
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cf_helpers_load_auth_flow_config(hass_mock, auth_flow_cache):
    """Test _load_auth_flow_config across cache hit, validation guards, success, and fallback."""
    flow = _new_flow(hass_mock)

    # 1. Cache hit
    auth_flow_cache["cached_dev"] = {"flow": "cached_flow"}
    assert await flow._load_auth_flow_config("cached_dev") == {"flow": "cached_flow"}
    hass_mock.async_add_executor_job.assert_not_called()

    # 2. Unknown device type
    with pytest.raises(
        ValueError, match="No configuration file mapping found for device_type"
    ):
        await flow._load_auth_flow_config("nonexistent_device_type")

    # 3. Main config not dict
    hass_mock.async_add_executor_job = AsyncMock(return_value="not_a_dict")
    with pytest.raises(ValueError, match="Invalid YAML configuration loaded from"):
        await flow._load_auth_flow_config(DEVICE_TYPE_SAMSUNG_2878)

    # 4. Missing auth_flow_file (device not dict, or empty auth_flow_file)
    hass_mock.async_add_executor_job = AsyncMock(return_value={"device": None})
    with pytest.raises(ValueError, match="No 'auth_flow_file' found in"):
        await flow._load_auth_flow_config(DEVICE_TYPE_SAMSUNG_2878)

    hass_mock.async_add_executor_job = AsyncMock(
        return_value={"device": {"auth_flow_file": ""}}
    )
    with pytest.raises(ValueError, match="No 'auth_flow_file' found in"):
        await flow._load_auth_flow_config(DEVICE_TYPE_SAMSUNG_2878)

    # 5. Auth config not dict
    hass_mock.async_add_executor_job = AsyncMock(
        side_effect=[
            {"device": {"auth_flow_file": "samsung_auth.yaml"}},
            "invalid_auth_yaml",
        ]
    )
    with pytest.raises(ValueError, match="Invalid YAML configuration loaded from"):
        await flow._load_auth_flow_config(DEVICE_TYPE_SAMSUNG_2878)

    # 6. Success with dict auth_flow
    hass_mock.async_add_executor_job = AsyncMock(
        side_effect=[
            {"device": {"auth_flow_file": "samsung_2878_auth.yaml"}},
            {"auth_flow": {"pairing": "step1"}},
        ]
    )
    res = await flow._load_auth_flow_config(DEVICE_TYPE_SAMSUNG_2878)
    assert res == {"pairing": "step1"}
    assert auth_flow_cache[DEVICE_TYPE_SAMSUNG_2878] == {"pairing": "step1"}
    assert hass_mock.async_add_executor_job.call_args_list[0][0][0] is load_yaml
    assert hass_mock.async_add_executor_job.call_args_list[0][0][1].endswith(
        "samsung_2878.yaml"
    )
    assert hass_mock.async_add_executor_job.call_args_list[1][0][0] is load_yaml
    assert hass_mock.async_add_executor_job.call_args_list[1][0][1].endswith(
        "samsung_2878_auth.yaml"
    )

    # 7. Success with non-dict auth_flow fallback to empty dict
    hass_mock.async_add_executor_job = AsyncMock(
        side_effect=[
            {"device": {"auth_flow_file": "samsung_8888_auth.yaml"}},
            {"auth_flow": None},
        ]
    )
    res2 = await flow._load_auth_flow_config(DEVICE_TYPE_SAMSUNG_8888)
    assert res2 == {}
    assert auth_flow_cache[DEVICE_TYPE_SAMSUNG_8888] == {}
    assert hass_mock.async_add_executor_job.call_args_list[0][0][0] is load_yaml
    assert hass_mock.async_add_executor_job.call_args_list[0][0][1].endswith(
        "samsungrac.yaml"
    )
    assert hass_mock.async_add_executor_job.call_args_list[1][0][0] is load_yaml
    assert hass_mock.async_add_executor_job.call_args_list[1][0][1].endswith(
        "samsung_8888_auth.yaml"
    )


def test_cf_helpers_consume_completed_task():
    """Test _consume_completed_task handles success, CancelledError, and generic exceptions."""
    flow = _new_flow()
    mock_task = MagicMock()
    mock_task.result.return_value = {"ok": True, "token": "tok"}
    flow.task = mock_task
    assert flow._consume_completed_task() == {"ok": True, "token": "tok"}
    assert flow.task is None
    mock_task.result.assert_called_once()

    flow = _new_flow()
    mock_task = MagicMock()
    mock_task.result.side_effect = asyncio.CancelledError()
    flow.task = mock_task
    with pytest.raises(asyncio.CancelledError):
        flow._consume_completed_task()

    flow = _new_flow()
    mock_task = MagicMock()
    mock_task.result.side_effect = RuntimeError("task crash")
    flow.task = mock_task
    assert flow._consume_completed_task() == {"ok": False, "error": "unknown_error"}
    assert flow.task is None


# -----------------------------------------------------------------------------
# 5. Legacy YAML Import
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cf_helpers_process_import(hass_mock):
    """Test _async_process_import across missing MAC, inferred device_type, unmapped config, and connection failure."""
    # 1. No MAC aborts
    flow = _new_flow(hass_mock)
    res = await flow._async_process_import({CONF_IP_ADDRESS: "1.2.3.4"})
    assert res["type"] == FlowResultType.ABORT
    assert res["reason"] == "no_mac_address_found"

    # 2. Success with inferred device_type
    flow = _new_flow(hass_mock)
    with (
        patch.object(
            flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_id,
        patch.object(flow, "_abort_if_unique_id_configured") as mock_abort_if,
        patch.object(
            flow,
            "_test_connection_safe",
            new_callable=AsyncMock,
            return_value={"ok": True},
        ) as mock_test_conn,
    ):
        res = await flow._async_process_import(
            {
                CONF_IP_ADDRESS: "10.0.0.5",
                CONF_MAC: "aa:bb:cc:dd:ee:ff",
                CONF_CONFIG_FILE: "samsung_2878.yaml",
                CONFIG_DEVICE_NAME: "Living AC",
            }
        )
        assert res["type"] == FlowResultType.CREATE_ENTRY
        assert res["title"] == "Living AC"
        assert res["data"][CONF_MAC] == "AA:BB:CC:DD:EE:FF"
        assert res["data"][CONF_DEVICE_TYPE] == DEVICE_TYPE_SAMSUNG_2878
        mock_set_id.assert_called_once_with("AA:BB:CC:DD:EE:FF")
        mock_abort_if.assert_called_once()
        mock_test_conn.assert_called_once()

    # 3. Unknown config_file & default title
    flow = _new_flow(hass_mock)
    with (
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(
            flow,
            "_test_connection_safe",
            new_callable=AsyncMock,
            return_value={"ok": True},
        ) as mock_test_conn,
    ):
        res = await flow._async_process_import(
            {
                CONF_IP_ADDRESS: "10.0.0.6",
                CONF_MAC: "11:22:33:44:55:66",
                CONF_CONFIG_FILE: "custom_unmapped.yaml",
            }
        )
        assert res["type"] == FlowResultType.CREATE_ENTRY
        assert res["title"] == "Climate 11:22:33:44:55:66"
        assert CONF_DEVICE_TYPE not in res["data"]
        mock_test_conn.assert_not_called()

    # 4. Connection failure aborts
    flow = _new_flow(hass_mock)
    with (
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(
            flow,
            "_test_connection_safe",
            new_callable=AsyncMock,
            return_value={"ok": False},
        ),
    ):
        res = await flow._async_process_import(
            {
                CONF_IP_ADDRESS: "10.0.0.7",
                CONF_MAC: "11:22:33:44:55:66",
                CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
            }
        )
        assert res["type"] == FlowResultType.ABORT
        assert res["reason"] == "cannot_connect"


# -----------------------------------------------------------------------------
# 6. Samsung Device Step Processing
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cf_helpers_process_samsung_device_step_validation_and_errors(hass_mock):
    """Test _async_process_samsung_device_step form display and validation error branches."""
    # 1. None input for 2878 and 8888
    flow = _new_flow(hass_mock)
    with (
        patch.object(
            flow, "_get_samsung_2878_schema", return_value="schema_2878"
        ) as mock_2878,
        patch.object(
            flow, "_get_samsung_8888_schema", return_value="schema_8888"
        ) as mock_8888,
    ):
        res_2878 = await flow._async_process_samsung_device_step(
            "samsung_2878", is_8888=False, user_input=None
        )
        assert res_2878["type"] == FlowResultType.FORM
        assert res_2878["step_id"] == "samsung_2878"
        assert res_2878["errors"] == {}
        mock_2878.assert_called_once_with(mac_required=False)

        res_8888 = await flow._async_process_samsung_device_step(
            "samsung_8888", is_8888=True, user_input=None
        )
        assert res_8888["type"] == FlowResultType.FORM
        assert res_8888["step_id"] == "samsung_8888"
        assert res_8888["errors"] == {}
        mock_8888.assert_called_once_with(mac_required=False)

    # 2. mac_resolve_failed on non-mim_h03 requires MAC
    flow = _new_flow(hass_mock)
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value="mac_resolve_failed",
        ) as mock_resolve,
        patch.object(
            flow, "_get_samsung_2878_schema", return_value="schema_2878"
        ) as mock_schema,
    ):
        res = await flow._async_process_samsung_device_step(
            "samsung_2878",
            is_8888=False,
            user_input={CONF_IP_ADDRESS: "1.2.3.4", CONF_MAC: "AA:BB:CC:DD:EE:FF"},
        )
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "samsung_2878"
        assert res["errors"] == {"base": "mac_resolve_failed"}
        mock_resolve.assert_called_once_with(
            ip_address="1.2.3.4", mac_address="AA:BB:CC:DD:EE:FF"
        )
        mock_schema.assert_called_once_with(mac_required=True)

    # 3. mim_h03 skips mac_resolve_failed and routes to test_connection when token present
    flow = _new_flow(hass_mock)
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value="mac_resolve_failed",
        ) as mock_resolve,
        patch.object(
            flow,
            "async_step_test_connection",
            new_callable=AsyncMock,
            return_value={
                "type": FlowResultType.SHOW_PROGRESS,
                "step_id": "test_connection",
            },
        ) as mock_test_conn,
    ):
        res = await flow._async_process_samsung_device_step(
            "mim_h03",
            is_8888=True,
            user_input={CONF_IP_ADDRESS: "192.168.10.50", CONF_TOKEN: "tok"},
        )
        assert res["step_id"] == "test_connection"
        mock_resolve.assert_called_once_with(
            ip_address="192.168.10.50", mac_address=None
        )
        mock_test_conn.assert_awaited_once()

    # 4. mim_h03 still shows form on non-ARP MAC error
    flow = _new_flow(hass_mock)
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value="cannot_connect",
        ),
        patch.object(
            flow, "_get_samsung_8888_schema", return_value="schema_8888"
        ) as mock_schema,
    ):
        res = await flow._async_process_samsung_device_step(
            "mim_h03",
            is_8888=True,
            user_input={CONF_IP_ADDRESS: "192.168.10.50"},
        )
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "mim_h03"
        assert res["errors"] == {"base": "cannot_connect"}
        mock_schema.assert_called_once_with(mac_required=False)

    # 5. Non-mim_h03 other MAC resolve error
    flow = _new_flow(hass_mock)
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value="cannot_connect",
        ),
        patch.object(
            flow, "_get_samsung_2878_schema", return_value="schema_2878"
        ) as mock_schema,
    ):
        res = await flow._async_process_samsung_device_step(
            "samsung_2878",
            is_8888=False,
            user_input={CONF_IP_ADDRESS: "1.2.3.4"},
        )
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "samsung_2878"
        assert res["errors"] == {"base": "cannot_connect"}
        mock_schema.assert_called_once_with(mac_required=False)

    # 6. Poll interval validation (direct helper + step error)
    flow = _new_flow(hass_mock)
    poll_errors: dict[str, str] = {}
    flow._extract_and_validate_poll_interval(
        {CONF_POLL_INTERVAL: "0:01:30"}, poll_errors, store_when_empty=True
    )
    assert poll_errors == {}
    assert flow.flow_data[CONF_POLL_INTERVAL] == 90

    flow.flow_data = {}
    poll_errors = {}
    flow._extract_and_validate_poll_interval(
        {CONF_POLL_INTERVAL: ""}, poll_errors, store_when_empty=False
    )
    assert poll_errors == {}
    assert CONF_POLL_INTERVAL not in flow.flow_data

    flow = _new_flow(hass_mock)
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow, "_get_samsung_2878_schema", return_value="schema_2878"
        ) as mock_schema,
    ):
        res = await flow._async_process_samsung_device_step(
            "samsung_2878",
            is_8888=False,
            user_input={CONF_IP_ADDRESS: "1.2.3.4", CONF_POLL_INTERVAL: "invalid"},
        )
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "samsung_2878"
        assert res["data_schema"] == "schema_2878"
        assert res["errors"][CONF_POLL_INTERVAL] == "invalid_poll_interval"
        mock_schema.assert_called_once_with(mac_required=False)

    # 7. Token present routes to test_connection
    flow = _new_flow(hass_mock)
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow,
            "async_step_test_connection",
            new_callable=AsyncMock,
            return_value={
                "type": FlowResultType.SHOW_PROGRESS,
                "step_id": "test_connection",
            },
        ) as mock_test_step,
    ):
        res = await flow._async_process_samsung_device_step(
            "samsung_2878",
            is_8888=False,
            user_input={CONF_IP_ADDRESS: "1.2.3.4", CONF_TOKEN: "tok123"},
        )
        assert res["type"] == FlowResultType.SHOW_PROGRESS
        mock_test_step.assert_called_once()

    # 8. Invalid cert returns form with cert_not_found
    flow = _new_flow(hass_mock)
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow,
            "_async_validate_cert_path",
            new_callable=AsyncMock,
            return_value=False,
        ) as mock_val_cert,
        patch.object(
            flow, "_get_samsung_8888_schema", return_value="schema_8888"
        ) as mock_schema,
    ):
        res = await flow._async_process_samsung_device_step(
            "samsung_8888",
            is_8888=True,
            user_input={CONF_IP_ADDRESS: "1.2.3.4", CONF_CERT: "missing.pem"},
        )
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "samsung_8888"
        assert res["data_schema"] == "schema_8888"
        assert res["errors"] == {"base": "cert_not_found"}
        mock_val_cert.assert_called_once_with("missing.pem")
        mock_schema.assert_called_once_with(mac_required=False)

    # 9. Early reauth unique_id mismatch aborts on Samsung 2878 / 8888 before pairing
    hass_mock.config_entries.async_entry_for_domain_unique_id.return_value = None
    for step_id, is_8888, dev_type in (
        ("samsung_2878", False, DEVICE_TYPE_SAMSUNG_2878),
        ("samsung_8888", True, DEVICE_TYPE_SAMSUNG_8888),
    ):
        entry = MockConfigEntry(domain=DOMAIN, unique_id="11:22:33:44:55:66", data={})
        hass_mock.config_entries.async_get_known_entry.return_value = entry

        flow = _new_flow(hass_mock)
        flow.context = {"source": SOURCE_REAUTH, "entry_id": entry.entry_id}
        flow.reauth_entry = entry
        flow.flow_data = {CONF_DEVICE_TYPE: dev_type}

        with (
            patch.object(
                flow, "async_step_initiate_pairing", new_callable=AsyncMock
            ) as mock_pair,
            pytest.raises(AbortFlow) as exc_info,
        ):
            await flow._async_process_samsung_device_step(
                step_id=step_id,
                is_8888=is_8888,
                user_input={CONF_IP_ADDRESS: "1.2.3.4", CONF_MAC: "AA:BB:CC:DD:EE:FF"},
            )

        assert exc_info.value.reason == "unique_id_mismatch"
        mock_pair.assert_not_called()

    # 10. MIM-H03 does not compare MAC against coordinator UUID unique_id before discovery
    mim_entry = MockConfigEntry(domain=DOMAIN, unique_id="coord-uuid-999", data={})
    hass_mock.config_entries.async_get_known_entry.return_value = mim_entry

    mim_flow = _new_flow(hass_mock)
    mim_flow.context = {"source": SOURCE_REAUTH, "entry_id": mim_entry.entry_id}
    mim_flow.reauth_entry = mim_entry
    mim_flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_MIM_H03}

    with patch.object(
        mim_flow,
        "async_step_test_connection",
        new_callable=AsyncMock,
        return_value={"type": FlowResultType.SHOW_PROGRESS_DONE},
    ) as mock_test_conn:
        res = await mim_flow._async_process_samsung_device_step(
            step_id="mim_h03",
            is_8888=True,
            user_input={
                CONF_IP_ADDRESS: "1.2.3.4",
                CONF_MAC: "AA:BB:CC:DD:EE:FF",
                CONF_TOKEN: "valid_tok",
            },
        )

    assert res["type"] == FlowResultType.SHOW_PROGRESS_DONE
    mock_test_conn.assert_awaited_once()


@pytest.mark.asyncio
async def test_cf_helpers_process_samsung_device_step_pairing_init(hass_mock):
    """Test _async_process_samsung_device_step configures acquirer for 8888, 2878, and custom device types."""
    # 1. 8888 with valid cert
    flow = _new_flow(hass_mock)
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow, "_async_validate_cert_path", new_callable=AsyncMock, return_value=True
        ),
        patch.object(
            flow,
            "_load_auth_flow_config",
            new_callable=AsyncMock,
            return_value={"auth": "cfg"},
        ) as mock_load_auth,
        patch.object(
            flow,
            "async_step_initiate_pairing",
            new_callable=AsyncMock,
            return_value={
                "type": FlowResultType.SHOW_PROGRESS,
                "step_id": "initiate_pairing",
            },
        ) as mock_pair_step,
    ):
        res = await flow._async_process_samsung_device_step(
            "samsung_8888",
            is_8888=True,
            user_input={CONF_IP_ADDRESS: "1.2.3.4", CONF_CERT: "valid.pem"},
        )
        assert res["type"] == FlowResultType.SHOW_PROGRESS
        mock_pair_step.assert_called_once()
        mock_load_auth.assert_called_once_with(DEVICE_TYPE_SAMSUNG_8888)
        assert flow.acquirer is not None
        assert flow.acquirer.user_cert_path == "valid.pem"
        assert flow.acquirer.auth_config == {"auth": "cfg"}
        assert flow.acquirer.ip_address == "1.2.3.4"
        assert flow.acquirer.hass is hass_mock

    # 2. 2878 without cert + empty poll interval
    flow = _new_flow(hass_mock)
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow,
            "_load_auth_flow_config",
            new_callable=AsyncMock,
            return_value={"auth": "2878_cfg"},
        ) as mock_load_auth,
        patch.object(
            flow,
            "async_step_initiate_pairing",
            new_callable=AsyncMock,
            return_value={
                "type": FlowResultType.SHOW_PROGRESS,
                "step_id": "initiate_pairing",
            },
        ) as mock_pair_step,
    ):
        res = await flow._async_process_samsung_device_step(
            "samsung_2878",
            is_8888=False,
            user_input={CONF_IP_ADDRESS: "1.2.3.4", CONF_POLL_INTERVAL: ""},
        )
        assert res["type"] == FlowResultType.SHOW_PROGRESS
        mock_pair_step.assert_called_once()
        mock_load_auth.assert_called_once_with(DEVICE_TYPE_SAMSUNG_2878)
        assert flow.acquirer is not None
        assert flow.acquirer.user_cert_path is None
        assert flow.acquirer.auth_config == {"auth": "2878_cfg"}
        assert flow.flow_data[CONF_POLL_INTERVAL] is None

    # 3. Custom existing CONF_DEVICE_TYPE preserved
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: "custom_samsung_type"}
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow,
            "_load_auth_flow_config",
            new_callable=AsyncMock,
            return_value={"auth": "custom_cfg"},
        ) as mock_load_auth,
        patch.object(
            flow,
            "async_step_initiate_pairing",
            new_callable=AsyncMock,
            return_value={
                "type": FlowResultType.SHOW_PROGRESS,
                "step_id": "initiate_pairing",
            },
        ) as mock_pair_step,
    ):
        res = await flow._async_process_samsung_device_step(
            "samsung_8888",
            is_8888=True,
            user_input={CONF_IP_ADDRESS: "1.2.3.4"},
        )
        assert res["type"] == FlowResultType.SHOW_PROGRESS
        mock_pair_step.assert_called_once()
        mock_load_auth.assert_called_once_with("custom_samsung_type")


# -----------------------------------------------------------------------------
# 7. IntesisBox & REST API Flow Input Processing
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cf_helpers_process_intesisbox_input(hass_mock):
    """Test _async_process_intesisbox_input across errors, probed MAC, provided MAC, and fallback token."""
    # 1. Poll interval error
    flow = _new_flow(hass_mock)
    with patch.object(flow, "_get_intesisbox_schema", return_value="schema_intesis"):
        res = await flow._async_process_intesisbox_input(
            {CONF_IP_ADDRESS: "1.2.3.4", CONF_POLL_INTERVAL: "invalid"}
        )
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "intesisbox"
        assert res["data_schema"] == "schema_intesis"
        assert res["errors"][CONF_POLL_INTERVAL] == "invalid_poll_interval"

    # 2. Probe CannotConnect
    flow = _new_flow(hass_mock)
    with (
        patch(
            "custom_components.climate_ip.connection_intesisbox.ConnectionIntesisBox.async_probe",
            side_effect=CannotConnect("fail"),
        ),
        patch.object(flow, "_get_intesisbox_schema", return_value="schema_intesis"),
    ):
        res = await flow._async_process_intesisbox_input({CONF_IP_ADDRESS: "1.2.3.4"})
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "intesisbox"
        assert res["data_schema"] == "schema_intesis"
        assert res["errors"]["base"] == "cannot_connect"

    # 3. MAC resolve error
    flow = _new_flow(hass_mock)
    with (
        patch(
            "custom_components.climate_ip.connection_intesisbox.ConnectionIntesisBox.async_probe",
            return_value="00:11:22:33:44:55",
        ),
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value="mac_resolve_failed",
        ),
        patch.object(flow, "_get_intesisbox_schema", return_value="schema_intesis"),
    ):
        res = await flow._async_process_intesisbox_input({CONF_IP_ADDRESS: "1.2.3.4"})
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "intesisbox"
        assert res["data_schema"] == "schema_intesis"
        assert res["errors"]["base"] == "mac_resolve_failed"

    # 4. Success with probed MAC
    flow = _new_flow(hass_mock)
    with (
        patch(
            "custom_components.climate_ip.connection_intesisbox.ConnectionIntesisBox.async_probe",
            return_value="00:11:22:33:44:55",
        ) as mock_probe,
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ) as mock_resolve,
        patch.object(flow, "_abort_if_unique_id_configured") as mock_abort_if,
    ):
        res = await flow._async_process_intesisbox_input(
            {CONF_IP_ADDRESS: "192.168.1.80", CONF_POLL_INTERVAL: ""}
        )
        assert res["type"] == FlowResultType.CREATE_ENTRY
        assert res["title"] == "IntesisBox (192.168.1.80)"
        assert res["data"] is not None
        assert res["data"][CONF_IP_ADDRESS] == "192.168.1.80"
        assert res["data"][CONF_DEVICE_TYPE] == DEVICE_TYPE_INTESISBOX
        assert (
            res["data"][CONF_CONFIG_FILE]
            == DEVICE_TYPE_TO_CONFIG_FILE[DEVICE_TYPE_INTESISBOX]
        )
        assert res["data"][CONF_NAME] == "IntesisBox (192.168.1.80)"
        assert flow.flow_data[CONF_DEVICE_TYPE] == DEVICE_TYPE_INTESISBOX
        assert (
            flow.flow_data[CONF_CONFIG_FILE]
            == DEVICE_TYPE_TO_CONFIG_FILE[DEVICE_TYPE_INTESISBOX]
        )
        assert flow.flow_data[CONF_NAME] == "IntesisBox (192.168.1.80)"
        assert flow.flow_data[CONF_POLL_INTERVAL] == ""
        mock_probe.assert_called_once_with("192.168.1.80")
        mock_resolve.assert_called_once_with(
            ip_address="192.168.1.80", mac_address="00:11:22:33:44:55"
        )
        mock_abort_if.assert_called_once()

    # 5. Provided MAC preserved over probed MAC
    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_USER}
    with (
        patch(
            "custom_components.climate_ip.connection_intesisbox.ConnectionIntesisBox.async_probe",
            return_value="00:11:22:33:44:55",
        ) as mock_probe,
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ) as mock_resolve,
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(flow, "_abort_matching_passive_discoveries") as mock_abort_passive,
    ):
        res = await flow._async_process_intesisbox_input(
            {CONF_IP_ADDRESS: "192.168.1.80", CONF_MAC: "AA:BB:CC:DD:EE:FF"}
        )
        assert res["type"] == FlowResultType.CREATE_ENTRY
        mock_probe.assert_called_once_with("192.168.1.80")
        mock_resolve.assert_called_once_with(
            ip_address="192.168.1.80", mac_address="AA:BB:CC:DD:EE:FF"
        )
        assert CONF_POLL_INTERVAL not in flow.flow_data
        assert flow.flow_data[CONF_TOKEN] == "AA:BB:CC:DD:EE:FF"
        mock_abort_passive.assert_called_once_with("AA:BB:CC:DD:EE:FF")

    # 5b. Preexisting unique_id takes precedence over CONF_MAC for passive discovery abort
    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_USER}
    flow.flow_data = {"unique_id": "legacy:uid:01"}
    with (
        patch(
            "custom_components.climate_ip.connection_intesisbox.ConnectionIntesisBox.async_probe",
            return_value=None,
        ),
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(flow, "_abort_matching_passive_discoveries") as mock_abort_passive,
    ):
        res = await flow._async_process_intesisbox_input(
            {CONF_IP_ADDRESS: "192.168.1.80", CONF_MAC: "AA:BB:CC:DD:EE:FF"}
        )
        assert res["type"] == FlowResultType.CREATE_ENTRY
        mock_abort_passive.assert_called_once_with("legacy:uid:01")

    # 6. No MAC fallback token
    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_USER}
    with (
        patch(
            "custom_components.climate_ip.connection_intesisbox.ConnectionIntesisBox.async_probe",
            return_value=None,
        ),
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ) as mock_resolve,
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(flow, "_abort_matching_passive_discoveries") as mock_abort_passive,
    ):
        res = await flow._async_process_intesisbox_input(
            {CONF_IP_ADDRESS: "192.168.1.80", CONF_POLL_INTERVAL: ""}
        )
        assert res["type"] == FlowResultType.CREATE_ENTRY
        mock_resolve.assert_called_once_with(
            ip_address="192.168.1.80", mac_address=None
        )
        assert flow.flow_data[CONF_TOKEN] == "intesisbox"
        assert flow.flow_data[CONF_POLL_INTERVAL] == ""
        mock_abort_passive.assert_called_once_with("")

    # 7. Reauth success via flow_data[CONF_MAC] with mac_val=None
    reauth_entry = MockConfigEntry(domain=DOMAIN, unique_id="001122334455", data={})
    hass_mock.config_entries.async_get_known_entry.return_value = reauth_entry
    hass_mock.config_entries.async_entry_for_domain_unique_id.return_value = None
    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_REAUTH, "entry_id": reauth_entry.entry_id}
    flow.reauth_entry = reauth_entry

    async def _resolve_sets_mac(ip_address: str, mac_address: str | None) -> None:
        flow.flow_data[CONF_MAC] = "001122334455"

    with (
        patch(
            "custom_components.climate_ip.connection_intesisbox.ConnectionIntesisBox.async_probe",
            return_value=None,
        ),
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            side_effect=_resolve_sets_mac,
        ),
        patch.object(
            flow,
            "async_update_reload_and_abort",
            return_value={
                "type": FlowResultType.ABORT,
                "reason": "reauth_successful",
            },
        ) as mock_update,
    ):
        res = await flow._async_process_intesisbox_input(
            {CONF_IP_ADDRESS: "192.168.1.80"}
        )
        assert res == {
            "type": FlowResultType.ABORT,
            "reason": "reauth_successful",
        }
        assert flow.unique_id == "001122334455"
        mock_update.assert_called_once()
        assert mock_update.call_args.args == (reauth_entry,)
        assert mock_update.call_args.kwargs["reason"] == "reauth_successful"
        assert mock_update.call_args.kwargs["data"] == {
            CONF_IP_ADDRESS: "192.168.1.80",
            CONF_MAC: "001122334455",
            CONF_NAME: "IntesisBox (192.168.1.80)",
            CONF_DEVICE_TYPE: DEVICE_TYPE_INTESISBOX,
            CONF_CONFIG_FILE: DEVICE_TYPE_TO_CONFIG_FILE[DEVICE_TYPE_INTESISBOX],
            CONF_TOKEN: "001122334455",
        }

    # 8. Reauth success via probed mac_val when flow_data has no CONF_MAC
    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_REAUTH, "entry_id": reauth_entry.entry_id}
    flow.reauth_entry = reauth_entry
    with (
        patch(
            "custom_components.climate_ip.connection_intesisbox.ConnectionIntesisBox.async_probe",
            return_value="00:11:22:33:44:55",
        ),
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow,
            "async_update_reload_and_abort",
            return_value={
                "type": FlowResultType.ABORT,
                "reason": "reauth_successful",
            },
        ) as mock_update,
    ):
        res = await flow._async_process_intesisbox_input(
            {CONF_IP_ADDRESS: "192.168.1.81"}
        )
        assert res["reason"] == "reauth_successful"
        assert flow.unique_id == "001122334455"
        mock_update.assert_called_once()

    # 9. Reauth mismatch aborts via _async_abort_if_unique_id_mismatch_for_entry
    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_REAUTH, "entry_id": reauth_entry.entry_id}
    flow.reauth_entry = reauth_entry
    with (
        patch(
            "custom_components.climate_ip.connection_intesisbox.ConnectionIntesisBox.async_probe",
            return_value="AA:BB:CC:DD:EE:FF",
        ),
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(flow, "async_update_reload_and_abort") as mock_update,
        pytest.raises(AbortFlow) as exc_info,
    ):
        await flow._async_process_intesisbox_input({CONF_IP_ADDRESS: "192.168.1.80"})
    assert exc_info.value.reason == "unique_id_mismatch"
    mock_update.assert_not_called()

    # 10. Isolated check for empty-string fallback when both flow_data[CONF_MAC] and mac_val are None
    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_REAUTH, "entry_id": reauth_entry.entry_id}
    flow.reauth_entry = reauth_entry
    with (
        patch(
            "custom_components.climate_ip.connection_intesisbox.ConnectionIntesisBox.async_probe",
            return_value=None,
        ),
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow, "_async_abort_if_unique_id_mismatch_for_entry", new_callable=AsyncMock
        ) as mock_mismatch,
        patch.object(
            flow,
            "async_update_reload_and_abort",
            return_value={
                "type": FlowResultType.ABORT,
                "reason": "reauth_successful",
            },
        ),
    ):
        await flow._async_process_intesisbox_input({CONF_IP_ADDRESS: "192.168.1.82"})
    mock_mismatch.assert_awaited_once_with(reauth_entry, "")


@pytest.mark.asyncio
async def test_cf_helpers_process_rest_api_input_errors(hass_mock):
    """Test _async_process_rest_api_input error, abort, and exception branches."""
    # 1. Invalid token
    flow = _new_flow(hass_mock)
    with (
        patch("custom_components.climate_ip.helpers.sanitize_token", return_value=""),
        patch.object(flow, "_get_rest_api_schema", return_value="schema_rest"),
    ):
        res = await flow._async_process_rest_api_input(
            {CONF_IP_ADDRESS: "1.2.3.4", CONF_TOKEN: "invalid_tok"}
        )
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "rest_api"
        assert res["data_schema"] == "schema_rest"
        assert res["errors"][CONF_TOKEN] == "invalid_token_format"

    # 2. Invalid poll interval
    flow = _new_flow(hass_mock)
    with (
        patch(
            "custom_components.climate_ip.helpers.sanitize_token",
            return_value="cleantok",
        ),
        patch.object(flow, "_get_rest_api_schema", return_value="schema_rest"),
    ):
        res = await flow._async_process_rest_api_input(
            {
                CONF_IP_ADDRESS: "1.2.3.4",
                CONF_TOKEN: "cleantok",
                CONF_POLL_INTERVAL: "invalid",
            }
        )
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "rest_api"
        assert res["data_schema"] == "schema_rest"
        assert res["errors"][CONF_POLL_INTERVAL] == "invalid_poll_interval"

    # 3. Non-ST missing MAC aborts
    flow = _new_flow(hass_mock)
    with patch(
        "custom_components.climate_ip.connection_aiohttp.ConnectionAiohttp8888.async_validate_rest_device",
        new_callable=AsyncMock,
        return_value=None,
    ):
        res = await flow._async_process_rest_api_input(
            {
                CONF_IP_ADDRESS: "1.2.3.4",
                CONF_TOKEN: "validtok123",
                CONF_DEVICE_TYPE: "generic_rest",
            }
        )
        assert res["type"] == FlowResultType.ABORT
        assert res["reason"] == "no_mac_address_found"

    # 4. CannotConnect shows form
    flow = _new_flow(hass_mock)
    with (
        patch(
            "custom_components.climate_ip.connection_aiohttp.ConnectionAiohttp8888.async_validate_rest_device",
            side_effect=CannotConnect("down"),
        ),
        patch.object(flow, "_get_rest_api_schema", return_value="schema_rest"),
    ):
        res = await flow._async_process_rest_api_input(
            {CONF_IP_ADDRESS: "1.2.3.4", CONF_TOKEN: "validtok"}
        )
        assert res["type"] == FlowResultType.FORM
        assert res["step_id"] == "rest_api"
        assert res["data_schema"] == "schema_rest"
        assert res["errors"]["base"] == "cannot_connect"

    # 5. AbortFlow re-raised
    flow = _new_flow(hass_mock)
    with (
        patch(
            "custom_components.climate_ip.connection_aiohttp.ConnectionAiohttp8888.async_validate_rest_device",
            side_effect=AbortFlow("already_configured"),
        ),
        pytest.raises(AbortFlow) as exc_info,
    ):
        await flow._async_process_rest_api_input(
            {CONF_IP_ADDRESS: "1.2.3.4", CONF_TOKEN: "validtok"}
        )
    assert exc_info.value.reason == "already_configured"


@pytest.mark.asyncio
async def test_cf_helpers_process_rest_api_input_success(hass_mock):
    """Test _async_process_rest_api_input success paths for SmartThings and generic REST devices."""
    # 1. ST discovered device_id
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_HVAC}
    with (
        patch(
            "custom_components.climate_ip.connection_aiohttp.ConnectionAiohttp8888.async_validate_rest_device",
            new_callable=AsyncMock,
            return_value="st_disc_id",
        ) as mock_val,
        patch.object(
            flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_id,
        patch.object(flow, "_abort_if_unique_id_configured") as mock_abort_if,
        patch.object(
            flow,
            "_create_entry",
            new_callable=AsyncMock,
            return_value={"type": FlowResultType.CREATE_ENTRY},
        ) as mock_create,
    ):
        res = await flow._async_process_rest_api_input(
            {
                CONF_IP_ADDRESS: "1.2.3.4",
                CONF_TOKEN: "validtok123",
                CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_HVAC,
                CONF_POLL_INTERVAL: "",
            }
        )
        assert res["type"] == FlowResultType.CREATE_ENTRY
        assert flow.flow_data[CONF_DEVICE_ID] == "st_disc_id"
        assert flow.flow_data["unique_id"] == "st_disc_id"
        assert (
            flow.flow_data[CONF_CONFIG_FILE]
            == DEVICE_TYPE_TO_CONFIG_FILE[DEVICE_TYPE_SMARTTHINGS_HVAC]
        )
        assert flow.flow_data[CONF_POLL_INTERVAL] is None
        mock_val.assert_called_once_with(
            hass_mock, "1.2.3.4", "validtok123", fetch_device_id=True
        )
        mock_set_id.assert_called_once_with("st_disc_id")
        mock_abort_if.assert_called_once()
        mock_create.assert_called_once()

    # 2. ST unique_id fallback from token suffix
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_DHW}
    with (
        patch(
            "custom_components.climate_ip.connection_aiohttp.ConnectionAiohttp8888.async_validate_rest_device",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(
            flow,
            "_create_entry",
            new_callable=AsyncMock,
            return_value={"type": FlowResultType.CREATE_ENTRY},
        ),
    ):
        res = await flow._async_process_rest_api_input(
            {
                CONF_IP_ADDRESS: "1.2.3.4",
                CONF_TOKEN: "12345678tok",
                CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_DHW,
            }
        )
        assert res["type"] == FlowResultType.CREATE_ENTRY
        assert flow.flow_data["unique_id"] == f"{DEVICE_TYPE_SMARTTHINGS_DHW}_45678tok"

    # 3. ST with existing device_id skips fetch
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_ID: "already_have_dev_id"}
    with (
        patch(
            "custom_components.climate_ip.connection_aiohttp.ConnectionAiohttp8888.async_validate_rest_device",
            new_callable=AsyncMock,
            return_value=None,
        ) as mock_val,
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(
            flow,
            "_create_entry",
            new_callable=AsyncMock,
            return_value={"type": FlowResultType.CREATE_ENTRY},
        ),
    ):
        res = await flow._async_process_rest_api_input(
            {
                CONF_IP_ADDRESS: "1.2.3.4",
                CONF_TOKEN: "validtok123",
                CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_HVAC,
                CONF_POLL_INTERVAL: "",
            }
        )
        assert res["type"] == FlowResultType.CREATE_ENTRY
        mock_val.assert_called_once_with(
            hass_mock, "1.2.3.4", "validtok123", fetch_device_id=False
        )

    # 4. Non-ST with MAC creates entry
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_DHW}
    with (
        patch(
            "custom_components.climate_ip.connection_aiohttp.ConnectionAiohttp8888.async_validate_rest_device",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_id,
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(
            flow,
            "_create_entry",
            new_callable=AsyncMock,
            return_value={"type": FlowResultType.CREATE_ENTRY},
        ) as mock_create,
    ):
        res = await flow._async_process_rest_api_input(
            {
                CONF_IP_ADDRESS: "1.2.3.4",
                CONF_TOKEN: "validtok123",
                CONF_MAC: "00:11:22:33:44:55",
                CONF_DEVICE_TYPE: "generic_rest",
            }
        )
        assert res["type"] == FlowResultType.CREATE_ENTRY
        assert flow.flow_data["unique_id"] == "00:11:22:33:44:55"
        mock_set_id.assert_called_once_with("00:11:22:33:44:55")
        mock_create.assert_called_once()


# -----------------------------------------------------------------------------
# 8. Progress Steps, Pairing Fallback, Token & Test Result Handlers
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cf_helpers_run_progress_step(hass_mock):
    """Test _async_run_progress_step starts task/shows progress and consumes completed tasks."""
    # 1. Starts task and shows progress
    flow = _new_flow(hass_mock)
    mock_task = MagicMock()
    mock_task.done.return_value = False
    hass_mock.async_create_task.return_value = mock_task

    async def sample_coro():
        return {"ok": True}

    res = await flow._async_run_progress_step(
        step_id="step_x",
        progress_action="acting_x",
        coro_factory=sample_coro,
        on_complete=AsyncMock(),
        description_placeholders=lambda: {"k": "v"},
    )
    assert res["type"] == FlowResultType.SHOW_PROGRESS
    assert res["step_id"] == "step_x"
    assert res["progress_action"] == "acting_x"
    assert res["description_placeholders"] == {"k": "v"}
    hass_mock.async_create_task.assert_called_once()
    passed_coro = hass_mock.async_create_task.call_args[0][0]
    assert inspect.iscoroutine(passed_coro)
    await passed_coro

    # 2. Done task consumes and calls on_complete
    flow = _new_flow(hass_mock)
    done_task = MagicMock()
    done_task.done.return_value = True
    flow.task = done_task
    mock_on_complete = AsyncMock(return_value={"type": FlowResultType.CREATE_ENTRY})
    with patch.object(
        flow, "_consume_completed_task", return_value={"ok": True}
    ) as mock_consume:
        res2 = await flow._async_run_progress_step(
            step_id="step_y",
            progress_action="acting_y",
            coro_factory=AsyncMock(),
            on_complete=mock_on_complete,
            description_placeholders={"k": "v"},
        )
        assert res2["type"] == FlowResultType.CREATE_ENTRY
        mock_consume.assert_called_once()
        mock_on_complete.assert_called_once_with({"ok": True})


@pytest.mark.asyncio
async def test_cf_helpers_progress_step_delegates(hass_mock):
    """Test _async_step_initiate_pairing, _async_step_await_button, and _async_step_test_connection."""
    # 1. initiate_pairing: acquirer is None -> abort; valid -> delegates
    flow = _new_flow(hass_mock)
    res = await flow._async_step_initiate_pairing()
    assert res["type"] == FlowResultType.ABORT
    assert res["reason"] == "flow_state_lost"

    flow = _new_flow(hass_mock)
    flow.acquirer = MagicMock()
    with patch.object(
        flow,
        "_async_run_progress_step",
        new_callable=AsyncMock,
        return_value={"type": FlowResultType.SHOW_PROGRESS},
    ) as mock_run:
        res = await flow._async_step_initiate_pairing()
        assert res["type"] == FlowResultType.SHOW_PROGRESS
        mock_run.assert_called_once_with(
            step_id="initiate_pairing",
            progress_action="initiating_pairing",
            coro_factory=flow._initiate_pairing_safe,
            on_complete=flow._async_handle_initiate_pairing_result,
        )

    # 2. await_button: acquirer is None -> abort; valid -> delegates with placeholders
    flow = _new_flow(hass_mock)
    res = await flow._async_step_await_button()
    assert res["type"] == FlowResultType.ABORT
    assert res["reason"] == "flow_state_lost"

    flow = _new_flow(hass_mock)
    flow.acquirer = MagicMock()
    flow.flow_data = {CONF_IP_ADDRESS: "1.2.3.4"}
    with patch.object(
        flow,
        "_async_run_progress_step",
        new_callable=AsyncMock,
        return_value={"type": FlowResultType.SHOW_PROGRESS},
    ) as mock_run:
        res = await flow._async_step_await_button()
        assert res["type"] == FlowResultType.SHOW_PROGRESS
        mock_run.assert_called_once()
        assert mock_run.call_args.kwargs["step_id"] == "await_button"
        assert mock_run.call_args.kwargs["progress_action"] == "awaiting_button_press"
        ph_func = mock_run.call_args.kwargs["description_placeholders"]
        assert ph_func() == {"ip_address": "1.2.3.4"}
        flow.flow_data.clear()
        assert ph_func() == {"ip_address": ""}

    # 3. test_connection: delegates with placeholders
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_IP_ADDRESS: "10.0.0.1"}
    with patch.object(
        flow,
        "_async_run_progress_step",
        new_callable=AsyncMock,
        return_value={"type": FlowResultType.SHOW_PROGRESS},
    ) as mock_run:
        res = await flow._async_step_test_connection()
        assert res["type"] == FlowResultType.SHOW_PROGRESS
        mock_run.assert_called_once()
        assert mock_run.call_args.kwargs["step_id"] == "test_connection"
        assert mock_run.call_args.kwargs["progress_action"] == "testing_connection"
        ph_func = mock_run.call_args.kwargs["description_placeholders"]
        assert ph_func() == {"ip_address": "10.0.0.1"}
        flow.flow_data.clear()
        assert ph_func() == {"ip_address": ""}


@pytest.mark.asyncio
async def test_cf_helpers_handle_initiate_pairing_and_fallback(hass_mock):
    """Test _async_handle_initiate_pairing_result and _async_attempt_pairing_fallback."""
    # 1. Initiate pairing result success
    flow = _new_flow(hass_mock)
    res = await flow._async_handle_initiate_pairing_result(
        {"ok": True, "config": {"port": 8888}}
    )
    assert res["type"] == FlowResultType.SHOW_PROGRESS_DONE
    assert res["step_id"] == "await_button"
    assert flow.flow_data["preferred_connection"] == {"port": 8888}

    # 2. Initiate pairing result failure calls fallback
    flow = _new_flow(hass_mock)
    with patch.object(
        flow,
        "_async_attempt_pairing_fallback",
        new_callable=AsyncMock,
        return_value={
            "type": FlowResultType.SHOW_PROGRESS_DONE,
            "step_id": "handle_error",
        },
    ) as mock_fb:
        res = await flow._async_handle_initiate_pairing_result(
            {"ok": False, "error": "conn_fail"}
        )
        assert res["step_id"] == "handle_error"
        mock_fb.assert_called_once_with({"ok": False, "error": "conn_fail"})

    # 3. Fallback 2878 -> 8888
    flow = _new_flow(hass_mock)
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_IP_ADDRESS: "1.2.3.4",
        CONF_CERT: "user_cert.pem",
    }
    mock_acquirer = AsyncMock()
    flow.acquirer = mock_acquirer
    with (
        patch.object(
            flow,
            "_load_auth_flow_config",
            new_callable=AsyncMock,
            return_value={"auth": "8888"},
        ) as mock_load_auth,
        patch.object(flow, "_initiate_pairing_safe", new_callable=AsyncMock),
    ):
        hass_mock.async_create_task.return_value = MagicMock()
        res = await flow._async_attempt_pairing_fallback({"ok": False})
        assert res["type"] == FlowResultType.SHOW_PROGRESS
        assert res["step_id"] == "initiate_pairing"
        assert flow.flow_data[CONF_DEVICE_TYPE] == DEVICE_TYPE_SAMSUNG_8888
        assert flow.flow_data[CONF_CERT] == "user_cert.pem"
        assert flow.flow_data["_fallback_attempted"] is True
        mock_acquirer.async_close.assert_called_once()
        mock_load_auth.assert_called_once_with(DEVICE_TYPE_SAMSUNG_8888)
        assert flow.acquirer is not None
        assert flow.acquirer.hass is hass_mock
        assert flow.acquirer.auth_config == {"auth": "8888"}
        assert flow.acquirer.user_cert_path == "user_cert.pem"

    # 4. Fallback 8888 -> 2878
    flow = _new_flow(hass_mock)
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_8888,
        CONF_IP_ADDRESS: "1.2.3.4",
        CONF_CERT: "custom_cert.pem",
    }
    with (
        patch.object(
            flow,
            "_load_auth_flow_config",
            new_callable=AsyncMock,
            return_value={"auth": "2878"},
        ) as mock_load_auth,
        patch.object(flow, "_initiate_pairing_safe", new_callable=AsyncMock),
    ):
        hass_mock.async_create_task.return_value = MagicMock()
        res = await flow._async_attempt_pairing_fallback({"ok": False})
        assert res["type"] == FlowResultType.SHOW_PROGRESS
        assert flow.flow_data[CONF_DEVICE_TYPE] == DEVICE_TYPE_SAMSUNG_2878
        assert flow.flow_data["_fallback_attempted"] is True
        mock_load_auth.assert_called_once_with(DEVICE_TYPE_SAMSUNG_2878)
        assert flow.acquirer is not None
        assert flow.acquirer.hass is hass_mock
        assert flow.acquirer.auth_config == {"auth": "2878"}
        assert flow.acquirer.user_cert_path == "custom_cert.pem"

    # 5. Fallback already attempted -> handle_error
    flow = _new_flow(hass_mock)
    flow.flow_data = {"_fallback_attempted": True}
    res = await flow._async_attempt_pairing_fallback(
        {
            "ok": False,
            "error": "pairing_connection_failed",
            "error_details": "port unreachable",
        }
    )
    assert res["type"] == FlowResultType.SHOW_PROGRESS_DONE
    assert res["step_id"] == "handle_error"
    assert flow.flow_data["error_key"] == "pairing_connection_failed"
    assert flow.flow_data["error_details"] == "port unreachable"

    res_no_err = await flow._async_attempt_pairing_fallback({"ok": False})
    assert res_no_err["step_id"] == "handle_error"
    assert flow.flow_data["error_key"] == "unknown_error"


@pytest.mark.asyncio
async def test_cf_helpers_handle_acquired_token(hass_mock):
    """Test _async_handle_acquired_token across sanitizer rejection, 2878, 8888, and errors."""
    # 1. Rejected by sanitizer
    flow = _new_flow(hass_mock)
    with patch("custom_components.climate_ip.helpers.sanitize_token", return_value=""):
        res = await flow._async_handle_acquired_token(
            {"ok": True, "token": "malformed_token"}
        )
        assert res["type"] == FlowResultType.SHOW_PROGRESS_DONE
        assert res["step_id"] == "handle_error"
        assert flow.flow_data["error_key"] == "token_acquisition_failed"

    # 2. 2878 advances to test_connection, and empty token calls sanitize_token("")
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
    res = await flow._async_handle_acquired_token(
        {"ok": True, "token": "valid_token_123"}
    )
    assert res["type"] == FlowResultType.SHOW_PROGRESS_DONE
    assert res["step_id"] == "test_connection"
    assert flow.flow_data[CONF_TOKEN] == "valid_token_123"

    with patch(
        "custom_components.climate_ip.helpers.sanitize_token", return_value=""
    ) as mock_sanitize:
        res_empty = await flow._async_handle_acquired_token({"ok": True})
        assert res_empty["step_id"] == "handle_error"
        assert flow.flow_data["error_key"] == "token_acquisition_failed"
        mock_sanitize.assert_called_once_with("")

    # 3. 8888 advances to discover_uuid
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_8888}
    res = await flow._async_handle_acquired_token(
        {"ok": True, "token": "valid_token_123"}
    )
    assert res["type"] == FlowResultType.SHOW_PROGRESS_DONE
    assert res["step_id"] == "discover_uuid"
    assert flow.flow_data[CONF_TOKEN] == "valid_token_123"

    # 4. Error result sets error_key and error_details
    flow = _new_flow(hass_mock)
    res = await flow._async_handle_acquired_token(
        {
            "ok": False,
            "error": "token_timeout",
            "error_details": "button was not pressed",
        }
    )
    assert res["type"] == FlowResultType.SHOW_PROGRESS_DONE
    assert res["step_id"] == "handle_error"
    assert flow.flow_data["error_key"] == "token_timeout"
    assert flow.flow_data["error_details"] == "button was not pressed"


@pytest.mark.asyncio
async def test_cf_helpers_handle_test_connection_result(hass_mock):
    """Test _async_handle_test_connection_result routing on ok and token cleanup on failure."""
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_8888}
    assert (await flow._async_handle_test_connection_result({"ok": True}))[
        "step_id"
    ] == "discover_uuid"

    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_8888,
        "device_id": "uuid_dev",
    }
    assert (await flow._async_handle_test_connection_result({"ok": True}))[
        "step_id"
    ] == "create_entry"

    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
    assert (await flow._async_handle_test_connection_result({"ok": True}))[
        "step_id"
    ] == "create_entry"

    flow.flow_data = {CONF_TOKEN: "invalid_tok"}
    res = await flow._async_handle_test_connection_result(
        {"ok": False, "error": "invalid_auth"}
    )
    assert res["type"] == FlowResultType.SHOW_PROGRESS_DONE
    assert res["step_id"] == "handle_error"
    assert flow.flow_data["error_key"] == "invalid_auth"
    assert CONF_TOKEN not in flow.flow_data

    flow.flow_data = {}
    res2 = await flow._async_handle_test_connection_result({"ok": False})
    assert res2["step_id"] == "handle_error"
    assert flow.flow_data["error_key"] == "cannot_connect"
    assert CONF_TOKEN not in flow.flow_data


# -----------------------------------------------------------------------------
# 9. Error Step Builder, Entry Creation, & Reconfigure Input Processing
# -----------------------------------------------------------------------------


def test_cf_helpers_build_error_step_result():
    """Test _async_build_error_step_result across fatal abort and form retry variants."""
    # 1. Fatal pairing_connection_failed aborts
    flow = _new_flow()
    flow.flow_data = {
        "error_key": "pairing_connection_failed",
        "error_details": "Connection refused",
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_IP_ADDRESS: "192.168.1.10",
    }
    res = flow._async_build_error_step_result()
    assert res["type"] == FlowResultType.ABORT
    assert res["reason"] == "pairing_connection_failed"
    assert res["description_placeholders"] == {
        "ip_address": "192.168.1.10",
        "error_details": "Connection refused",
    }

    # 2. MIM-H03 with mac_resolve_failed
    flow = _new_flow()
    flow.flow_data = {
        "error_key": "mac_resolve_failed",
        CONF_DEVICE_TYPE: DEVICE_TYPE_MIM_H03,
    }
    with patch.object(
        flow, "_get_samsung_8888_schema", return_value="schema_8888"
    ) as mock_schema:
        res1 = flow._async_build_error_step_result()
        assert res1["type"] == FlowResultType.FORM
        assert res1["step_id"] == "mim_h03"
        assert res1["errors"]["base"] == "mac_resolve_failed"
        mock_schema.assert_called_once_with(mac_required=True)

    # 3. Samsung 8888 with timeout_connect
    flow = _new_flow()
    flow.flow_data = {
        "error_key": "timeout_connect",
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_8888,
        CONF_IP_ADDRESS: "10.0.0.2",
    }
    with patch.object(
        flow, "_get_samsung_8888_schema", return_value="schema_8888"
    ) as mock_8888:
        res2 = flow._async_build_error_step_result()
        assert res2["type"] == FlowResultType.FORM
        assert res2["step_id"] == "samsung_8888"
        assert res2["errors"][CONF_IP_ADDRESS] == "timeout_connect"
        mock_8888.assert_called_once_with(mac_required=False)

    # 4. Samsung 2878 with invalid_auth and fallback error_key
    flow = _new_flow()
    flow.flow_data = {
        "error_key": "invalid_auth",
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
    }
    with patch.object(
        flow, "_get_samsung_2878_schema", return_value="schema_2878"
    ) as mock_2878:
        res3 = flow._async_build_error_step_result()
        assert res3["type"] == FlowResultType.FORM
        assert res3["step_id"] == "samsung_2878"
        assert res3["errors"]["base"] == "invalid_auth"
        mock_2878.assert_called_once_with(mac_required=False)

    flow = _new_flow()
    flow.flow_data = {
        "error_key": "unknown_failure",
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
    }
    with patch.object(flow, "_get_samsung_2878_schema", return_value="schema_2878"):
        res4 = flow._async_build_error_step_result()
        assert res4["type"] == FlowResultType.FORM
        assert res4["step_id"] == "samsung_2878"
        assert res4["errors"]["base"] == "unknown_failure"


@pytest.mark.asyncio
async def test_cf_helpers_create_entry_standard_and_smartthings():
    """Test _create_entry for standard AC, SmartThings ID/title generation, and transient cleanup."""
    # 1. Missing unique_id on non-ST aborts
    flow = _new_flow()
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
    res = await flow._create_entry()
    assert res["type"] == FlowResultType.ABORT
    assert res["reason"] == "no_mac_address_found"

    # 2. ST generates unique_id and title, strips transient keys
    flow = _new_flow()
    flow.context = {"source": SOURCE_USER}
    with (
        patch.object(
            flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_id,
        patch.object(flow, "_abort_if_unique_id_configured") as mock_abort_if,
    ):
        flow.flow_data = {
            CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_HVAC,
            CONF_DEVICE_ID: "st_custom_id",
            CONF_DISCOVERED_DEVICES: ["temp_dev"],
        }
        res = await flow._create_entry()
        assert res["type"] == FlowResultType.CREATE_ENTRY
        assert res["title"] == "Samsung Smartthings Hvac"
        assert (
            flow.flow_data["unique_id"]
            == f"{DEVICE_TYPE_SMARTTHINGS_HVAC}_st_custom_id"
        )
        assert CONF_DISCOVERED_DEVICES not in res["data"]
        mock_set_id.assert_called_once_with(
            f"{DEVICE_TYPE_SMARTTHINGS_HVAC}_st_custom_id"
        )
        mock_abort_if.assert_called_once()

    # 3. ST fallback unique_id from 8-char token, IP, and default
    flow = _new_flow()
    flow.context = {"source": SOURCE_USER}
    with (
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_abort_if_unique_id_configured"),
    ):
        flow.flow_data = {
            CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_DHW,
            CONF_TOKEN: "12345678",
        }
        await flow._create_entry()
        assert flow.flow_data["unique_id"] == f"{DEVICE_TYPE_SMARTTHINGS_DHW}_12345678"

        flow.flow_data = {
            CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_DHW,
            CONF_IP_ADDRESS: "10.0.0.9",
        }
        await flow._create_entry()
        assert flow.flow_data["unique_id"] == f"{DEVICE_TYPE_SMARTTHINGS_DHW}_10.0.0.9"

        flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_DHW}
        await flow._create_entry()
        assert flow.flow_data["unique_id"] == f"{DEVICE_TYPE_SMARTTHINGS_DHW}_default"

    # 4. Preexisting unique_id preserved
    flow = _new_flow()
    flow.context = {"source": SOURCE_USER}
    with (
        patch.object(
            flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_id,
        patch.object(flow, "_abort_if_unique_id_configured"),
    ):
        flow.flow_data = {
            CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
            "unique_id": "preexisting_uid_123",
            CONF_MAC: "001122334455",
        }
        res = await flow._create_entry()
        assert res["type"] == FlowResultType.CREATE_ENTRY
        assert flow.flow_data["unique_id"] == "preexisting_uid_123"
        mock_set_id.assert_called_once_with("preexisting_uid_123")

    # 5. 8888 appends MAC to title
    flow = _new_flow()
    flow.context = {"source": SOURCE_USER}
    with (
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_abort_if_unique_id_configured"),
    ):
        flow.flow_data = {
            CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_8888,
            CONF_MAC: "001122334455",
            "name": "Custom Name",
        }
        res = await flow._create_entry()
        assert res["type"] == FlowResultType.CREATE_ENTRY
        assert res["title"] == "Custom Name (001122334455)"

    # 6. Deletes placeholder device_id values
    flow = _new_flow()
    flow.context = {"source": SOURCE_USER}
    with (
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_abort_if_unique_id_configured"),
    ):
        for val in ("0", "main", "", "None"):
            flow.flow_data = {
                CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
                CONF_MAC: "112233445566",
                CONF_DEVICE_ID: val,
            }
            res = await flow._create_entry()
            assert CONF_DEVICE_ID not in res["data"]


@pytest.mark.asyncio
async def test_cf_helpers_create_entry_reauth_and_reconfigure(hass_mock):
    """Test _create_entry handles reauth and reconfigure sources via async_update_reload_and_abort."""
    flow = _new_flow()

    # 1. Reauth
    mock_reauth = MagicMock()
    flow.reauth_entry = mock_reauth
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_MAC: "112233445566",
        CONF_TOKEN: "new_token",
        CONF_DISCOVERED_DEVICES: ["transient"],
    }
    with (
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "async_update_reload_and_abort") as mock_update,
    ):
        mock_update.return_value = {
            "type": FlowResultType.ABORT,
            "reason": "reauth_successful",
        }
        res1 = await flow._create_entry()
        assert res1["type"] == FlowResultType.ABORT
        assert res1["reason"] == "reauth_successful"
        mock_update.assert_called_once()
        assert mock_update.call_args.args[0] is mock_reauth
        assert mock_update.call_args.kwargs["reason"] == "reauth_successful"
        passed_data = mock_update.call_args.kwargs["data"]
        assert CONF_DISCOVERED_DEVICES not in passed_data
        assert passed_data[CONF_TOKEN] == "new_token"

    # 2. Reconfigure
    flow.reauth_entry = None
    flow.context = {"source": SOURCE_RECONFIGURE}
    mock_rec_entry = MagicMock()
    mock_rec_entry.data = {"old_setting": True}
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_MAC: "112233445566",
        CONF_TOKEN: "reconfig_token",
    }
    with (
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_get_reconfigure_entry", return_value=mock_rec_entry),
        patch.object(flow, "async_update_reload_and_abort") as mock_update2,
    ):
        mock_update2.return_value = {
            "type": FlowResultType.ABORT,
            "reason": "reconfigure_successful",
        }
        res2 = await flow._create_entry()
        assert res2["type"] == FlowResultType.ABORT
        assert res2["reason"] == "reconfigure_successful"
        mock_update2.assert_called_once()
        assert mock_update2.call_args.args[0] is mock_rec_entry
        assert mock_update2.call_args.kwargs["reason"] == "reconfigure_successful"
        passed_data2 = mock_update2.call_args.kwargs["data"]
        assert passed_data2["old_setting"] is True
        assert passed_data2[CONF_TOKEN] == "reconfig_token"

    # 3. Reauth unique_id mismatch aborts
    entry = MockConfigEntry(domain=DOMAIN, unique_id="dev_1", data={})
    hass_mock.config_entries.async_get_known_entry.return_value = entry
    hass_mock.config_entries.async_entry_for_domain_unique_id.return_value = None

    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_REAUTH, "entry_id": entry.entry_id}
    flow.reauth_entry = entry
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_HVAC,
        CONF_DEVICE_ID: "dev_2",
        CONF_TOKEN: "new_token",
    }

    with (
        patch.object(flow, "async_update_reload_and_abort") as mock_update,
        pytest.raises(AbortFlow) as exc_info,
    ):
        await flow._create_entry()

    assert exc_info.value.reason == "unique_id_mismatch"
    mock_update.assert_not_called()

    # 4. Reconfigure pairing unique_id mismatch aborts
    rec_entry = MockConfigEntry(domain=DOMAIN, unique_id="112233445566", data={})
    hass_mock.config_entries.async_get_known_entry.return_value = rec_entry
    hass_mock.config_entries.async_entry_for_domain_unique_id.return_value = None

    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_RECONFIGURE, "entry_id": rec_entry.entry_id}
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_MAC: "AABBCCDDEEFF",
        CONF_TOKEN: "new_token",
    }

    with (
        patch.object(flow, "async_update_reload_and_abort") as mock_update,
        pytest.raises(AbortFlow) as exc_info,
    ):
        await flow._create_entry()

    assert exc_info.value.reason == "unique_id_mismatch"
    mock_update.assert_not_called()


@pytest.mark.asyncio
async def test_cf_helpers_process_reconfigure_input_validation_and_errors(hass_mock):
    """Test _async_process_reconfigure_input validation, mismatch abort, cert error, and connection failures."""
    # 1. MAC resolve failed
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
    rec_entry = MagicMock(unique_id="112233445566")
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value="mac_resolve_failed",
        ),
        patch.object(
            flow, "_current_reconfigure_suggested", return_value={"ip": "1.1.1.1"}
        ),
        patch.object(
            flow,
            "_async_show_reconfigure_form",
            return_value={"type": FlowResultType.FORM},
        ) as mock_form,
    ):
        res = await flow._async_process_reconfigure_input(
            rec_entry, {CONF_IP_ADDRESS: "1.1.1.1"}
        )
        assert res["type"] == FlowResultType.FORM
        mock_form.assert_called_once_with(
            {"base": "mac_resolve_failed"}, {"ip": "1.1.1.1"}
        )

    # 2. MAC mismatch aborts
    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_RECONFIGURE, "entry_id": "rec_entry_1"}
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
    rec_entry = MagicMock(unique_id="112233445566")
    with (
        patch.object(flow, "_get_reconfigure_entry", return_value=rec_entry),
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        pytest.raises(AbortFlow) as exc_info,
    ):
        await flow._async_process_reconfigure_input(
            rec_entry, {CONF_IP_ADDRESS: "1.1.1.1", CONF_MAC: "AABBCCDDEEFF"}
        )
    assert exc_info.value.reason == "unique_id_mismatch"

    # 3. entry.unique_id is None does not abort mismatch
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
    rec_entry = MagicMock(unique_id=None, title="Test AC", data={"old": "data"})
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow, "_async_validate_cert_path", new_callable=AsyncMock, return_value=True
        ),
        patch.object(
            flow,
            "_test_connection_safe",
            new_callable=AsyncMock,
            return_value={"ok": True},
        ),
        patch.object(
            flow,
            "async_update_reload_and_abort",
            return_value={
                "type": FlowResultType.ABORT,
                "reason": "reconfigure_successful",
            },
        ) as mock_abort_success,
    ):
        res = await flow._async_process_reconfigure_input(
            rec_entry,
            {
                CONF_IP_ADDRESS: "1.1.1.1",
                CONF_MAC: "112233445566",
                CONF_TOKEN: "validtok123",
            },
        )
        assert res["type"] == FlowResultType.ABORT
        assert res["reason"] == "reconfigure_successful"
        mock_abort_success.assert_called_once()

    # 4. Cert not found
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
    rec_entry = MagicMock(unique_id="112233445566")
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow,
            "_async_validate_cert_path",
            new_callable=AsyncMock,
            return_value=False,
        ),
        patch.object(flow, "_current_reconfigure_suggested", return_value={}),
        patch.object(
            flow,
            "_async_show_reconfigure_form",
            return_value={"type": FlowResultType.FORM},
        ) as mock_form,
    ):
        res = await flow._async_process_reconfigure_input(
            rec_entry,
            {
                CONF_IP_ADDRESS: "1.1.1.1",
                CONF_MAC: "112233445566",
                CONF_CERT: "bad.pem",
            },
        )
        assert res["type"] == FlowResultType.FORM
        mock_form.assert_called_once_with({"base": "cert_not_found"}, {})

    # 5. Connection test failed (explicit error and fallback)
    user_input = {
        CONF_IP_ADDRESS: "1.1.1.1",
        CONF_MAC: "112233445566",
        CONF_TOKEN: "valid_token",
    }
    for conn_res, expected_err in (
        ({"ok": False, "error": "invalid_auth"}, "invalid_auth"),
        ({"ok": False}, "cannot_connect"),
    ):
        flow = _new_flow(hass_mock)
        flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
        rec_entry = MagicMock(
            unique_id="112233445566", title="Test AC", data={"old": "val"}
        )
        with (
            patch.object(
                flow,
                "_async_resolve_mac_and_set_unique_id",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch.object(
                flow,
                "_async_validate_cert_path",
                new_callable=AsyncMock,
                return_value=True,
            ),
            patch.object(
                flow,
                "_test_connection_safe",
                new_callable=AsyncMock,
                return_value=conn_res,
            ),
            patch.object(
                flow,
                "_current_reconfigure_suggested",
                return_value={"ip_address": "1.1.1.1"},
            ),
            patch.object(
                flow,
                "_async_show_reconfigure_form",
                return_value={"type": FlowResultType.FORM},
            ) as mock_form,
            patch.object(flow, "async_update_reload_and_abort") as mock_update,
        ):
            res = await flow._async_process_reconfigure_input(rec_entry, user_input)
        assert res["type"] == FlowResultType.FORM
        mock_form.assert_called_once_with(
            {"base": expected_err},
            {"ip_address": "1.1.1.1"},
        )
        mock_update.assert_not_called()


@pytest.mark.asyncio
async def test_cf_helpers_process_reconfigure_input_success_and_pairing(hass_mock):
    """Test _async_process_reconfigure_input pairing fallback, success update, case-insensitive MAC, empty cert, and ST."""
    # 1. Missing token triggers pairing
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
    rec_entry = MagicMock(unique_id="112233445566")
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow, "_async_validate_cert_path", new_callable=AsyncMock, return_value=True
        ),
        patch.object(
            flow,
            "_load_auth_flow_config",
            new_callable=AsyncMock,
            return_value={"auth": "cfg"},
        ) as mock_load_auth,
        patch.object(
            flow,
            "async_step_initiate_pairing",
            new_callable=AsyncMock,
            return_value={"type": FlowResultType.SHOW_PROGRESS},
        ) as mock_pair,
    ):
        res = await flow._async_process_reconfigure_input(
            rec_entry,
            {
                CONF_IP_ADDRESS: "1.1.1.1",
                CONF_MAC: "112233445566",
                CONF_TOKEN: "",
                CONF_CERT: "/path/cert.pem",
            },
        )
        assert res["type"] == FlowResultType.SHOW_PROGRESS
        mock_pair.assert_called_once()
        mock_load_auth.assert_called_once_with(DEVICE_TYPE_SAMSUNG_2878)
        assert flow.flow_data[CONF_IP_ADDRESS] == "1.1.1.1"
        assert flow.flow_data[CONF_CERT] == "/path/cert.pem"
        assert flow.acquirer is not None
        assert flow.acquirer.auth_config == {"auth": "cfg"}
        assert flow.acquirer.hass is hass_mock
        assert flow.acquirer.ip_address == "1.1.1.1"
        assert flow.acquirer.user_cert_path == "/path/cert.pem"

    # 2. Success updates entry
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
    rec_entry = MagicMock(
        unique_id="112233445566", title="Test AC", data={"old": "val"}
    )
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow, "_async_validate_cert_path", new_callable=AsyncMock, return_value=True
        ),
        patch.object(
            flow,
            "_test_connection_safe",
            new_callable=AsyncMock,
            return_value={"ok": True},
        ),
        patch.object(
            flow,
            "async_update_reload_and_abort",
            return_value={
                "type": FlowResultType.ABORT,
                "reason": "reconfigure_successful",
            },
        ) as mock_update,
    ):
        res = await flow._async_process_reconfigure_input(
            rec_entry,
            {
                CONF_IP_ADDRESS: "1.1.1.1",
                CONF_MAC: "112233445566",
                CONF_TOKEN: "valid_token",
            },
        )
        assert res["reason"] == "reconfigure_successful"
        mock_update.assert_called_once()
        passed_data = mock_update.call_args.kwargs["data"]
        assert passed_data["old"] == "val"
        assert passed_data[CONF_TOKEN] == "valid_token"

    # 3. Case-insensitive MAC match
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
    rec_entry = MagicMock(
        unique_id="AA:BB:CC:DD:EE:FF", title="Test AC", data={"old": "val"}
    )
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ) as mock_resolve,
        patch.object(
            flow, "_async_validate_cert_path", new_callable=AsyncMock, return_value=True
        ),
        patch.object(
            flow,
            "_test_connection_safe",
            new_callable=AsyncMock,
            return_value={"ok": True},
        ),
        patch.object(
            flow,
            "async_update_reload_and_abort",
            return_value={
                "type": FlowResultType.ABORT,
                "reason": "reconfigure_successful",
            },
        ) as mock_update,
    ):
        res = await flow._async_process_reconfigure_input(
            rec_entry,
            {
                CONF_IP_ADDRESS: "1.1.1.1",
                CONF_MAC: "aa:bb:cc:dd:ee:ff",
                CONF_TOKEN: "valid_token",
            },
        )
        assert res["reason"] == "reconfigure_successful"
        mock_resolve.assert_called_once_with(
            ip_address="1.1.1.1", mac_address="aa:bb:cc:dd:ee:ff"
        )
        mock_update.assert_called_once()

    # 4. Empty cert clears and warns
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}
    rec_entry = MagicMock(
        unique_id="112233445566", title="Test AC", data={"old": "val"}
    )
    with (
        patch.object(
            flow,
            "_async_resolve_mac_and_set_unique_id",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            flow,
            "_test_connection_safe",
            new_callable=AsyncMock,
            return_value={"ok": True},
        ),
        patch.object(
            flow,
            "async_update_reload_and_abort",
            return_value={
                "type": FlowResultType.ABORT,
                "reason": "reconfigure_successful",
            },
        ),
        patch("logging.Logger.warning") as mock_warn,
    ):
        res = await flow._async_process_reconfigure_input(
            rec_entry,
            {
                CONF_IP_ADDRESS: "1.1.1.1",
                CONF_MAC: "112233445566",
                CONF_TOKEN: "valid_token",
                CONF_CERT: "",
            },
        )
        assert res["reason"] == "reconfigure_successful"
        mock_warn.assert_any_call("Reconfigure: certificate path was cleared")

    # 5. SmartThings skips MAC resolution
    flow = _new_flow(hass_mock)
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SMARTTHINGS_HVAC}
    rec_entry = MagicMock(unique_id="st_uid_123", title="ST AC", data={"old": "val"})
    with (
        patch.object(
            flow, "_async_resolve_mac_and_set_unique_id", new_callable=AsyncMock
        ) as mock_resolve,
        patch.object(
            flow,
            "_test_connection_safe",
            new_callable=AsyncMock,
            return_value={"ok": True},
        ),
        patch.object(
            flow,
            "async_update_reload_and_abort",
            return_value={
                "type": FlowResultType.ABORT,
                "reason": "reconfigure_successful",
            },
        ),
    ):
        res = await flow._async_process_reconfigure_input(
            rec_entry,
            {CONF_IP_ADDRESS: "1.1.1.1", CONF_TOKEN: "valid_token"},
        )
        assert res["reason"] == "reconfigure_successful"
        mock_resolve.assert_not_called()


# -----------------------------------------------------------------------------
# 10. Brecha 5: _abort_if_unique_id_mismatch Enforcement in Reauth & Reconfigure
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cf_helpers_legacy_colon_mac_and_none_uid_reauth_reconfigure(hass_mock):
    """Test legacy colon/lowercase unique_id normalization and None/empty unique_id compatibility."""
    hass_mock.config_entries.async_entry_for_domain_unique_id.return_value = None

    # 1. Legacy lowercase colon unique_id matches uppercase MAC in SOURCE_REAUTH
    reauth_entry = MockConfigEntry(
        domain=DOMAIN, unique_id="aa:bb:cc:dd:ee:ff", data={}
    )
    hass_mock.config_entries.async_get_known_entry.return_value = reauth_entry
    flow = _new_flow(hass_mock)
    flow.context = {"source": SOURCE_REAUTH, "entry_id": reauth_entry.entry_id}
    flow.reauth_entry = reauth_entry
    flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}

    with patch.object(
        flow,
        "async_step_test_connection",
        new_callable=AsyncMock,
        return_value={"type": FlowResultType.SHOW_PROGRESS_DONE},
    ):
        res = await flow._async_process_samsung_device_step(
            step_id="samsung_2878",
            is_8888=False,
            user_input={
                CONF_IP_ADDRESS: "1.2.3.4",
                CONF_MAC: "AA:BB:CC:DD:EE:FF",
                CONF_TOKEN: "valid_tok",
            },
        )

    assert res["type"] == FlowResultType.SHOW_PROGRESS_DONE
    assert flow.unique_id == "aa:bb:cc:dd:ee:ff"

    # 2. Legacy lowercase colon unique_id matches normalized MAC in SOURCE_RECONFIGURE
    rec_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="aa:bb:cc:dd:ee:ff",
        title="Legacy AC",
        data={CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878},
    )
    hass_mock.config_entries.async_get_known_entry.return_value = rec_entry
    rec_flow = _new_flow(hass_mock)
    rec_flow.context = {"source": SOURCE_RECONFIGURE, "entry_id": rec_entry.entry_id}
    rec_flow.flow_data = {CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878}

    with (
        patch.object(
            rec_flow,
            "_test_connection_safe",
            new_callable=AsyncMock,
            return_value={"ok": True},
        ),
        patch.object(
            rec_flow,
            "async_update_reload_and_abort",
            return_value={
                "type": FlowResultType.ABORT,
                "reason": "reconfigure_successful",
            },
        ) as mock_update,
    ):
        res_rec = await rec_flow._async_process_reconfigure_input(
            rec_entry,
            {
                CONF_IP_ADDRESS: "1.2.3.5",
                CONF_MAC: "AA:BB:CC:DD:EE:FF",
                CONF_TOKEN: "valid_tok",
            },
        )

    assert res_rec["reason"] == "reconfigure_successful"
    assert rec_flow.unique_id == "aa:bb:cc:dd:ee:ff"
    mock_update.assert_called_once()

    # 3. Legacy entry with unique_id=None or "" passes without raising
    for legacy_uid in (None, ""):
        legacy_entry = MockConfigEntry(domain=DOMAIN, unique_id=legacy_uid, data={})
        hass_mock.config_entries.async_get_known_entry.return_value = legacy_entry
        legacy_flow = _new_flow(hass_mock)
        legacy_flow.context = {
            "source": SOURCE_REAUTH,
            "entry_id": legacy_entry.entry_id,
        }
        await legacy_flow._async_abort_if_unique_id_mismatch_for_entry(
            legacy_entry, "AABBCCDDEEFF"
        )
        assert legacy_flow.unique_id is None

    # 4. Behavioral raise_on_progress=False check (kills raise_on_progress=True & dropped kwarg)
    in_progress_entry = MockConfigEntry(
        domain=DOMAIN, unique_id="aa:bb:cc:dd:ee:ff", data={}
    )
    hass_mock.config_entries.async_get_known_entry.return_value = in_progress_entry
    in_progress_flow = _new_flow(hass_mock)
    in_progress_flow.context = {
        "source": SOURCE_REAUTH,
        "entry_id": in_progress_entry.entry_id,
    }
    with patch.object(
        in_progress_flow,
        "_async_in_progress",
        side_effect=lambda include_uninitialized=False, match_context=None: (
            [{"context": {"source": SOURCE_USER}, "flow_id": "other_flow"}]
            if match_context == {"unique_id": "aa:bb:cc:dd:ee:ff"}
            else []
        ),
    ):
        await in_progress_flow._async_abort_if_unique_id_mismatch_for_entry(
            in_progress_entry, "AA:BB:CC:DD:EE:FF"
        )
    assert in_progress_flow.unique_id == "aa:bb:cc:dd:ee:ff"

    # 5. Exact raise_on_progress=False kwarg check (kills raise_on_progress=None & boolean flips)
    with (
        patch.object(
            in_progress_flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_uid,
        patch.object(in_progress_flow, "_abort_if_unique_id_mismatch") as mock_mismatch,
    ):
        await in_progress_flow._async_abort_if_unique_id_mismatch_for_entry(
            in_progress_entry, "AA:BB:CC:DD:EE:FF"
        )
    mock_set_uid.assert_awaited_once_with("aa:bb:cc:dd:ee:ff", raise_on_progress=False)
    assert mock_set_uid.call_args.kwargs["raise_on_progress"] is False
    mock_mismatch.assert_called_once_with()

    # 6. Non-reauth/non-reconfigure source returns early
    user_flow = _new_flow(hass_mock)
    user_flow.context = {"source": SOURCE_USER}
    with (
        patch.object(
            user_flow, "async_set_unique_id", new_callable=AsyncMock
        ) as mock_set_uid,
        patch.object(user_flow, "_abort_if_unique_id_mismatch") as mock_mismatch,
    ):
        await user_flow._async_abort_if_unique_id_mismatch_for_entry(
            in_progress_entry, "DIFFERENT"
        )
    mock_set_uid.assert_not_awaited()
    mock_mismatch.assert_not_called()


@pytest.mark.asyncio
async def test_cf_helpers_save_token_step_and_routing(hass_mock) -> None:
    """Verify save_token step is shown once after automatic token acquisition on new setups."""
    # 1. Acquired token marks _token_acquired
    flow = _new_flow(hass_mock)
    flow.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_IP_ADDRESS: "192.0.2.10",
    }
    res = await flow._async_handle_acquired_token({"ok": True, "token": "fresh_tok_1"})
    assert res["step_id"] == "test_connection"
    assert flow.flow_data["_token_acquired"] is True

    # 2. Successful 2878 connection with acquired token routes to save_token
    res_conn = await flow._async_handle_test_connection_result({"ok": True})
    assert res_conn["type"] == FlowResultType.SHOW_PROGRESS_DONE
    assert res_conn["step_id"] == "save_token"

    # 3. async_step_save_token(None) displays form with token & ip_address placeholders
    form_res = await flow.async_step_save_token()
    assert form_res["type"] == FlowResultType.FORM
    assert form_res["step_id"] == "save_token"
    assert form_res["last_step"] is True
    assert form_res["description_placeholders"] == {
        "ip_address": "192.0.2.10",
        "token": "fresh_tok_1",
    }

    # 3b. Missing IP/token defaults placeholders to empty strings
    empty_flow = _new_flow(hass_mock)
    empty_form = await empty_flow.async_step_save_token()
    assert empty_form["type"] == FlowResultType.FORM
    assert empty_form["step_id"] == "save_token"
    assert empty_form["last_step"] is True
    assert empty_form["description_placeholders"] == {
        "ip_address": "",
        "token": "",
    }

    # 4. Submitting save_token pops _token_acquired and creates entry cleanly
    flow.flow_data[CONF_MAC] = "F8042E000001"
    with (
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(
            flow,
            "async_create_entry",
            side_effect=lambda **kw: {"type": FlowResultType.CREATE_ENTRY, **kw},
        ),
    ):
        done_res = await flow.async_step_save_token({})
        assert done_res["type"] == FlowResultType.CREATE_ENTRY
        assert "_token_acquired" not in done_res["data"]
        assert "_token_acquired" not in flow.flow_data

        # 4b. Repeated submit when _token_acquired is absent does not raise KeyError
        done_res_repeat = await flow.async_step_save_token({})
        assert done_res_repeat["type"] == FlowResultType.CREATE_ENTRY
        assert "_token_acquired" not in flow.flow_data

    # 5. Failed test_connection clears _token_acquired
    flow_fail = _new_flow(hass_mock)
    flow_fail.flow_data = {
        CONF_TOKEN: "bad_tok",
        "_token_acquired": True,
    }
    fail_res = await flow_fail._async_handle_test_connection_result(
        {"ok": False, "error": "invalid_auth"}
    )
    assert fail_res["step_id"] == "handle_error"
    assert "_token_acquired" not in flow_fail.flow_data

    # 6. _create_entry intercepts _token_acquired on 8888/MIM-H03 setup, but bypasses on reauth/reconfigure
    flow_8888 = _new_flow(hass_mock)
    flow_8888.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_8888,
        CONF_IP_ADDRESS: "192.0.2.11",
        CONF_TOKEN: "tok_8888",
        CONF_MAC: "5CF6DC000002",
        "_token_acquired": True,
    }
    save_res = await flow_8888._create_entry()
    assert save_res["type"] == FlowResultType.FORM
    assert save_res["step_id"] == "save_token"

    flow_reauth = _new_flow(hass_mock)
    flow_reauth.reauth_entry = MockConfigEntry(
        domain=DOMAIN, unique_id="F8042E000001", data={}
    )
    flow_reauth.flow_data = {
        CONF_DEVICE_TYPE: DEVICE_TYPE_SAMSUNG_2878,
        CONF_MAC: "F8042E000001",
        CONF_TOKEN: "new_reauth_tok",
        "_token_acquired": True,
    }
    with (
        patch.object(flow_reauth, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(
            flow_reauth,
            "_async_abort_if_unique_id_mismatch_for_entry",
            new_callable=AsyncMock,
        ),
        patch.object(
            flow_reauth,
            "async_update_reload_and_abort",
            side_effect=lambda _entry, **kw: {"type": FlowResultType.ABORT, **kw},
        ),
    ):
        reauth_res = await flow_reauth._create_entry()
    assert reauth_res["reason"] == "reauth_successful"
    assert "_token_acquired" not in reauth_res["data"]
