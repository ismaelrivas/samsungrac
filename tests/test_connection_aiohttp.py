"""Canonical, orthogonal test suite for ConnectionAiohttp8888."""

from http import HTTPStatus
import logging
import os
from pathlib import Path
import ssl
from types import SimpleNamespace
from typing import Any, Self
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from custom_components.climate_ip import connection_aiohttp as conn_mod
from custom_components.climate_ip.connection_aiohttp import (
    DEFAULT_SSL_CIPHERS,
    ConnectionAiohttp8888,
)
from custom_components.climate_ip.const import (
    CONF_CERT,
    CONF_DEVICE_ID,
    CONF_INSECURE_SSL,
    CONF_KEEP_ALIVE,
    CONF_USE_HTTP,
    CONFIG_DEVICE_CONDITION_TEMPLATE,
    CONFIG_DEVICE_CONNECTION,
    CONFIG_DEVICE_CONNECTION_PARAMS,
    CONFIG_DEVICE_CONNECTION_TEMPLATE,
    MAIN_DEVICE_ID,
)
from custom_components.climate_ip.exceptions import (
    AuthError,
    CannotConnect,
    InvalidHeaderError,
)
from homeassistant.const import CONF_HOST, CONF_MAC, CONF_PORT, CONF_TOKEN
from homeassistant.helpers.json import json_dumps

_LOGGER = logging.getLogger("test_connection_aiohttp")
_TP6X_PARSER_MESSAGE = (
    "Invalid header token:\n\n  b'X-API-Version : v1.0.0'\n                 ^"
)


class StubHass:
    """Minimal Home Assistant stub executing executor jobs inline."""

    def __init__(self) -> None:
        """Initialize executor job mock."""
        self.async_add_executor_job = AsyncMock(
            spec=["__call__", "return_value"],
            side_effect=lambda func, *args: func(*args),
        )


class StubSession:
    """Minimal aiohttp ClientSession stub."""

    def __init__(self) -> None:
        """Initialize closed state and request/close mocks."""
        self.closed = False
        self.request = MagicMock(spec=["__call__", "return_value"])
        self.close = AsyncMock(spec=["__call__", "return_value"])


def _make_conn(
    config: dict[str, Any] | None = None,
    *,
    ip_address: str | None = "192.168.1.100",
    hass: Any = None,
    session: Any = None,
) -> ConnectionAiohttp8888:
    """Build a ConnectionAiohttp8888 instance with lightweight defaults."""
    cfg = {CONF_TOKEN: "test_token"} if config is None else config
    return ConnectionAiohttp8888(
        cfg,
        _LOGGER,
        hass=StubHass() if hass is None else hass,
        session=session,
        ip_address=ip_address,
    )


def _make_response(
    status: int = 200,
    text: str = "{}",
    headers: dict[str, str] | None = None,
    version: tuple[int, int] | None = (1, 1),
    connection: Any = None,
    raise_for_status_exc: BaseException | None = None,
) -> tuple[AsyncMock, AsyncMock]:
    """Create a mock aiohttp response and async context manager."""
    response = AsyncMock()
    response.status = status
    response.text = AsyncMock(return_value=text)
    response.headers = {} if headers is None else headers
    response.version = (
        MagicMock(major=version[0], minor=version[1]) if version is not None else None
    )
    response.connection = connection
    response.raise_for_status = MagicMock(side_effect=raise_for_status_exc)
    ctx = AsyncMock()
    ctx.__aenter__.return_value = response
    return response, ctx


def _make_response_error(
    status: int, message: str, cause: BaseException | None = None
) -> aiohttp.ClientResponseError:
    """Create an aiohttp.ClientResponseError with an optional __cause__."""
    err = aiohttp.ClientResponseError(
        request_info=MagicMock(), history=(), status=status, message=message
    )
    err.__cause__ = cause
    return err


def _make_tp6x_wrapped_error() -> aiohttp.ClientResponseError:
    """Replicate the ClientResponseError -> HttpProcessingError -> BadHttpMessage chain."""
    bad_msg = aiohttp.http_exceptions.BadHttpMessage(_TP6X_PARSER_MESSAGE)
    processing = aiohttp.http_exceptions.HttpProcessingError(
        code=400, message=_TP6X_PARSER_MESSAGE
    )
    processing.__cause__ = bad_msg
    return _make_response_error(400, _TP6X_PARSER_MESSAGE, processing)


def test_http_protocol_violation_detection() -> None:
    """Verify structural and wrapped HTTP protocol violation classification."""
    conn_err = aiohttp.ClientConnectorError(
        aiohttp.client_reqrep.ConnectionKey(
            "127.0.0.1", 8888, False, False, None, None, None
        ),
        OSError("Connection refused"),
    )
    assert ConnectionAiohttp8888._is_http_protocol_violation(conn_err) is False

    for exc in (
        aiohttp.http_exceptions.LineTooLong("Line too long", 8190, 4096),
        aiohttp.http_exceptions.InvalidHeader("invalid header"),
        aiohttp.http_exceptions.BadHttpMessage("bad http message"),
        aiohttp.ClientPayloadError("malformed payload"),
        ValueError("invalid header character"),
        ConnectionError("socket aborted"),
    ):
        assert ConnectionAiohttp8888._is_http_protocol_violation(exc) is True

    class BrokenStrException(Exception):
        """Exception whose __str__ raises unconditionally."""

        def __str__(self) -> str:
            raise RuntimeError("Broken __str__")

    broken = BrokenStrException()
    assert ConnectionAiohttp8888._is_http_protocol_violation(broken) is False
    with pytest.raises(RuntimeError, match="Broken __str__"):
        str(broken)
    assert (
        ConnectionAiohttp8888._is_http_protocol_violation(
            Exception("some standard network timeout")
        )
        is False
    )

    for message in (
        _TP6X_PARSER_MESSAGE,
        "INVALID HEADER value",
        "Bad header token found",
    ):
        assert (
            ConnectionAiohttp8888._is_http_protocol_violation(
                _make_response_error(400, message)
            )
            is True
        )

    assert (
        ConnectionAiohttp8888._is_http_protocol_violation(
            _make_response_error(500, "INVALID HEADER value")
        )
        is False
    )
    assert (
        ConnectionAiohttp8888._is_http_protocol_violation(
            _make_response_error(400, "unrelated")
        )
        is False
    )

    non_str_err = _make_response_error(400, "")
    non_str_err.message = None  # type: ignore[assignment]
    assert ConnectionAiohttp8888._is_http_protocol_violation(non_str_err) is False

    assert (
        ConnectionAiohttp8888._is_http_protocol_violation(_make_tp6x_wrapped_error())
        is True
    )

    middle = RuntimeError("wrapper")
    middle.__cause__ = aiohttp.http_exceptions.BadHttpMessage("x")
    assert (
        ConnectionAiohttp8888._is_http_protocol_violation(
            _make_response_error(0, "", middle)
        )
        is True
    )

    ctx_err = _make_response_error(0, "")
    ctx_err.__context__ = aiohttp.http_exceptions.BadHttpMessage("ctx")
    assert ConnectionAiohttp8888._is_http_protocol_violation(ctx_err) is True

    non_parser_chain = RuntimeError("wrapper")
    non_parser_chain.__cause__ = ValueError("other")
    assert (
        ConnectionAiohttp8888._is_http_protocol_violation(
            _make_response_error(500, "", non_parser_chain)
        )
        is False
    )


def test_static_8888_cert_and_ssl_helpers() -> None:
    """Verify match_type, resolve_8888_cert_file, and build_8888_ssl_context."""
    assert ConnectionAiohttp8888.match_type("samsung_8888_aiohttp") is True
    assert ConnectionAiohttp8888.match_type("invalid_type") is False

    expected_dir = os.path.dirname(conn_mod.__file__)
    assert ConnectionAiohttp8888.resolve_8888_cert_file("") is None
    assert ConnectionAiohttp8888.resolve_8888_cert_file(None) is None

    with (
        patch(
            "custom_components.climate_ip.helpers.resolve_cert_path",
            return_value="/resolved/ca.pem",
        ) as mock_resolve,
        patch("os.path.exists", return_value=True) as mock_exists,
    ):
        assert ConnectionAiohttp8888.resolve_8888_cert_file("ca.pem") == (
            "/resolved/ca.pem"
        )
        mock_resolve.assert_called_once_with("ca.pem", expected_dir)
        mock_exists.assert_called_once_with("/resolved/ca.pem")

    with (
        patch(
            "custom_components.climate_ip.helpers.resolve_cert_path",
            return_value="/nonexistent/ca.pem",
        ),
        patch("os.path.exists", return_value=False) as mock_exists,
    ):
        assert ConnectionAiohttp8888.resolve_8888_cert_file("ca.pem") is None
        mock_exists.assert_called_once_with("/nonexistent/ca.pem")

    with patch(
        "custom_components.climate_ip.helpers.resolve_cert_path", return_value=None
    ):
        assert ConnectionAiohttp8888.resolve_8888_cert_file("ca.pem") is None

    with (
        patch.object(
            ConnectionAiohttp8888,
            "resolve_8888_cert_file",
            return_value="/resolved/ca.pem",
        ),
        patch(
            "custom_components.climate_ip.helpers.create_samsung_ssl_context"
        ) as mock_create,
    ):
        res = ConnectionAiohttp8888.build_8888_ssl_context("ca.pem")
        assert res is mock_create.return_value
        mock_create.assert_called_once_with(
            cert_path="/resolved/ca.pem",
            ciphers=DEFAULT_SSL_CIPHERS,
            verify_mode=ssl.CERT_NONE,
        )

    with patch(
        "custom_components.climate_ip.helpers.create_samsung_ssl_context"
    ) as mock_create:
        ConnectionAiohttp8888.build_8888_ssl_context("")
        mock_create.assert_called_once_with(
            cert_path=None,
            ciphers=DEFAULT_SSL_CIPHERS,
            verify_mode=ssl.CERT_NONE,
        )

    with (
        patch.object(ssl.SSLContext, "load_cert_chain") as mock_chain,
        patch.object(ssl.SSLContext, "load_verify_locations"),
        patch.object(
            ConnectionAiohttp8888,
            "resolve_8888_cert_file",
            return_value="/resolved/ca.pem",
        ),
    ):
        ctx = ConnectionAiohttp8888.build_8888_ssl_context("ca.pem")
    assert ctx.check_hostname is False
    assert ctx.verify_mode == ssl.CERT_NONE
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1
    mock_chain.assert_called_once_with("/resolved/ca.pem")

    ctx_empty = ConnectionAiohttp8888.build_8888_ssl_context("")
    assert ctx_empty.check_hostname is False
    assert ctx_empty.verify_mode == ssl.CERT_NONE


def test_init_properties_diagnostics_and_controller() -> None:
    """Verify __init__, properties, controller propagation, log_prefix, and diagnostics."""
    cfg = {CONF_TOKEN: "test_token", CONF_CERT: "cert.pem"}
    hass = StubHass()
    session = StubSession()
    conn = _make_conn(cfg, hass=hass, session=session)

    assert conn._config is cfg
    assert conn._logger is _LOGGER
    assert conn._hass is hass
    assert conn._session is session
    assert conn._ip_address == "192.168.1.100"
    assert conn._token == "test_token"
    assert conn._raw_cert_path == "cert.pem"
    assert conn._cert_path is None
    assert conn._shared_state.initialized is False
    assert conn._shared_state.lock is None
    assert conn._shared_state.local_session is None
    assert conn._force_close_connection is False
    assert conn._embedded_command is None
    assert conn._connection_template is None
    assert conn._keep_alive is True
    assert conn.async_lock is not None

    conn_no_ka = _make_conn({CONF_TOKEN: "tok", CONF_KEEP_ALIVE: False})
    assert conn_no_ka._keep_alive is False

    for bad_token in ("", "   ", None):
        bad_cfg = {} if bad_token is None else {CONF_TOKEN: bad_token}
        with (
            patch(
                "custom_components.climate_ip.connection_aiohttp._LOGGER.error"
            ) as mock_err,
            pytest.raises(
                AuthError,
                match=r"\[aiohttp_init\] aiohttp engine started without a token\.",
            ),
        ):
            _make_conn(bad_cfg)
        mock_err.assert_called_once_with(
            "[aiohttp_init] aiohttp engine started without a token. This will fail."
        )

    assert conn.is_async_native is True
    assert conn.is_push_supported is False
    assert conn.is_available is False
    conn._shared_state.initialized = True
    assert conn.is_available is True
    conn._shared_state.initialized = False
    assert conn.params is conn._params

    assert conn._ssl_context is None
    fake_ctx = MagicMock(spec=ssl.SSLContext)
    conn._shared_state.ssl_context = fake_ctx
    assert conn._ssl_context is fake_ctx
    conn._shared_state.ssl_context = None

    conn._force_close_connection = True
    assert conn._shared_state.force_close_connection is True
    assert conn._force_close_connection is True
    conn._force_close_connection = False

    conn._params = {CONF_MAC: "FB:MA:CC"}
    assert conn._resolved_target == ("192.168.1.100", "FB:MA:CC")
    assert _make_conn(ip_address=None)._resolved_target == ("", "")

    embedded_mock = MagicMock()
    conn._embedded_command = embedded_mock
    ctrl: Any = MagicMock(unique_id="ac_test_123", log_prefix="[ac_test_123] ")
    conn.set_controller_ref(ctrl)
    assert conn._controller is ctrl
    embedded_mock.set_controller_ref.assert_called_once_with(ctrl)

    conn._embedded_command = None
    conn.set_controller_ref(ctrl)
    assert conn._controller is ctrl

    assert conn.log_prefix == "[ac_test_123] "
    ctrl.unique_id = None
    assert conn.log_prefix == "[192.168.1.100]"
    conn._controller = None
    assert conn.log_prefix == "[192.168.1.100]"
    for empty_ip in ("   ", "", None):
        conn._ip_address = empty_ip
        assert conn.log_prefix == "[NO_IP]"
    conn._ip_address = "192.168.1.100"

    assert conn._auth_context == ("test_token", None)
    conn._controller = ctrl
    ctrl.config = {CONF_TOKEN: "ctrl_tok", CONF_DEVICE_ID: "sub_1"}
    ctrl.device_id = "ctrl_dev"
    assert conn._auth_context == ("ctrl_tok", "sub_1")
    ctrl.config = {CONF_TOKEN: "ctrl_tok", CONF_DEVICE_ID: MAIN_DEVICE_ID}
    assert conn._auth_context == ("ctrl_tok", "ctrl_dev")
    ctrl.device_id = None
    assert conn._auth_context == ("ctrl_tok", MAIN_DEVICE_ID)
    ctrl.config = {}
    ctrl.device_id = "ctrl_dev"
    assert conn._auth_context == ("test_token", "ctrl_dev")
    conn._controller = None

    conn_err = aiohttp.ClientConnectorError(
        aiohttp.client_reqrep.ConnectionKey(
            "192.168.1.100", 8888, False, False, None, None, None
        ),
        OSError("Connection refused"),
    )
    assert conn._format_connector_error(conn_err) == (
        "Cannot connect to 192.168.1.100:8888 (Connection refused)"
    )
    no_os_err: Any = SimpleNamespace(host="1.2.3.4", port=8888, os_error=None)
    assert conn._format_connector_error(no_os_err) == (
        "Cannot connect to 1.2.3.4:8888 (SimpleNamespace)"
    )

    assert conn.get_diagnostics() == {
        "is_connected": False,
        "force_close_connection": False,
        "keep_alive_enabled": True,
        "has_ssl_context": False,
    }
    conn._shared_state.initialized = True
    conn._shared_state.ssl_context = fake_ctx
    conn._force_close_connection = True
    assert conn.get_diagnostics() == {
        "is_connected": True,
        "force_close_connection": True,
        "keep_alive_enabled": True,
        "has_ssl_context": True,
    }
    assert conn_no_ka.get_diagnostics() == {
        "is_connected": False,
        "force_close_connection": False,
        "keep_alive_enabled": False,
        "has_ssl_context": False,
    }


def test_load_from_yaml_and_create_updated() -> None:
    """Verify load_from_yaml and create_updated inheritance, params, and templates."""
    conn = _make_conn()
    conn._params = {"initial": "val"}

    assert (
        conn.load_from_yaml(
            {CONF_KEEP_ALIVE: False, CONFIG_DEVICE_CONNECTION_PARAMS: {"node_k": "v"}},
            None,
        )
        is True
    )
    assert conn._keep_alive is False
    assert conn._params == {"initial": "val", "node_k": "v"}

    conn._params = {"clean": "yes"}
    for bad_params in ("string_not_dict", None, [1, 2, 3]):
        assert conn.load_from_yaml({CONFIG_DEVICE_CONNECTION_PARAMS: bad_params}, None)
        assert conn._params == {"clean": "yes"}

    base_no_params: Any = object()
    assert conn.load_from_yaml(None, base_no_params) is True
    assert conn._params == {"clean": "yes"}

    base_with_params: Any = SimpleNamespace(_params={"base_key": "base_val"})
    assert conn.load_from_yaml(None, base_with_params) is True
    assert conn._params == {"clean": "yes", "base_key": "base_val"}

    base = _make_conn(session=StubSession())
    base._params = {"base": 1}
    base._force_close_connection = True
    base._cert_path = "/path/to/cert.pem"
    ctrl: Any = MagicMock(unique_id="u1", log_prefix="[u1]")
    base.set_controller_ref(ctrl)

    yaml_node = {
        CONF_KEEP_ALIVE: False,
        "post_delay": 2,
        CONFIG_DEVICE_CONNECTION_TEMPLATE: "{{ top_level }}",
        CONFIG_DEVICE_CONNECTION_PARAMS: {"new": "value"},
        CONFIG_DEVICE_CONNECTION: {
            CONFIG_DEVICE_CONNECTION_PARAMS: {"child": 2},
            "post_delay": 3,
            CONFIG_DEVICE_CONDITION_TEMPLATE: "{{ is_state('climate.ac', 'off') }}",
        },
    }
    updated = base.create_updated(yaml_node)
    assert isinstance(updated, ConnectionAiohttp8888)
    assert updated is not base
    assert updated._shared_state is base._shared_state
    assert updated._controller is ctrl
    assert updated._cert_path == "/path/to/cert.pem"
    assert updated._hass is base._hass
    assert updated._session is base._session
    assert updated._logger is _LOGGER
    assert updated._ip_address == "192.168.1.100"
    assert updated._force_close_connection is True
    assert updated._keep_alive is False
    assert updated._params == {"base": 1, "new": "value"}
    assert updated.post_delay == 2.0
    assert updated._connection_template is not None
    assert updated._connection_template.template == "{{ top_level }}"
    assert updated._connection_template.hass is base._hass

    embedded = updated._embedded_command
    assert isinstance(embedded, ConnectionAiohttp8888)
    assert embedded._params == {"base": 1, "new": "value", "child": 2}
    assert embedded.post_delay == 3.0
    assert embedded._connection_template is None
    assert embedded.condition_template is not None
    assert embedded.condition_template.template == "{{ is_state('climate.ac', 'off') }}"
    assert embedded.condition_template.hass is base._hass

    no_cond = base.create_updated(
        {
            CONFIG_DEVICE_CONNECTION_PARAMS: {"url": "/mode"},
            CONFIG_DEVICE_CONNECTION: {CONFIG_DEVICE_CONNECTION_PARAMS: {"url": "/op"}},
        }
    )
    assert no_cond._embedded_command is not None
    assert no_cond._embedded_command.condition_template is None
    assert no_cond._embedded_command.post_delay == 0.0

    for empty_node in ({}, None):
        cloned = base.create_updated(empty_node)
        assert cloned is not base
        assert cloned._params == {"base": 1}
        assert cloned._shared_state is base._shared_state
        assert cloned._cert_path == "/path/to/cert.pem"
        assert cloned._force_close_connection is True
        assert cloned.post_delay == 0.0
        assert cloned._embedded_command is None


def test_url_headers_and_http_version_unit() -> None:
    """Verify probe path, URL building/formatting, header preparation, and HTTP version."""
    conn_probe = _make_conn()
    conn_probe._params = {"probe_url": "/probe", "url": "/url"}
    assert conn_probe._probe_url_path == "/probe"
    conn_probe._params = {"url": "/devices"}
    assert conn_probe._probe_url_path == "/devices"
    conn_probe._params = {"probe_url": "", "url": "/fallback"}
    assert conn_probe._probe_url_path == "/fallback"
    conn_probe._params = {}
    assert conn_probe._probe_url_path == ""

    asym_cfg = {
        CONF_HOST: "10.0.0.1",
        CONF_MAC: "00:11:22:33:44:55",
        CONF_PORT: "7777",
        CONF_USE_HTTP: False,
        CONF_TOKEN: "tok_BASE_unique",
    }
    conn_fmt = _make_conn(asym_cfg, ip_address="192.168.1.100")
    conn_fmt._params = {CONF_HOST: "10.0.0.1", CONF_MAC: "00:11:22:33:44:55"}
    ctrl: Any = MagicMock(
        device_id="device_xyz",
        config={CONF_TOKEN: "tok_CONTROLLER_dominant"},
        unique_id="uid",
        log_prefix="[uid]",
    )
    conn_fmt.set_controller_ref(ctrl)

    assert (
        conn_fmt._format_url(
            "https://__CLIMATE_IP_HOST__:8888"
            "/api/__CLIMATE_IP_MAC__"
            "/token/__CLIMATE_IP_TOKEN__"
            "/device/__DEVICE_ID__"
        )
        == "https://192.168.1.100:7777"
        "/api/00:11:22:33:44:55"
        "/token/tok_CONTROLLER_dominant"
        "/device/device_xyz"
    )
    assert (
        conn_fmt._build_full_url("http://external.local/path")
        == "http://external.local/path"
    )
    assert conn_fmt._build_full_url("/devices") == "https://192.168.1.100:7777/devices"

    conn_http = _make_conn(
        {
            CONF_TOKEN: "tok123",
            CONF_PORT: "9999",
            CONF_USE_HTTP: True,
        },
        ip_address="192.168.1.50",
    )
    conn_http._params = {CONF_MAC: "AA:BB:CC:DD"}
    assert (
        conn_http._build_full_url(
            "https://__CLIMATE_IP_HOST__/devices/__CLIMATE_IP_MAC__"
        )
        == "http://192.168.1.50/devices/AA:BB:CC:DD"
    )
    assert (
        conn_http._build_full_url(
            "https://192.168.1.50:8888/devices/__CLIMATE_IP_MAC__"
        )
        == "http://192.168.1.50:9999/devices/AA:BB:CC:DD"
    )
    assert conn_http._build_full_url("/api/status") == (
        "http://192.168.1.50:9999/api/status"
    )
    assert conn_http._build_full_url(None) == "http://192.168.1.50:9999"

    conn_colon = _make_conn(
        {CONF_TOKEN: "tok", CONF_PORT: 7777, CONF_USE_HTTP: True},
        ip_address="192.168.1.50:8888",
    )
    assert conn_colon._build_full_url("/test") == "http://192.168.1.50:8888/test"
    conn_port = _make_conn(
        {CONF_TOKEN: "tok", CONF_USE_HTTP: True}, ip_address="1.1.1.1:9999"
    )
    assert conn_port._build_full_url("/api/status") == "http://1.1.1.1:9999/api/status"

    conn_ipv6 = _make_conn(ip_address="[::1]")
    assert conn_ipv6._build_full_url("/test") == "https://[::1]:8888/test"

    headers_default = conn_fmt._prepare_request_headers(
        headers=None,
        current_token="my_token",
        host="192.168.1.100",
        dev_id="dev123",
        mac="AA:BB:CC:DD:EE:FF",
    )
    assert headers_default == {
        "Authorization": "Bearer my_token",
        "Content-Type": "application/json",
        "Accept-Encoding": "identity",
    }

    conn_fmt._force_close_connection = True
    caller_headers = {
        "Custom": "Header",
        "Accept-Encoding": "gzip",
        "X-Mac": "__CLIMATE_IP_MAC__",
        "X-Dev": "__DEVICE_ID__",
        "X-Tok": "__CLIMATE_IP_TOKEN__",
    }
    headers_close = conn_fmt._prepare_request_headers(
        headers=caller_headers,
        current_token="my_token",
        host="192.168.1.100",
        dev_id="dev123",
        mac="AA:BB:CC:DD:EE:FF",
    )
    assert headers_close == {
        "Custom": "Header",
        "Accept-Encoding": "gzip",
        "X-Mac": "AA:BB:CC:DD:EE:FF",
        "X-Dev": "dev123",
        "X-Tok": "my_token",
        "Authorization": "Bearer my_token",
        "Content-Type": "application/json",
        "Connection": "close",
    }
    assert "Authorization" not in caller_headers

    for bad_token in ("", "   ", None):
        with pytest.raises(AuthError):
            conn_fmt._prepare_request_headers(
                headers=None,
                current_token=bad_token,
                host="192.168.1.100",
                dev_id="dev123",
                mac="AA:BB:CC:DD:EE:FF",
            )

    for version, start_forced, expected_forced in (
        (SimpleNamespace(major=1, minor=1), True, False),
        (SimpleNamespace(major=1, minor=2), True, False),
        (SimpleNamespace(major=1, minor=0), False, True),
        (SimpleNamespace(major=2, minor=0), True, True),
        (SimpleNamespace(major=2, minor=1), True, True),
        (None, False, True),
    ):
        conn_fmt._force_close_connection = start_forced
        fake_resp: Any = SimpleNamespace(version=version)
        conn_fmt._handle_http_version_fallback(fake_resp)
        assert conn_fmt._force_close_connection is expected_forced


async def test_cert_and_ssl_context_creation() -> None:
    """Verify certificate path resolution and _create_ssl_context branches."""
    hass = StubHass()
    conn = _make_conn(hass=hass)

    with patch(
        "custom_components.climate_ip.connection_aiohttp.resolve_cert_path",
        return_value="/custom/resolved/cert.pem",
    ) as mock_resolve:
        assert conn._resolve_cert_path("my_cert.pem") == "/custom/resolved/cert.pem"
        mock_resolve.assert_called_once_with(
            "my_cert.pem", str(Path(conn_mod.__file__).parent), hass
        )

    assert conn._resolve_and_verify_cert("") is None
    with (
        patch.object(conn, "_resolve_cert_path", return_value="/tmp/test_cert.pem"),
        patch("os.path.exists", return_value=True) as mock_exists,
    ):
        assert conn._resolve_and_verify_cert("   ") is None
        mock_exists.assert_not_called()
        assert conn._resolve_and_verify_cert("test_cert.pem") == "/tmp/test_cert.pem"
        mock_exists.assert_called_once_with("/tmp/test_cert.pem")
    assert conn._resolve_and_verify_cert(None) is None
    with (
        patch.object(conn, "_resolve_cert_path", return_value="/tmp/test_cert.pem"),
        patch("os.path.exists", return_value=False) as mock_exists,
    ):
        assert conn._resolve_and_verify_cert("test_cert.pem") is None
        mock_exists.assert_called_once_with("/tmp/test_cert.pem")
    with patch.object(conn, "_resolve_cert_path", return_value=None):
        assert conn._resolve_and_verify_cert("test_cert.pem") is None

    conn_local = _make_conn(
        {CONF_INSECURE_SSL: True, CONF_TOKEN: "tok"}, ip_address="10.0.0.1"
    )
    with patch(
        "custom_components.climate_ip.connection_aiohttp.async_create_samsung_ssl_context"
    ) as mock_ssl:
        await conn_local._create_ssl_context()
        mock_ssl.assert_awaited_once_with(
            cert_path=None, ciphers=DEFAULT_SSL_CIPHERS, verify_mode=ssl.CERT_NONE
        )

    conn_localhost = _make_conn(ip_address="LOCALHOST")
    with patch(
        "custom_components.climate_ip.connection_aiohttp.async_create_samsung_ssl_context",
        return_value=MagicMock(spec=ssl.SSLContext),
    ) as mock_ssl:
        assert await conn_localhost._create_ssl_context() is not None
        mock_ssl.assert_awaited_once_with(
            cert_path=None, ciphers=DEFAULT_SSL_CIPHERS, verify_mode=ssl.CERT_NONE
        )

    conn_remote = _make_conn(ip_address="8.8.8.8")
    assert await conn_remote._create_ssl_context() is None

    hass_cert = StubHass()
    hass_cert.async_add_executor_job = AsyncMock(return_value="/resolved/my_cert.pem")
    conn_cert = _make_conn(
        {CONF_TOKEN: "tok", CONF_CERT: "my_cert.pem"},
        ip_address="8.8.8.8",
        hass=hass_cert,
    )
    mock_ctx = MagicMock(spec=ssl.SSLContext)
    with patch(
        "custom_components.climate_ip.connection_aiohttp.async_create_samsung_ssl_context",
        return_value=mock_ctx,
    ) as mock_ssl:
        res_ctx = await conn_cert._create_ssl_context()
        assert res_ctx is mock_ctx
        assert conn_cert._cert_path == "/resolved/my_cert.pem"
        hass_cert.async_add_executor_job.assert_awaited_once_with(
            conn_cert._resolve_and_verify_cert, "my_cert.pem"
        )
        mock_ssl.assert_awaited_once_with(
            cert_path="/resolved/my_cert.pem",
            ciphers=DEFAULT_SSL_CIPHERS,
            verify_mode=ssl.CERT_NONE,
        )

    hass_missing = StubHass()
    hass_missing.async_add_executor_job = AsyncMock(return_value=None)
    conn_missing = _make_conn(
        {CONF_TOKEN: "tok", CONF_CERT: "missing.pem"},
        ip_address="8.8.8.8",
        hass=hass_missing,
    )
    assert await conn_missing._create_ssl_context() is None
    assert conn_missing._cert_path == ""
    hass_missing.async_add_executor_job.assert_awaited_once_with(
        conn_missing._resolve_and_verify_cert, "missing.pem"
    )
    assert await conn_missing._create_ssl_context() is None
    assert hass_missing.async_add_executor_job.await_count == 1
    conn_missing._cert_path = "   "
    assert await conn_missing._create_ssl_context() is None

    conn_insecure = _make_conn(
        {CONF_INSECURE_SSL: True, CONF_TOKEN: "tok"}, ip_address="8.8.8.8"
    )
    with patch(
        "custom_components.climate_ip.connection_aiohttp.async_create_samsung_ssl_context",
        return_value=mock_ctx,
    ):
        assert await conn_insecure._create_ssl_context() is mock_ctx

    for err in (
        ssl.SSLError("Invalid cert"),
        OSError("Permission denied"),
        ValueError("Bad cipher"),
    ):
        with (
            patch(
                "custom_components.climate_ip.connection_aiohttp.async_create_samsung_ssl_context",
                side_effect=err,
            ),
            pytest.raises(CannotConnect, match="SSL context creation failed"),
        ):
            await conn._create_ssl_context()


async def test_session_management_and_close() -> None:
    """Verify _get_session creation/reuse and close teardown/error handling."""
    injected_session = StubSession()
    conn_ka = _make_conn(
        {CONF_TOKEN: "tok", CONF_KEEP_ALIVE: True}, session=injected_session
    )
    assert await conn_ka._get_session() is injected_session

    conn = _make_conn({CONF_TOKEN: "tok", CONF_USE_HTTP: True, CONF_KEEP_ALIVE: False})
    ns = "custom_components.climate_ip.connection_aiohttp.aiohttp"
    fake_session_1 = StubSession()
    fake_session_2 = StubSession()
    with (
        patch(f"{ns}.TCPConnector", return_value="conn_http") as mock_connector,
        patch(f"{ns}.ClientTimeout", return_value="timeout_obj") as mock_timeout,
        patch(
            f"{ns}.ClientSession", side_effect=[fake_session_1, fake_session_2]
        ) as mock_session_cls,
    ):
        sess = await conn._get_session()
        assert sess is fake_session_1
        assert conn._shared_state.local_session is fake_session_1
        mock_connector.assert_called_once_with(keepalive_timeout=75, limit=1)
        mock_timeout.assert_called_once_with(total=30, connect=10)
        mock_session_cls.assert_called_once_with(
            connector="conn_http", timeout="timeout_obj"
        )

        assert await conn._get_session() is fake_session_1
        assert mock_session_cls.call_count == 1

        fake_session_1.closed = True
        assert await conn._get_session() is fake_session_2
        assert mock_session_cls.call_count == 2

    conn_https = _make_conn(
        {CONF_TOKEN: "tok", CONF_USE_HTTP: False, CONF_KEEP_ALIVE: False}
    )
    fake_ssl = MagicMock(name="FAKE_SSL")
    conn_https._shared_state.ssl_context = fake_ssl
    with (
        patch(f"{ns}.TCPConnector", return_value="conn_ssl") as mock_connector,
        patch(f"{ns}.ClientTimeout", return_value="timeout_obj"),
        patch(f"{ns}.ClientSession", return_value=StubSession()),
    ):
        await conn_https._get_session()
        mock_connector.assert_called_once_with(
            keepalive_timeout=75, ssl=fake_ssl, limit=1
        )
        conn_https._shared_state.ssl_context = None
        conn_https._shared_state.local_session = None
        await conn_https._get_session()
        mock_connector.assert_called_with(keepalive_timeout=75, ssl=True, limit=1)

    embedded_mock = AsyncMock()
    local_session_mock = StubSession()
    conn_https._embedded_command = embedded_mock
    conn_https._shared_state.local_session = local_session_mock  # type: ignore[assignment]
    conn_https._shared_state.initialized = True
    conn_https._shared_state.ssl_context = fake_ssl
    conn_https._force_close_connection = True
    await conn_https.close()
    embedded_mock.close.assert_awaited_once()
    local_session_mock.close.assert_awaited_once()
    assert conn_https._shared_state.initialized is False
    assert conn_https._shared_state.ssl_context is None
    assert conn_https._shared_state.local_session is None
    assert conn_https._force_close_connection is False

    closed_session = StubSession()
    closed_session.closed = True
    conn_https._embedded_command = None
    conn_https._shared_state.local_session = closed_session  # type: ignore[assignment]
    await conn_https.close()
    closed_session.close.assert_not_awaited()
    assert conn_https._shared_state.local_session is None

    with patch("custom_components.climate_ip.connection_aiohttp._LOGGER") as mock_log:
        for err in (
            aiohttp.ClientError("drop"),
            TimeoutError("timeout"),
            OSError("os"),
        ):
            err_sess = StubSession()
            err_sess.close = AsyncMock(side_effect=err)
            conn_https._shared_state.local_session = err_sess  # type: ignore[assignment]
            conn_https._shared_state.initialized = True
            conn_https._force_close_connection = True
            await conn_https.close()
            mock_log.error.assert_called_with(
                "%s [aiohttp] Error closing local session: %s",
                conn_https.log_prefix,
                err,
            )
            assert conn_https._shared_state.local_session is None
            assert conn_https._shared_state.initialized is False
            assert conn_https._force_close_connection is False

        lock_mock = MagicMock()
        lock_err = RuntimeError("Lock corruption simulated")
        lock_mock.__aenter__ = AsyncMock(side_effect=lock_err)
        conn_https._shared_state.lock = lock_mock
        await conn_https.close()
        mock_log.error.assert_called_with(
            "%s [aiohttp] Error locking/resetting shared state during close: %s",
            conn_https.log_prefix,
            lock_err,
        )


async def test_async_test_8888_connection() -> None:
    """Verify async_test_8888_connection HTTPS statuses and raw fallback handling."""
    hass = StubHass()
    mock_ssl = MagicMock(spec=ssl.SSLContext)
    hass.async_add_executor_job = AsyncMock(return_value=mock_ssl)
    mock_session = MagicMock()
    expected_headers = {
        "Authorization": "Bearer valid_tok",
        "Content-Type": "application/json",
        "Accept-Encoding": "identity",
    }

    _, cm_200 = _make_response(status=200)
    mock_session.get.return_value = cm_200
    with patch(
        "homeassistant.helpers.aiohttp_client.async_get_clientsession",
        return_value=mock_session,
    ):
        assert (
            await ConnectionAiohttp8888.async_test_8888_connection(
                hass,  # type: ignore[arg-type]
                "192.168.1.100",
                "valid_tok",
                "cert.pem",
            )
            is True
        )
        hass.async_add_executor_job.assert_awaited_once_with(
            ConnectionAiohttp8888.build_8888_ssl_context, "cert.pem"
        )
        mock_session.get.assert_called_once_with(
            "https://192.168.1.100:8888/devices",
            headers=expected_headers,
            ssl=mock_ssl,
            timeout=10,
        )

    for status_code in (401, 201):
        _, cm_status = _make_response(status=status_code)
        mock_session.get.return_value = cm_status
        with patch(
            "homeassistant.helpers.aiohttp_client.async_get_clientsession",
            return_value=mock_session,
        ):
            assert (
                await ConnectionAiohttp8888.async_test_8888_connection(
                    hass,  # type: ignore[arg-type]
                    "192.168.1.100",
                    "valid_tok",
                    "cert.pem",
                )
                is False
            )

    header_err = _make_response_error(400, _TP6X_PARSER_MESSAGE)
    hass.async_add_executor_job = AsyncMock(
        side_effect=[mock_ssl, "/resolved/ac14k_m.pem"]
    )
    mock_session.get.side_effect = header_err
    with (
        patch(
            "homeassistant.helpers.aiohttp_client.async_get_clientsession",
            return_value=mock_session,
        ),
        patch(
            "custom_components.climate_ip.connection_aiohttp.Samsung8888Client"
        ) as mock_client_cls,
        patch(
            "custom_components.climate_ip.connection_aiohttp._LOGGER.warning"
        ) as mock_warn,
    ):
        mock_client = mock_client_cls.return_value
        mock_client.request = AsyncMock(return_value=('{"Devices": []}', None))
        mock_client.close = AsyncMock()
        assert (
            await ConnectionAiohttp8888.async_test_8888_connection(
                hass,  # type: ignore[arg-type]
                "192.168.1.100",
                "valid_tok",
                "ac14k_m.pem",
            )
            is True
        )
        hass.async_add_executor_job.assert_any_await(
            ConnectionAiohttp8888.resolve_8888_cert_file, "ac14k_m.pem"
        )
        mock_client_cls.assert_called_once_with(
            "192.168.1.100", 8888, "/resolved/ac14k_m.pem"
        )
        mock_client.request.assert_awaited_once_with(
            "GET", "/devices", headers=expected_headers
        )
        mock_client.close.assert_awaited_once()
        mock_warn.assert_not_called()

    hass.async_add_executor_job = AsyncMock(
        side_effect=[mock_ssl, "/resolved/ac14k_m.pem"]
    )
    mock_session.get.side_effect = aiohttp.http_exceptions.BadHttpMessage(
        "Invalid header token"
    )
    with (
        patch(
            "homeassistant.helpers.aiohttp_client.async_get_clientsession",
            return_value=mock_session,
        ),
        patch(
            "custom_components.climate_ip.connection_aiohttp.Samsung8888Client"
        ) as mock_client_cls,
    ):
        mock_client = mock_client_cls.return_value
        mock_client.request = AsyncMock(return_value=("{}", None))
        mock_client.close = AsyncMock()
        assert (
            await ConnectionAiohttp8888.async_test_8888_connection(
                hass,  # type: ignore[arg-type]
                "192.168.1.100",
                "valid_tok",
                "ac14k_m.pem",
            )
            is True
        )
        mock_client.close.assert_awaited_once()

    for raw_kwargs in (
        {"return_value": (None, "HTTP 500: boom")},
        {"side_effect": CannotConnect("socket timeout")},
    ):
        hass.async_add_executor_job = AsyncMock(
            side_effect=[mock_ssl, "/resolved/ac14k_m.pem"]
        )
        mock_session.get.side_effect = header_err
        with (
            patch(
                "homeassistant.helpers.aiohttp_client.async_get_clientsession",
                return_value=mock_session,
            ),
            patch(
                "custom_components.climate_ip.connection_aiohttp.Samsung8888Client"
            ) as mock_client_cls,
            patch(
                "custom_components.climate_ip.connection_aiohttp._LOGGER.warning"
            ) as mock_warn,
        ):
            mock_client = mock_client_cls.return_value
            mock_client.request = AsyncMock(**raw_kwargs)
            mock_client.close = AsyncMock()
            assert (
                await ConnectionAiohttp8888.async_test_8888_connection(
                    hass,  # type: ignore[arg-type]
                    "192.168.1.100",
                    "valid_tok",
                    "ac14k_m.pem",
                )
                is False
            )
            mock_warn.assert_called_once()
            mock_client.close.assert_awaited_once()

    hass.async_add_executor_job = AsyncMock(
        side_effect=[mock_ssl, "/resolved/ac14k_m.pem"]
    )
    mock_session.get.side_effect = header_err
    with (
        patch(
            "homeassistant.helpers.aiohttp_client.async_get_clientsession",
            return_value=mock_session,
        ),
        patch(
            "custom_components.climate_ip.connection_aiohttp.Samsung8888Client"
        ) as mock_client_cls,
    ):
        mock_client = mock_client_cls.return_value
        mock_client.request = AsyncMock(side_effect=AuthError("401 Unauthorized"))
        mock_client.close = AsyncMock()
        with pytest.raises(AuthError):
            await ConnectionAiohttp8888.async_test_8888_connection(
                hass,  # type: ignore[arg-type]
                "192.168.1.100",
                "valid_tok",
                "ac14k_m.pem",
            )
        mock_client.close.assert_awaited_once()

    hass.async_add_executor_job = AsyncMock(return_value=mock_ssl)
    mock_session.get.side_effect = _make_response_error(500, "Server Error")
    with (
        patch(
            "homeassistant.helpers.aiohttp_client.async_get_clientsession",
            return_value=mock_session,
        ),
        patch(
            "custom_components.climate_ip.connection_aiohttp.Samsung8888Client"
        ) as mock_client_cls,
        pytest.raises(aiohttp.ClientResponseError),
    ):
        await ConnectionAiohttp8888.async_test_8888_connection(
            hass,  # type: ignore[arg-type]
            "192.168.1.100",
            "valid_tok",
            "ac14k_m.pem",
        )
    mock_client_cls.assert_not_called()


async def test_async_validate_rest_device() -> None:
    """Verify REST API validation, host/IPv6 formatting, SSL flags, and deviceId extraction."""
    hass: Any = StubHass()
    mock_session = MagicMock()
    mock_resp, cm = _make_response(status=HTTPStatus.OK)
    mock_resp.json = AsyncMock(return_value={"items": [{"deviceId": "dev-uuid-12345"}]})
    mock_session.get.return_value = cm

    with patch(
        "homeassistant.helpers.aiohttp_client.async_get_clientsession",
        return_value=mock_session,
    ):
        assert (
            await ConnectionAiohttp8888.async_validate_rest_device(
                hass, "  192.168.1.5  ", "tok"
            )
            is None
        )
        mock_session.get.assert_called_once_with(
            "https://192.168.1.5/v1/devices",
            headers={"Authorization": "Bearer tok"},
            timeout=10,
            ssl=False,
        )
        mock_resp.json.assert_not_awaited()

        mock_session.get.reset_mock()
        assert (
            await ConnectionAiohttp8888.async_validate_rest_device(
                hass, "api.smartthings.com", "tok"
            )
            is None
        )
        mock_session.get.assert_called_once_with(
            "https://api.smartthings.com/v1/devices",
            headers={"Authorization": "Bearer tok"},
            timeout=10,
        )

        mock_session.get.reset_mock()
        assert (
            await ConnectionAiohttp8888.async_validate_rest_device(
                hass, "2001:db8::2", "tok"
            )
            is None
        )
        mock_session.get.assert_called_once_with(
            "https://[2001:db8::2]/v1/devices",
            headers={"Authorization": "Bearer tok"},
            timeout=10,
        )

        mock_session.get.reset_mock()
        assert (
            await ConnectionAiohttp8888.async_validate_rest_device(hass, "[::1]", "tok")
            is None
        )
        mock_session.get.assert_called_once_with(
            "https://[::1]/v1/devices",
            headers={"Authorization": "Bearer tok"},
            timeout=10,
            ssl=False,
        )

        assert (
            await ConnectionAiohttp8888.async_validate_rest_device(
                hass, "192.168.1.5", "tok", fetch_device_id=True
            )
            == "dev-uuid-12345"
        )

        for payload in (
            {"items": []},
            {"items": [{"otherKey": "value"}]},
            {"items": "not_a_list"},
        ):
            mock_resp.json = AsyncMock(return_value=payload)
            assert (
                await ConnectionAiohttp8888.async_validate_rest_device(
                    hass, "192.168.1.5", "tok", fetch_device_id=True
                )
                is None
            )

        for exc in (
            ValueError("Invalid JSON"),
            TypeError("Type error"),
            KeyError("Missing key"),
            aiohttp.ClientPayloadError("Payload corrupted"),
        ):
            mock_resp.json = AsyncMock(side_effect=exc)
            assert (
                await ConnectionAiohttp8888.async_validate_rest_device(
                    hass, "192.168.1.5", "tok", fetch_device_id=True
                )
                is None
            )

    _, cm_bad = _make_response(status=HTTPStatus.BAD_REQUEST)
    mock_session.get.return_value = cm_bad
    with (
        patch(
            "homeassistant.helpers.aiohttp_client.async_get_clientsession",
            return_value=mock_session,
        ),
        pytest.raises(CannotConnect, match="HTTP Status Error"),
    ):
        await ConnectionAiohttp8888.async_validate_rest_device(
            hass, "192.168.1.5", "tok"
        )

    for net_exc in (
        TimeoutError("Request timed out"),
        aiohttp.ClientError("Failed network"),
    ):
        mock_session.get.side_effect = net_exc
        with (
            patch(
                "homeassistant.helpers.aiohttp_client.async_get_clientsession",
                return_value=mock_session,
            ),
            pytest.raises(CannotConnect, match="REST API connection error"),
        ):
            await ConnectionAiohttp8888.async_validate_rest_device(
                hass, "192.168.1.5", "tok"
            )


async def test_try_connection_probe_success_and_http_mode() -> None:
    """Verify _try_connection fast-paths, HTTPS TLS logging, status codes, and HTTP mode."""
    session = StubSession()
    conn_done = _make_conn(session=session)
    conn_done._shared_state.initialized = True
    assert await conn_done._try_connection() is None
    session.request.assert_not_called()

    conn_lock = _make_conn(session=session)

    class MutatingLock:
        """Lock stub setting initialized=True before entering body."""

        async def __aenter__(self) -> Self:
            conn_lock._shared_state.initialized = True
            return self

        async def __aexit__(
            self, exc_type: object, exc_val: object, exc_tb: object
        ) -> None:
            return None

    conn_lock._shared_state.lock = MutatingLock()  # type: ignore[assignment]
    assert await conn_lock._try_connection() is None
    session.request.assert_not_called()

    sess_ok = StubSession()
    conn_ok = _make_conn(
        {CONF_PORT: "7777", CONF_TOKEN: "BASE_TOK"},
        ip_address="192.168.1.100",
        session=sess_ok,
    )
    ctrl: Any = MagicMock(
        config={CONF_TOKEN: "CTRL_TOK"}, unique_id="ac1", log_prefix="[ac1]"
    )
    conn_ok.set_controller_ref(ctrl)
    sentinel_ssl = MagicMock(spec=ssl.SSLContext)

    mock_ssl_obj = MagicMock()
    mock_ssl_obj.version.return_value = "TLSv1.2"
    mock_transport = MagicMock()
    mock_transport.get_extra_info.return_value = mock_ssl_obj
    mock_conn_obj = MagicMock(transport=mock_transport)
    _, ctx_ok = _make_response(
        status=200, text='{"result": "ok"}', connection=mock_conn_obj
    )
    sess_ok.request.return_value = ctx_ok

    with (
        patch.object(
            conn_ok, "_create_ssl_context", AsyncMock(return_value=sentinel_ssl)
        ),
        patch("custom_components.climate_ip.connection_aiohttp._LOGGER") as mock_log,
    ):
        res = await conn_ok._try_connection()

    assert res == '{"result": "ok"}'
    assert conn_ok._shared_state.initialized is True
    assert conn_ok._shared_state.ssl_context is sentinel_ssl
    args, kwargs = sess_ok.request.call_args
    assert args == ("GET", "https://192.168.1.100:7777")
    assert kwargs["headers"] == {
        "Authorization": "Bearer CTRL_TOK",
        "Accept-Encoding": "identity",
    }
    assert kwargs["ssl"] is sentinel_ssl
    assert kwargs["timeout"].total == 10
    assert kwargs["timeout"].sock_read == 5
    assert isinstance(kwargs["timeout"].sock_read, int)
    mock_transport.get_extra_info.assert_called_once_with("ssl_object")
    mock_log.info.assert_called_once_with(
        "%s [aiohttp] Connection successful. Status: %s. Negotiated TLS: %s",
        conn_ok.log_prefix,
        200,
        "TLSv1.2",
    )

    sess_none_ssl = StubSession()
    conn_none_ssl = _make_conn(session=sess_none_ssl)
    _, ctx_none_ssl = _make_response(status=200, text="OK")
    sess_none_ssl.request.return_value = ctx_none_ssl
    with patch.object(
        conn_none_ssl, "_create_ssl_context", AsyncMock(return_value=None)
    ):
        assert await conn_none_ssl._try_connection() == "OK"
    assert sess_none_ssl.request.call_args.kwargs["ssl"] is True

    sess_attr = StubSession()
    conn_attr = _make_conn(session=sess_attr)
    conn_attr._shared_state.ssl_context = sentinel_ssl
    ssl_no_ver = MagicMock()
    del ssl_no_ver.version
    tr_no_ver = MagicMock()
    tr_no_ver.get_extra_info.return_value = ssl_no_ver
    _, ctx_attr = _make_response(
        status=200, text="OK", connection=MagicMock(transport=tr_no_ver)
    )
    sess_attr.request.return_value = ctx_attr
    with patch("custom_components.climate_ip.connection_aiohttp._LOGGER") as mock_log:
        assert await conn_attr._try_connection() == "OK"
    mock_log.info.assert_called_once_with(
        "%s [aiohttp] Connection successful. Status: %s. Negotiated TLS: %s",
        conn_attr.log_prefix,
        200,
        "Unknown",
    )

    async def _dummy_ssl() -> None:
        """No-op coroutine for testing coroutine ssl_obj branch."""

    ssl_coro = _dummy_ssl()
    try:
        sess_coro = StubSession()
        conn_coro = _make_conn(session=sess_coro)
        conn_coro._shared_state.ssl_context = sentinel_ssl
        tr_coro = MagicMock()
        tr_coro.get_extra_info.return_value = ssl_coro
        _, ctx_coro = _make_response(
            status=200, text="OK", connection=MagicMock(transport=tr_coro)
        )
        sess_coro.request.return_value = ctx_coro
        with patch(
            "custom_components.climate_ip.connection_aiohttp._LOGGER"
        ) as mock_log:
            assert await conn_coro._try_connection() == "OK"
        mock_log.info.assert_called_once_with(
            "%s [aiohttp] Connection successful. Status: %s. Negotiated TLS: %s",
            conn_coro.log_prefix,
            200,
            "Unknown",
        )
    finally:
        ssl_coro.close()

    for allowed_status in (
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.METHOD_NOT_ALLOWED,
    ):
        sess_st = StubSession()
        conn_st = _make_conn(session=sess_st)
        conn_st._shared_state.ssl_context = sentinel_ssl
        _, ctx_st = _make_response(status=allowed_status)
        sess_st.request.return_value = ctx_st
        assert await conn_st._try_connection() is None
        assert conn_st._shared_state.initialized is True

    sess_http = StubSession()
    conn_http = _make_conn(
        {CONF_USE_HTTP: True, CONF_PORT: "1234", CONF_TOKEN: "tok"},
        ip_address="192.168.1.50",
        session=sess_http,
    )
    _, ctx_http = _make_response(status=200, text="HTTP_OK")
    sess_http.request.return_value = ctx_http
    with patch.object(
        conn_http, "_create_ssl_context", new_callable=AsyncMock
    ) as mock_create_ssl:
        assert await conn_http._try_connection() == "HTTP_OK"
        mock_create_ssl.assert_not_awaited()
    http_args, http_kwargs = sess_http.request.call_args
    assert http_args == ("GET", "http://192.168.1.50:1234")
    assert http_kwargs["ssl"] is False
    assert conn_http._shared_state.ssl_context is None
    assert http_kwargs["timeout"].total == 10
    assert http_kwargs["timeout"].sock_read == 5


async def test_try_connection_probe_errors() -> None:
    """Verify _try_connection error handling for unexpected status, connector, timeout, and protocol."""
    sentinel_ssl = MagicMock(spec=ssl.SSLContext)

    sess_500 = StubSession()
    conn_500 = _make_conn(session=sess_500)
    conn_500._shared_state.ssl_context = sentinel_ssl
    _, ctx_500 = _make_response(status=500)
    sess_500.request.return_value = ctx_500
    with pytest.raises(CannotConnect, match="Unexpected probe response: 500"):
        await conn_500._try_connection()
    assert conn_500._shared_state.ssl_context is sentinel_ssl
    assert conn_500._shared_state.initialized is False

    sess_conn = StubSession()
    conn_err = _make_conn(session=sess_conn)
    conn_err._shared_state.ssl_context = sentinel_ssl
    sess_conn.request.side_effect = aiohttp.ClientConnectorError(
        aiohttp.client_reqrep.ConnectionKey(
            "192.168.1.100", 8888, False, False, None, None, None
        ),
        OSError("Connection refused"),
    )
    with pytest.raises(
        CannotConnect,
        match=r"Device unreachable: Cannot connect to 192\.168\.1\.100:8888",
    ):
        await conn_err._try_connection()
    assert conn_err._shared_state.ssl_context is None
    assert conn_err._shared_state.initialized is False

    for err in (TimeoutError("timed out"), aiohttp.ClientError("network drop")):
        sess_net = StubSession()
        conn_net = _make_conn(session=sess_net)
        conn_net._shared_state.ssl_context = sentinel_ssl
        sess_net.request.side_effect = err
        with (
            patch(
                "custom_components.climate_ip.connection_aiohttp._LOGGER.warning"
            ) as mock_warn,
            pytest.raises(
                CannotConnect, match=r"Connection initialization failed \(HTTPS\):"
            ),
        ):
            await conn_net._try_connection()
        mock_warn.assert_called_once()
        assert conn_net._shared_state.ssl_context is None
        assert conn_net._shared_state.initialized is False

    wrapped = _make_tp6x_wrapped_error()
    for proto_exc in (
        wrapped,
        aiohttp.http_exceptions.BadHttpMessage("bad header"),
    ):
        sess_proto = StubSession()
        conn_proto = _make_conn(session=sess_proto)
        conn_proto._shared_state.ssl_context = sentinel_ssl
        sess_proto.request.side_effect = proto_exc
        with pytest.raises(
            InvalidHeaderError, match="Protocol violation during probe"
        ) as exc_info:
            await conn_proto._try_connection()
        assert exc_info.value.__cause__ is proto_exc
        assert conn_proto._shared_state.initialized is False


async def test_async_execute_request_success_errors_and_retry() -> None:
    """Verify _async_execute_request kwargs, SSL selection, errors, and adaptive keep-alive retry."""
    fake_ssl = MagicMock(name="FAKE_SSL", spec=ssl.SSLContext)
    other_ssl = MagicMock(name="OTHER_SSL", spec=ssl.SSLContext)

    sess = StubSession()
    conn = _make_conn(ip_address="1.1.1.1", session=sess)
    conn._shared_state.initialized = True
    conn._shared_state.ssl_context = fake_ssl
    ctrl: Any = MagicMock(
        config={CONF_TOKEN: "TOKEN_DOMINANTE"},
        device_id="DEV_123",
        unique_id="u1",
        log_prefix="[u1]",
    )
    conn.set_controller_ref(ctrl)

    _, ctx_ok = _make_response(
        status=200, text='{"ok": true}', headers={"X-Result": "ok"}
    )
    sess.request.return_value = ctx_ok
    with patch.object(
        conn, "_create_ssl_context", AsyncMock(return_value=other_ssl)
    ) as mock_create_ssl:
        res_text, res_hdrs = await conn._async_execute_request(
            "PATCH",
            "https://1.1.1.1:8888/strict_url",
            "strict_payload",
            {"Header": "Strict"},
        )
    assert (res_text, res_hdrs) == ('{"ok": true}', {"X-Result": "ok"})
    mock_create_ssl.assert_not_awaited()
    args, kwargs = sess.request.call_args
    assert args == ("PATCH",)
    assert kwargs["url"] == "https://1.1.1.1:8888/strict_url"
    assert kwargs["data"] == "strict_payload"
    assert kwargs["headers"].get("Header") == "Strict"
    assert kwargs["headers"].get("Authorization") == "Bearer TOKEN_DOMINANTE"
    assert kwargs["ssl"] is fake_ssl
    assert isinstance(kwargs["timeout"], aiohttp.ClientTimeout)
    assert kwargs["timeout"].total == 10

    sess.request.reset_mock()
    ctrl.config = {}
    conn._force_close_connection = True
    await conn._async_execute_request(
        "  ", "http://external-api.local:9999/status", None, {}
    )
    args_http, kwargs_http = sess.request.call_args
    assert args_http == ("GET",)
    assert kwargs_http["url"] == "http://external-api.local:9999/status"
    assert kwargs_http["ssl"] is False
    assert kwargs_http["headers"].get("Authorization") == "Bearer test_token"
    assert kwargs_http["headers"].get("Connection") == "close"

    conn_ssl_none = _make_conn(session=sess)
    conn_ssl_none._shared_state.ssl_context = None
    sess.request.reset_mock()
    with patch.object(
        conn_ssl_none, "_create_ssl_context", AsyncMock(return_value=other_ssl)
    ) as mock_create:
        await conn_ssl_none._async_execute_request(
            "GET", "https://192.168.1.100:8888/test", None, {}
        )
    mock_create.assert_awaited_once()
    assert sess.request.call_args.kwargs["ssl"] is other_ssl

    for auth_status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        sess_auth = StubSession()
        conn_auth = _make_conn(session=sess_auth)
        conn_auth._shared_state.ssl_context = fake_ssl
        _, ctx_auth = _make_response(status=auth_status)
        sess_auth.request.return_value = ctx_auth
        with pytest.raises(AuthError, match="401 Unauthorized"):
            await conn_auth._async_execute_request(
                "GET", "https://192.168.1.100:8888/test", None, {}
            )
        assert sess_auth.request.call_count == 1

    sess_500 = StubSession()
    conn_500 = _make_conn(ip_address="1.1.1.1", session=sess_500)
    _, ctx_500 = _make_response(
        status=500,
        text="Internal Server Error",
        raise_for_status_exc=_make_response_error(500, "Internal Error"),
    )
    retry_500 = AsyncMock()
    retry_500.__aenter__.side_effect = _make_response_error(
        500, "Internal Error on retry"
    )
    sess_500.request.side_effect = [ctx_500, retry_500]
    with pytest.raises(CannotConnect, match="unexpected error response during retry"):
        await conn_500._async_execute_request(
            "GET", "http://1.1.1.1:8888/error", None, {}
        )

    sess_hdr = StubSession()
    conn_hdr = _make_conn(session=sess_hdr)
    conn_hdr._shared_state.ssl_context = fake_ssl
    sess_hdr.request.side_effect = aiohttp.http_exceptions.InvalidHeader(
        "Invalid header token"
    )
    with pytest.raises(InvalidHeaderError, match="HTTP header/protocol error"):
        await conn_hdr._async_execute_request(
            "GET", "https://192.168.1.100:8888/devices", None, None
        )
    assert sess_hdr.request.call_count == 1

    sess_retry = StubSession()
    conn_retry = _make_conn(ip_address="1.1.1.1", session=sess_retry)
    conn_retry._shared_state.ssl_context = fake_ssl
    _, ctx_retry_10 = _make_response(
        status=200,
        text='{"retry": "success"}',
        headers={"X-Retry": "1"},
        version=(1, 0),
    )
    sess_retry.request.side_effect = [
        aiohttp.ClientConnectorError(
            aiohttp.client_reqrep.ConnectionKey(
                "1.1.1.1", 8888, False, False, None, None, None
            ),
            OSError("mock error"),
        ),
        ctx_retry_10,
    ]
    r_text, r_hdrs = await conn_retry._async_execute_request(
        "POST", "https://1.1.1.1:8888/test", "payload_secreto", {"H": "1"}
    )
    assert (r_text, r_hdrs) == ('{"retry": "success"}', {"X-Retry": "1"})
    assert sess_retry.request.call_count == 2
    retry_args, retry_kwargs = sess_retry.request.call_args_list[1]
    assert retry_args == ("POST", "https://1.1.1.1:8888/test")
    assert retry_kwargs["data"] == "payload_secreto"
    assert retry_kwargs["headers"].get("H") == "1"
    assert retry_kwargs["headers"].get("Connection") == "close"
    assert retry_kwargs["ssl"] is fake_ssl
    assert retry_kwargs["timeout"].total == 10
    assert conn_retry._force_close_connection is True

    conn_retry._force_close_connection = False
    _, ctx_retry_11 = _make_response(status=200, text="{}", version=(1, 1))
    sess_retry.request.side_effect = [TimeoutError("drop"), ctx_retry_11]
    await conn_retry._async_execute_request(
        "GET", "https://1.1.1.1:8888/test", None, {}
    )
    assert conn_retry._force_close_connection is False

    conn_retry._force_close_connection = False
    sess_retry.request.side_effect = [
        aiohttp.ClientError("First drop"),
        aiohttp.ClientError("Second drop"),
    ]
    with pytest.raises(CannotConnect, match="unexpected error response during retry"):
        await conn_retry._async_execute_request(
            "GET", "https://1.1.1.1:8888/test", None, {}
        )
    assert conn_retry._force_close_connection is True

    conn_retry._force_close_connection = False
    first_timeout = AsyncMock()
    first_timeout.__aenter__.side_effect = TimeoutError("Initial timeout")
    retry_payload = AsyncMock()
    retry_payload.__aenter__.side_effect = aiohttp.ClientPayloadError(
        "Corrupt payload response"
    )
    sess_retry.request.side_effect = [first_timeout, retry_payload]
    with pytest.raises(
        InvalidHeaderError, match="HTTP header/protocol error during retry"
    ):
        await conn_retry._async_execute_request(
            "GET", "http://1.1.1.1:8888/test", None, {}
        )

    sess_forced = StubSession()
    conn_forced = _make_conn(session=sess_forced)
    conn_forced._shared_state.ssl_context = fake_ssl
    conn_forced._force_close_connection = True
    sess_forced.request.side_effect = aiohttp.ClientConnectorError(
        aiohttp.client_reqrep.ConnectionKey(
            "192.168.1.100", 8888, False, False, None, None, None
        ),
        OSError("Connection refused"),
    )
    with pytest.raises(
        CannotConnect,
        match=r"Cannot connect to 192\.168\.1\.100:8888 \(Connection refused\)",
    ):
        await conn_forced._async_execute_request(
            "GET", "https://192.168.1.100:8888/test", None, {}
        )
    assert sess_forced.request.call_count == 1

    sess_forced.request.side_effect = TimeoutError("read timeout")
    with pytest.raises(CannotConnect, match="Connection error: read timeout"):
        await conn_forced._async_execute_request(
            "GET", "https://192.168.1.100:8888/test", None, {}
        )

    resp_decode, ctx_decode = _make_response(status=200)
    resp_decode.text.side_effect = UnicodeDecodeError(
        "utf-8", b"\xff", 0, 1, "invalid start byte"
    )
    sess_forced.request.side_effect = None
    sess_forced.request.return_value = ctx_decode
    with pytest.raises(CannotConnect, match="Unexpected data parsing error"):
        await conn_forced._async_execute_request(
            "GET", "http://192.168.1.100:8888/test", None, {}
        )


async def test_embedded_command_execution_and_errors() -> None:
    """Verify _execute_embedded_command templates, params, delays, and error handling."""
    conn = _make_conn()
    await conn._execute_embedded_command({"state": "on"}, "/main", "GET", {})

    class SyncTemplate:
        """Minimal synchronous Jinja template stub recording parse_result."""

        def __init__(self, payload: str) -> None:
            self.payload = payload
            self.last_parse_result: bool | None = None

        def async_render(self, parse_result: bool = False) -> str:
            self.last_parse_result = parse_result
            return self.payload

    tmpl = SyncTemplate(
        '{"method": "PUT", "url": "/embed", "json": {"key": "val"}, "headers": {"X": "Y"}}'
    )
    embed_tmpl = MagicMock()
    embed_tmpl.params = {}
    embed_tmpl.post_delay = 3.0
    embed_tmpl.check_execute_condition = MagicMock(return_value=True)
    embed_tmpl.connection_template = tmpl
    embed_tmpl.async_execute = AsyncMock()
    conn._embedded_command = embed_tmpl

    with patch(
        "custom_components.climate_ip.connection.asyncio.sleep",
        new_callable=AsyncMock,
    ) as mock_sleep:
        await conn._execute_embedded_command(
            {"state": "on"}, "/main", "GET", {"Main": "1"}
        )

    assert tmpl.last_parse_result is False
    embed_tmpl.async_execute.assert_awaited_once_with(
        method="PUT",
        url="/embed",
        data=json_dumps({"key": "val"}),
        headers={"X": "Y"},
        device_state={"state": "on"},
    )
    mock_sleep.assert_awaited_once_with(3.0)

    ctrl: Any = MagicMock(
        config={CONF_TOKEN: "test_token", CONF_DEVICE_ID: "sub_device_id"},
        device_id="sub_device_id",
        unique_id="u1",
        log_prefix="[u1]",
    )
    conn.set_controller_ref(ctrl)
    conn._params = {CONF_MAC: "11:22:33:44:55:66"}
    embed_params = MagicMock()
    embed_params.connection_template = None
    embed_params.post_delay = 0.0
    embed_params.check_execute_condition = MagicMock(return_value=True)
    embed_params.params = {
        "method": "POST",
        "url": "/embedded_endpoint/__CLIMATE_IP_HOST__",
        "json": {
            "action": "test",
            "token": "__CLIMATE_IP_TOKEN__",
            "device": "__DEVICE_ID__",
            "mac": "__CLIMATE_IP_MAC__",
        },
    }
    embed_params.async_execute = AsyncMock()
    conn._embedded_command = embed_params

    await conn._execute_embedded_command({}, "/main", "GET", {})
    embed_params.async_execute.assert_awaited_once_with(
        method="POST",
        url="/embedded_endpoint/192.168.1.100",
        data='{"action":"test","token":"test_token","device":"sub_device_id","mac":"11:22:33:44:55:66"}',
        headers={},
        device_state={},
    )

    embed_params.async_execute.reset_mock()
    embed_params.params = {"dummy_key": "force_execution"}
    await conn._execute_embedded_command(
        {"state": "on"}, "/main_url", "PUT", {"Main-Header": "Present"}
    )
    embed_params.async_execute.assert_awaited_once_with(
        method="PUT",
        url="/main_url",
        data=None,
        headers={"Main-Header": "Present"},
        device_state={"state": "on"},
    )

    embed_params.async_execute.reset_mock()
    embed_params.params = {}
    await conn._execute_embedded_command({"state": "on"}, "/main", "GET", {})
    embed_params.async_execute.assert_not_awaited()

    embed_params.params = {"url": "/embedded"}
    embed_params.post_delay = 3.0
    embed_params.check_execute_condition.return_value = False
    with patch(
        "custom_components.climate_ip.connection.asyncio.sleep",
        new_callable=AsyncMock,
    ) as mock_sleep:
        await conn._execute_embedded_command({"state": "on"}, "/main", "PUT", {})
    embed_params.async_execute.assert_not_awaited()
    mock_sleep.assert_not_awaited()

    with patch("custom_components.climate_ip.connection_aiohttp._LOGGER") as mock_log:
        await conn._execute_embedded_command(None, "/main", "GET", {})
    embed_params.async_execute.assert_not_awaited()
    mock_log.warning.assert_called_once_with(
        "%s [async_execute] Embedded command found, but cannot check its condition (device_state is missing). Skipping.",
        conn.log_prefix,
    )

    embed_params.check_execute_condition.return_value = True
    for exc_cls, msg in ((CannotConnect, "API Failure"), (AuthError, "Denied")):
        err_obj = exc_cls(msg)
        embed_params.async_execute = AsyncMock(side_effect=err_obj)
        with (
            patch(
                "custom_components.climate_ip.connection_aiohttp._LOGGER"
            ) as mock_log,
            pytest.raises(exc_cls, match=msg),
        ):
            await conn._execute_embedded_command({"state": "on"}, "/main", "GET", {})
        mock_log.warning.assert_called_once_with(
            "%s [async_execute] Embedded command failed due to connection error: %s",
            conn.log_prefix,
            err_obj,
        )

    embed_params.async_execute = AsyncMock(
        side_effect=aiohttp.ClientError("Socket dropped")
    )
    with pytest.raises(CannotConnect, match="Embedded command network error"):
        await conn._execute_embedded_command({"state": "on"}, "/main", "GET", {})

    embed_params.params = {}
    embed_params.connection_template = SyncTemplate("invalid json {[")
    with pytest.raises(CannotConnect, match="Embedded command parsing error"):
        await conn._execute_embedded_command({"state": "on"}, "/main", "GET", {})


async def test_async_execute_orchestration_and_poll_reset() -> None:
    """Verify async_execute delegation, condition skip, probe optimization, and poll reset."""
    conn = _make_conn(ip_address="1.1.1.1")
    with (
        patch.object(conn, "_try_connection", AsyncMock(return_value=None)),
        patch.object(
            conn, "_execute_embedded_command", new_callable=AsyncMock
        ) as mock_embed,
        patch.object(
            conn,
            "_async_execute_request",
            AsyncMock(return_value=("DELEGATED", {"H": "2"})),
        ) as mock_req,
    ):
        res = await conn.async_execute(
            "PATCH", "/main", "payload", {"H": "1"}, device_state={"k": "v"}
        )
    assert res == ("DELEGATED", {"H": "2"})
    mock_embed.assert_awaited_once_with({"k": "v"}, "/main", "PATCH", {"H": "1"})
    mock_req.assert_awaited_once_with(
        "PATCH", "https://1.1.1.1:8888/main", "payload", {"H": "1"}
    )

    with (
        patch.object(conn, "_try_connection", AsyncMock(return_value=None)),
        patch.object(conn, "_execute_embedded_command", AsyncMock()),
        patch.object(conn, "check_execute_condition", MagicMock(return_value=False)),
        patch.object(conn, "_async_execute_request", AsyncMock()) as mock_req,
    ):
        assert await conn.async_execute("GET", "/main", None, {}, {"s": 1}) == (
            "{}",
            {},
        )
        mock_req.assert_not_awaited()

    conn._params = {"url": "/devices"}
    with (
        patch.object(conn, "_try_connection", AsyncMock(return_value="PROBE_OK")),
        patch.object(conn, "_execute_embedded_command", AsyncMock()),
        patch.object(
            conn,
            "_async_execute_request",
            AsyncMock(return_value=("REQ_FALLBACK", {})),
        ) as mock_req,
    ):
        assert await conn.async_execute("GET", "/devices", None, {}) == (
            "PROBE_OK",
            None,
        )
        mock_req.assert_not_awaited()

        res_post = await conn.async_execute("POST", "/devices", None, {})
        assert res_post == ("REQ_FALLBACK", {})
        mock_req.assert_awaited_with("POST", "https://1.1.1.1:8888/devices", None, {})

        mock_req.reset_mock()
        res_other = await conn.async_execute("GET", "/other", None, {})
        assert res_other == ("REQ_FALLBACK", {})
        mock_req.assert_awaited_with("GET", "https://1.1.1.1:8888/other", None, {})

    for is_poll, keep_alive, should_close in (
        (True, False, True),
        (True, True, False),
        (False, False, False),
        (False, True, False),
    ):
        conn_poll = _make_conn(
            {CONF_KEEP_ALIVE: keep_alive, CONF_TOKEN: "tok"}, ip_address="1.1.1.1"
        )
        local_sess = StubSession()
        conn_poll._shared_state.local_session = local_sess  # type: ignore[assignment]
        with (
            patch.object(conn_poll, "_try_connection", AsyncMock(return_value=None)),
            patch.object(conn_poll, "_execute_embedded_command", AsyncMock()),
            patch.object(
                conn_poll,
                "_async_execute_request",
                AsyncMock(return_value=("{}", {})),
            ),
        ):
            await conn_poll.async_execute("GET", "/test", None, {}, _is_poll=is_poll)
        if should_close:
            local_sess.close.assert_awaited_once()
            assert conn_poll._shared_state.local_session is None
        else:
            local_sess.close.assert_not_awaited()
            assert conn_poll._shared_state.local_session is local_sess

    conn_edge = _make_conn(
        {CONF_KEEP_ALIVE: False, CONF_TOKEN: "tok"}, ip_address="1.1.1.1"
    )
    conn_edge._shared_state.local_session = None
    with (
        patch.object(conn_edge, "_try_connection", AsyncMock(return_value=None)),
        patch.object(conn_edge, "_execute_embedded_command", AsyncMock()),
        patch.object(
            conn_edge, "_async_execute_request", AsyncMock(return_value=("{}", {}))
        ),
    ):
        await conn_edge.async_execute("GET", "/test", None, {}, _is_poll=True)

        closed_sess = StubSession()
        closed_sess.closed = True
        conn_edge._shared_state.local_session = closed_sess  # type: ignore[assignment]
        await conn_edge.async_execute("GET", "/test", None, {}, _is_poll=True)
        closed_sess.close.assert_not_awaited()
        assert conn_edge._shared_state.local_session is None

        for exc in (
            aiohttp.ClientError("Close failure"),
            TimeoutError("Close timeout"),
            OSError("Close os error"),
        ):
            err_sess = StubSession()
            err_sess.close = AsyncMock(side_effect=exc)
            conn_edge._shared_state.local_session = err_sess  # type: ignore[assignment]
            res_text, _ = await conn_edge.async_execute(
                "GET", "/test", None, {}, _is_poll=True
            )
            assert res_text == "{}"
            err_sess.close.assert_awaited_once()
            assert conn_edge._shared_state.local_session is None
