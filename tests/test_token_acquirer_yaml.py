"""Canonical, orthogonal test suite for GenericYamlTokenAcquirer."""

import asyncio
from pathlib import Path
import re
import ssl
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from custom_components.climate_ip import token_acquirer_yaml
from custom_components.climate_ip.exceptions import (
    AuthTurnedOffError,
    CannotConnect,
    TokenAcquisitionError,
)
from custom_components.climate_ip.token_acquirer_yaml import (
    GenericYamlTokenAcquirer,
    _build_raw_http_post,
    _encode_stream_payload,
    _extract_token,
    _is_stream_pairing_accepted,
    _normalize_http_response,
    _safe_close_resource,
)

assert token_acquirer_yaml.__file__ is not None
MODULE_DIR = Path(token_acquirer_yaml.__file__).parent


class MockStreamReader:
    """Concrete mock for asyncio.StreamReader."""

    def __init__(self, chunks: list[bytes]) -> None:
        """Initialize mock stream reader with preset byte chunks."""
        self.chunks = chunks
        self.idx = 0
        self.last_read_size: int | None = None

    async def read(self, n: int = -1) -> bytes:
        """Return next chunk or EOF bytes and record requested read size."""
        self.last_read_size = n
        if self.idx < len(self.chunks):
            chunk = self.chunks[self.idx]
            self.idx += 1
            return chunk
        return b""


class MockStreamWriter:
    """Concrete mock for asyncio.StreamWriter."""

    def __init__(self) -> None:
        """Initialize mock stream writer buffers and close flags."""
        self.written_data = b""
        self.closed = False
        self.wait_closed_called = False

    def write(self, data: bytes) -> None:
        """Accumulate written bytes."""
        self.written_data += data

    async def drain(self) -> None:
        """Simulate async socket drain."""

    def close(self) -> None:
        """Mark writer closed."""
        self.closed = True

    async def wait_closed(self) -> None:
        """Mark wait_closed awaited."""
        self.wait_closed_called = True


def _make_timeout_cm() -> MagicMock:
    """Construct canonical AsyncMock context manager for asyncio.timeout."""
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock()
    ctx.__aexit__ = AsyncMock(return_value=False)
    return ctx


def _make_hass() -> MagicMock:
    """Create a lightweight mock Home Assistant instance."""
    hass = MagicMock()
    hass.config.api.local_ip = "192.168.1.100"
    return hass


def _make_stream_config() -> dict[str, Any]:
    """Create a fresh stream mode YAML config dictionary."""
    return {
        "mode": "stream",
        "buffer_size": 4096,
        "reconnect_delay": 0.01,
        "tls_config": {
            "strategies": [
                {"cert": "__user_cert__", "verify_mode": "CERT_REQUIRED"},
                {"cert": "__default_cert__", "verify_mode": "CERT_NONE"},
            ],
            "ciphers": ["HIGH:!DH:!aNULL:@SECLEVEL=0"],
            "default_cert": "ac14k_m.pem",
        },
        "request_pairing": {
            "port": 2878,
            "payload": '<Request Type="GetToken" />\r\n',
            "success_template": {
                "match": 'Status="Ready"',
                "fallback_match": 'InvalidateAccount="true"',
            },
        },
        "wait_token": {"timeout_seconds": 45},
        "error_template": {"match": 'ErrorCode="301"'},
        "extract_template": {"regex": r'Token="(.*?)"'},
    }


def _make_listener_config() -> dict[str, Any]:
    """Create a fresh listener mode YAML config dictionary."""
    return {
        "mode": "listener",
        "buffer_size": 4096,
        "listener": {
            "port": 8889,
            "timeout_seconds": 60,
            "success_response": "HTTP/1.1 200 OK\r\n\r\n",
            "error_response": "HTTP/1.1 400 Bad Request\r\n\r\n",
        },
        "tls_config": {
            "ciphers": ["HIGH:!aNULL:!MD5:@SECLEVEL=0"],
            "default_cert": "ac14k_m.pem",
        },
        "request_pairing": {
            "port": 8888,
            "path": "/devicetoken/request",
            "headers": {"Content-Type": "application/json"},
            "payload": '{"DeviceToken":"xxxxxxxxxxx"}',
        },
        "extract_template": {"regex": r'DeviceToken[\s"\':]*([a-zA-Z0-9_\-]+)'},
    }


def test_pure_protocol_helpers() -> None:
    """Verify pure protocol parsing, formatting, and frame-building helpers."""
    # _extract_token edge cases and strip_quotes contract
    assert _extract_token("", r"Token: (\S+)") is None
    assert _extract_token("text", None) is None
    assert _extract_token("text", "") is None
    assert _extract_token("No match here", r"Token: (\S+)") is None
    assert _extract_token('Token: "SECRET"', r"Token: (\S+)") == '"SECRET"'
    assert (
        _extract_token('Token: "SECRET"', r"Token: (\S+)", strip_quotes=False)
        == '"SECRET"'
    )
    assert (
        _extract_token('Token: "SECRET"', r"Token: (\S+)", strip_quotes=True)
        == "SECRET"
    )

    # _normalize_http_response CRLF normalization and UTF-8 encoding
    assert (
        _normalize_http_response("HTTP/1.1 200 OK\r\nX-A: 1\n\n")
        == b"HTTP/1.1 200 OK\r\nX-A: 1\r\n\r\n"
    )
    assert _normalize_http_response("café\n") == "café\r\n".encode()

    # _encode_stream_payload bytes passthrough and escaped CRLF conversion
    raw = b"raw_bytes"
    assert _encode_stream_payload(raw) is raw
    assert (
        _encode_stream_payload('<Request Type="GetToken" />\\r\\n')
        == b'<Request Type="GetToken" />\r\n'
    )
    assert _encode_stream_payload("") == b""

    # _build_raw_http_post: str body uses UTF-8 byte length and avoids mutating caller headers
    caller_headers = {"Content-Type": "text/plain"}
    post_utf8 = _build_raw_http_post(
        "/devicetoken/request", "192.168.1.100:8889", caller_headers, "café"
    )
    assert (
        post_utf8
        == (
            "POST /devicetoken/request HTTP/1.1\r\n"
            "Host: 192.168.1.100:8889\r\n"
            "Content-Type: text/plain\r\n"
            "Content-Length: 5\r\n"
            "\r\n"
            "café"
        ).encode()
    )
    assert caller_headers == {"Content-Type": "text/plain"}

    # _build_raw_http_post: bytes body preserves existing Content-Length
    post_bytes = _build_raw_http_post(
        "/custom",
        "10.0.0.1:8889",
        {"Content-Type": "application/json", "Content-Length": "99"},
        b'{"a":1}',
    )
    assert (
        post_bytes
        == b'POST /custom HTTP/1.1\r\nHost: 10.0.0.1:8889\r\nContent-Type: application/json\r\nContent-Length: 99\r\n\r\n{"a":1}'
    )

    # _build_raw_http_post: empty body omits Content-Length
    assert (
        _build_raw_http_post("/p", "1.2.3.4:8889", {}, "")
        == b"POST /p HTTP/1.1\r\nHost: 1.2.3.4:8889\r\n\r\n"
    )

    # _is_stream_pairing_accepted full truth table
    assert _is_stream_pairing_accepted("any", "", "") is True
    assert _is_stream_pairing_accepted('Status="Ready"', 'Status="Ready"', "") is True
    assert (
        _is_stream_pairing_accepted(
            'Secondary="true"', 'Status="Ready"', 'Secondary="true"'
        )
        is True
    )
    assert (
        _is_stream_pairing_accepted(
            'Status="Error"', 'Status="Ready"', 'Secondary="true"'
        )
        is False
    )
    assert _is_stream_pairing_accepted('Status="Error"', 'Status="Ready"', "") is False


def test_acquirer_init_properties_and_cert_resolution() -> None:
    """Verify initialization, config properties, local IP lookup, and cert resolution."""
    hass = _make_hass()
    cfg = _make_stream_config()
    acq = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg)

    assert acq.hass is hass
    assert acq.ip_address == "192.168.1.100"
    assert acq.auth_config == cfg
    assert acq.user_cert_path is None
    assert not acq._token_received_event.is_set()
    assert acq._received_token is None
    assert acq._server is None
    assert acq._bound_port is None
    assert acq._reader is None
    assert acq._writer is None
    assert acq._initial_stream_data is None
    assert acq._buffer_size == 4096
    assert type(acq._buffer_size) is int
    assert acq._extract_regex == r'Token="(.*?)"'
    assert acq._local_ip == "192.168.1.100"

    # Property edge cases and local_ip fallbacks
    acq_custom = GenericYamlTokenAcquirer(
        SimpleNamespace(config=SimpleNamespace(api=SimpleNamespace(local_ip=None))),  # type: ignore[arg-type]
        "192.168.1.100",
        {"buffer_size": "2048", "extract_template": {"regex": 123}},
        cert_path="/my/user/cert.pem",
    )
    assert acq_custom._buffer_size == 2048
    assert type(acq_custom._buffer_size) is int
    assert acq_custom._extract_regex == "123"
    assert acq_custom._local_ip == "0.0.0.0"
    assert acq_custom._resolve_cert_path("__user_cert__") == "/my/user/cert.pem"

    acq_no_api = GenericYamlTokenAcquirer(
        SimpleNamespace(config=SimpleNamespace(api=None)),  # type: ignore[arg-type]
        "192.168.1.100",
        {"extract_template": {"regex": None}},
    )
    assert acq_no_api._buffer_size == 4096
    assert acq_no_api._extract_regex is None
    assert acq_no_api._local_ip == "0.0.0.0"

    acq_no_cfg = GenericYamlTokenAcquirer(
        SimpleNamespace(config=None),  # type: ignore[arg-type]
        "192.168.1.100",
        {},
    )
    assert acq_no_cfg._extract_regex is None
    assert acq_no_cfg._local_ip == "0.0.0.0"
    assert acq_no_cfg._resolve_cert_path("__default_cert__") is None

    # Certificate path resolution sentinels and slash handling
    assert acq._resolve_cert_path(None) is None
    assert acq._resolve_cert_path("") == ""
    assert acq._resolve_cert_path("__user_cert__") is None
    assert acq._resolve_cert_path("__default_cert__") == str(MODULE_DIR / "ac14k_m.pem")
    assert acq._resolve_cert_path("/absolute/path.pem") == "/absolute/path.pem"
    assert acq._resolve_cert_path("C:\\windows\\path.pem") == "C:\\windows\\path.pem"
    assert acq._resolve_cert_path("certs/relative.pem") == "certs/relative.pem"
    assert acq._resolve_cert_path("certs\\relative.pem") == "certs\\relative.pem"
    assert acq._resolve_cert_path("standalone_cert.pem") == str(
        MODULE_DIR / "standalone_cert.pem"
    )

    acq_bare_user = GenericYamlTokenAcquirer(
        hass, "192.168.1.100", {}, cert_path="user.pem"
    )
    assert acq_bare_user._resolve_cert_path("__user_cert__") == str(
        MODULE_DIR / "user.pem"
    )


async def test_safe_close_and_async_close() -> None:
    """Verify _safe_close_resource and GenericYamlTokenAcquirer.async_close."""
    await _safe_close_resource(None)

    active_res = AsyncMock()
    await _safe_close_resource(active_res)
    active_res.close.assert_called_once()
    active_res.wait_closed.assert_awaited_once()

    err_close_res = AsyncMock()
    err_close_res.close = MagicMock(side_effect=OSError("close failed"))
    await _safe_close_resource(err_close_res)
    err_close_res.close.assert_called_once()
    err_close_res.wait_closed.assert_not_awaited()

    err_wait_res = AsyncMock()
    err_wait_res.close = MagicMock()
    err_wait_res.wait_closed.side_effect = RuntimeError("wait_closed failed")
    await _safe_close_resource(err_wait_res)
    err_wait_res.close.assert_called_once()
    err_wait_res.wait_closed.assert_awaited_once()

    acq = GenericYamlTokenAcquirer(_make_hass(), "192.168.1.100", _make_stream_config())
    await acq.async_close()
    assert acq._server is None
    assert acq._writer is None
    assert acq._reader is None

    mock_server = AsyncMock()
    mock_writer = AsyncMock()
    acq._server = mock_server
    acq._writer = mock_writer
    acq._reader = MagicMock()

    await acq.async_close()
    mock_server.close.assert_called_once()
    mock_server.wait_closed.assert_awaited_once()
    mock_writer.close.assert_called_once()
    mock_writer.wait_closed.assert_awaited_once()
    assert acq._server is None
    assert acq._writer is None
    assert acq._reader is None


async def test_listener_server_lifecycle_and_port_fallback() -> None:
    """Verify listener server startup, lingering cleanup, EADDRINUSE retry, and error propagation."""
    hass = _make_hass()
    expected_cert = str(MODULE_DIR / "ac14k_m.pem")

    # 1. Success with lingering server cleanup
    acq = GenericYamlTokenAcquirer(
        hass, "192.168.1.50", _make_listener_config(), cert_path="ac14k_m.pem"
    )
    lingering_server = AsyncMock()
    acq._server = lingering_server
    mock_ssl_ctx = MagicMock()
    mock_server = AsyncMock()

    with (
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ) as mock_create_ssl,
        patch("asyncio.start_server", return_value=mock_server) as mock_start_server,
        patch(
            "custom_components.climate_ip.token_acquirer_yaml._LOGGER"
        ) as mock_logger,
    ):
        await acq._start_listener_server()

        lingering_server.close.assert_called_once()
        lingering_server.wait_closed.assert_awaited_once()
        assert acq._server is mock_server
        assert acq._bound_port == 8889
        assert acq.auth_config["listener"]["port"] == 8889
        mock_create_ssl.assert_awaited_once_with(
            cert_path=expected_cert,
            ciphers="HIGH:!aNULL:!MD5:@SECLEVEL=0",
            is_server=True,
        )
        mock_start_server.assert_awaited_once_with(
            acq._handle_client, "192.168.1.100", 8889, ssl=mock_ssl_ctx
        )
        mock_logger.info.assert_not_called()

    # 2. Minimal config falls back to cert=None, DEFAULT_CIPHER, port=8889
    acq_min = GenericYamlTokenAcquirer(hass, "192.168.1.50", {"mode": "listener"})
    with (
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ) as mock_create_ssl,
        patch("asyncio.start_server", return_value=mock_server) as mock_start_server,
    ):
        await acq_min._start_listener_server()
        mock_create_ssl.assert_awaited_once_with(
            cert_path=None,
            ciphers="HIGH:!aNULL:!MD5:@SECLEVEL=0",
            is_server=True,
        )
        mock_start_server.assert_awaited_once_with(
            acq_min._handle_client, "192.168.1.100", 8889, ssl=mock_ssl_ctx
        )
        assert acq_min._bound_port == 8889

    # 3. Custom port and custom ciphers
    custom_cfg = _make_listener_config()
    custom_cfg["listener"]["port"] = 9999
    custom_cfg["tls_config"]["ciphers"] = ["CUSTOM-CIPHER-SUITE"]
    acq_custom = GenericYamlTokenAcquirer(hass, "192.168.1.50", custom_cfg)
    with (
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ) as mock_create_ssl,
        patch("asyncio.start_server", return_value=mock_server) as mock_start_server,
    ):
        await acq_custom._start_listener_server()
        mock_create_ssl.assert_awaited_once_with(
            cert_path=expected_cert,
            ciphers="CUSTOM-CIPHER-SUITE",
            is_server=True,
        )
        mock_start_server.assert_awaited_once_with(
            acq_custom._handle_client, "192.168.1.100", 9999, ssl=mock_ssl_ctx
        )

    # 4. EADDRINUSE retry binds fallback port 8890 and updates listener_cfg["port"]
    acq_retry = GenericYamlTokenAcquirer(hass, "192.168.1.50", _make_listener_config())
    with (
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ),
        patch(
            "asyncio.start_server",
            side_effect=[OSError(98, "Address already in use"), mock_server],
        ) as mock_start_server,
        patch(
            "custom_components.climate_ip.token_acquirer_yaml._LOGGER"
        ) as mock_logger,
    ):
        await acq_retry._start_listener_server()

        assert acq_retry._server is mock_server
        assert acq_retry._bound_port == 8890
        assert acq_retry.auth_config["listener"]["port"] == 8890
        assert mock_start_server.call_args_list == [
            call(acq_retry._handle_client, "192.168.1.100", 8889, ssl=mock_ssl_ctx),
            call(acq_retry._handle_client, "192.168.1.100", 8890, ssl=mock_ssl_ctx),
        ]
        mock_logger.debug.assert_called_once_with(
            "Port %s already in use, trying next port", 8889
        )
        mock_logger.info.assert_called_once_with(
            "Listener port %s was busy, successfully bound to fallback port %s",
            8889,
            8890,
        )

    # 5. EADDRINUSE exhaustion across all 5 retries raises final OSError (CRITICAL_SOLO_KILLER)
    acq_exhaust = GenericYamlTokenAcquirer(
        hass, "192.168.1.50", _make_listener_config()
    )
    stale_server = AsyncMock()
    acq_exhaust._server = stale_server
    addr_in_use_error = OSError(98, "Address already in use")
    with (
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ),
        patch(
            "asyncio.start_server",
            side_effect=addr_in_use_error,
        ) as mock_start_server,
        patch(
            "custom_components.climate_ip.token_acquirer_yaml._LOGGER"
        ) as mock_logger,
    ):
        with pytest.raises(OSError) as exc_info:
            await acq_exhaust._start_listener_server()

        assert exc_info.value is addr_in_use_error
        assert exc_info.value.errno == 98
        assert mock_start_server.call_args_list == [
            call(
                acq_exhaust._handle_client,
                "192.168.1.100",
                8889 + i,
                ssl=mock_ssl_ctx,
            )
            for i in range(5)
        ]
        assert mock_logger.debug.call_args_list == [
            call("Port %s already in use, trying next port", 8889 + i) for i in range(5)
        ]
        mock_logger.info.assert_not_called()
        assert acq_exhaust._server is None
        assert acq_exhaust._bound_port is None

    # 6. Non-98 OSError propagates immediately without retries
    acq_perm = GenericYamlTokenAcquirer(hass, "192.168.1.50", _make_listener_config())
    perm_error = OSError(13, "Permission denied")
    with (
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ),
        patch("asyncio.start_server", side_effect=perm_error) as mock_start_server,
        patch(
            "custom_components.climate_ip.token_acquirer_yaml._LOGGER"
        ) as mock_logger,
    ):
        with pytest.raises(OSError) as exc_info:
            await acq_perm._start_listener_server()

        assert exc_info.value is perm_error
        assert exc_info.value.errno == 13
        mock_start_server.assert_awaited_once_with(
            acq_perm._handle_client, "192.168.1.100", 8889, ssl=mock_ssl_ctx
        )
        mock_logger.debug.assert_not_called()
        mock_logger.info.assert_not_called()


async def test_listener_handle_client() -> None:
    """Verify listener client socket reading, token extraction, HTTP replies, and cleanup."""
    hass = _make_hass()

    # 1. Exact 10.0s timeout and default 200 OK when listener section is omitted
    acq_no_listener = GenericYamlTokenAcquirer(
        hass,
        "192.168.1.50",
        {
            "mode": "listener",
            "extract_template": {"regex": r'DeviceToken:\s*"([^"]+)"'},
        },
    )
    reader1 = MockStreamReader([b'DeviceToken: "default_succ_token"'])
    writer1 = MockStreamWriter()
    with patch(
        "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
        return_value=_make_timeout_cm(),
    ) as mock_timeout:
        await acq_no_listener._handle_client(reader1, writer1)  # type: ignore[arg-type]

    mock_timeout.assert_called_once_with(10.0)
    assert reader1.last_read_size == 4096
    assert acq_no_listener._received_token == "default_succ_token"
    assert acq_no_listener._token_received_event.is_set()
    assert writer1.written_data == b"HTTP/1.1 200 OK\r\n\r\n"
    assert writer1.closed is True
    assert writer1.wait_closed_called is True

    # 2. Multi-chunk accumulation across split token boundary
    acq_chunks = GenericYamlTokenAcquirer(hass, "192.168.1.50", _make_listener_config())
    reader2 = MockStreamReader(
        [
            b'POST / HTTP/1.1\r\nHost: 192.168.1.100\r\n\r\n{"DeviceTok',
            b'en": "accumulated_split_12345"}',
        ]
    )
    writer2 = MockStreamWriter()
    await acq_chunks._handle_client(reader2, writer2)  # type: ignore[arg-type]
    assert acq_chunks._received_token == "accumulated_split_12345"
    assert acq_chunks._token_received_event.is_set()
    assert writer2.written_data == b"HTTP/1.1 200 OK\r\n\r\n"

    # 3. Custom success_response and error_response with CRLF normalization
    custom_cfg = _make_listener_config()
    custom_cfg["listener"]["success_response"] = "HTTP/1.1 200 CUSTOM_OK\n\n"
    custom_cfg["listener"]["error_response"] = "HTTP/1.1 400 CUSTOM_BAD\n\n"
    acq_custom = GenericYamlTokenAcquirer(hass, "192.168.1.50", custom_cfg)

    writer_succ = MockStreamWriter()
    await acq_custom._handle_client(
        MockStreamReader([b'DeviceToken: "valid_token_abc"']),  # type: ignore[arg-type]
        writer_succ,  # type: ignore[arg-type]
    )
    assert acq_custom._received_token == "valid_token_abc"
    assert writer_succ.written_data == b"HTTP/1.1 200 CUSTOM_OK\r\n\r\n"

    acq_custom._received_token = None
    acq_custom._token_received_event.clear()
    writer_err = MockStreamWriter()
    await acq_custom._handle_client(
        MockStreamReader([b'{"NoToken": "here"}']),  # type: ignore[arg-type]
        writer_err,  # type: ignore[arg-type]
    )
    assert acq_custom._received_token is None
    assert not acq_custom._token_received_event.is_set()
    assert writer_err.written_data == b"HTTP/1.1 400 CUSTOM_BAD\r\n\r\n"

    # 4. Minimal listener config sends default 400 Bad Request when no regex configured
    acq_min = GenericYamlTokenAcquirer(hass, "192.168.1.50", {"mode": "listener"})
    writer_min = MockStreamWriter()
    await acq_min._handle_client(
        MockStreamReader([b'DeviceToken: "extracted_123"']),  # type: ignore[arg-type]
        writer_min,  # type: ignore[arg-type]
    )
    assert writer_min.written_data == b"HTTP/1.1 400 Bad Request\r\n\r\n"
    assert acq_min._received_token is None

    # 5. Post-loop fallback extraction strips quotes, plus early-break and empty EOF guards
    acq_fb = GenericYamlTokenAcquirer(hass, "192.168.1.50", _make_listener_config())
    acq_fb.auth_config["extract_template"]["regex"] = r"Token[\s:]*([^\s]+)"
    writer_fb = MockStreamWriter()
    with patch(
        "custom_components.climate_ip.token_acquirer_yaml.re.search",
        side_effect=[
            None,
            re.search(r"Token[\s:]*([^\s]+)", 'Token: "quoted_fallback_token"'),
        ],
    ):
        await acq_fb._handle_client(
            MockStreamReader([b'Token: "quoted_fallback_token"']),  # type: ignore[arg-type]
            writer_fb,  # type: ignore[arg-type]
        )
    assert acq_fb._received_token == "quoted_fallback_token"
    assert acq_fb._token_received_event.is_set()
    assert writer_fb.written_data == b"HTTP/1.1 200 OK\r\n\r\n"

    acq_spy = GenericYamlTokenAcquirer(hass, "192.168.1.50", _make_listener_config())
    writer_spy = MockStreamWriter()
    with patch(
        "custom_components.climate_ip.token_acquirer_yaml._extract_token",
        wraps=_extract_token,
    ) as mock_extract:
        await acq_spy._handle_client(
            MockStreamReader(
                [b'HTTP/1.1 200 OK\r\nDeviceToken: "chunked_token_123"\r\n}']
            ),  # type: ignore[arg-type]
            writer_spy,  # type: ignore[arg-type]
        )
        assert mock_extract.call_count == 1
    assert acq_spy._received_token == "chunked_token_123"

    acq_eof = GenericYamlTokenAcquirer(hass, "192.168.1.50", _make_listener_config())
    writer_eof = MockStreamWriter()
    with patch(
        "custom_components.climate_ip.token_acquirer_yaml._extract_token",
        wraps=_extract_token,
    ) as mock_extract_eof:
        await acq_eof._handle_client(MockStreamReader([]), writer_eof)  # type: ignore[arg-type]
        assert mock_extract_eof.call_count == 0
    assert writer_eof.written_data == b"HTTP/1.1 400 Bad Request\r\n\r\n"

    # 6. Exception during write is caught and writer is still closed
    acq_exc = GenericYamlTokenAcquirer(hass, "192.168.1.50", _make_listener_config())
    writer_exc = MockStreamWriter()
    writer_exc.write = MagicMock(side_effect=RuntimeError("Socket write error"))  # type: ignore[method-assign]
    await acq_exc._handle_client(
        MockStreamReader([b'DeviceToken: "token_abc"\r\n}']),  # type: ignore[arg-type]
        writer_exc,  # type: ignore[arg-type]
    )
    assert writer_exc.closed is True
    assert writer_exc.wait_closed_called is True


async def test_listener_initiate_pairing_and_socket_errors() -> None:
    """Verify listener pairing trigger HTTP POST, fallback defaults, and socket errors."""
    hass = _make_hass()
    expected_cert = str(MODULE_DIR / "ac14k_m.pem")
    mock_ssl_ctx = MagicMock()

    # 1. Full config success (using listener["port"] when _bound_port is None)
    acq = GenericYamlTokenAcquirer(
        hass, "192.168.1.50", _make_listener_config(), cert_path="ac14k_m.pem"
    )
    captured_timeouts: list[float | None] = []

    async def spy_wait_for(coro: Any, timeout: float | None = None) -> Any:
        captured_timeouts.append(timeout)
        return await coro

    reader1 = MockStreamReader([b"HTTP/1.1 200 OK\r\n\r\n"])
    writer1 = MockStreamWriter()
    with (
        patch.object(acq, "_start_listener_server", new_callable=AsyncMock) as mock_srv,
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ) as mock_ssl,
        patch("asyncio.open_connection", return_value=(reader1, writer1)) as mock_open,
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.wait_for",
            side_effect=spy_wait_for,
        ),
    ):
        res1 = await acq.async_initiate_pairing()

    assert captured_timeouts == [5.0]
    mock_srv.assert_awaited_once()
    mock_ssl.assert_awaited_once_with(
        cert_path=expected_cert,
        ciphers="HIGH:!aNULL:!MD5:@SECLEVEL=0",
        verify_mode=ssl.CERT_NONE,
    )
    mock_open.assert_awaited_once_with("192.168.1.50", 8888, ssl=mock_ssl_ctx)
    assert reader1.last_read_size == 4096
    assert writer1.closed is True
    assert writer1.wait_closed_called is True
    assert writer1.written_data.decode("utf-8") == (
        "POST /devicetoken/request HTTP/1.1\r\n"
        "Host: 192.168.1.100:8889\r\n"
        "Content-Type: application/json\r\n"
        "Content-Length: 29\r\n"
        "\r\n"
        '{"DeviceToken":"xxxxxxxxxxx"}'
    )
    assert res1 == {"ok": True, "config": "listener_started"}

    # 2. Minimal config with _bound_port overriding listener["port"]
    acq_min = GenericYamlTokenAcquirer(
        hass, "192.168.1.50", {"mode": "listener", "listener": {"port": 8889}}
    )
    acq_min._bound_port = 8891
    reader2 = MockStreamReader([b"HTTP/1.1 200 OK\r\n\r\n"])
    writer2 = MockStreamWriter()
    with (
        patch.object(acq_min, "_start_listener_server", new_callable=AsyncMock),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ) as mock_ssl,
        patch("asyncio.open_connection", return_value=(reader2, writer2)) as mock_open,
    ):
        res2 = await acq_min.async_initiate_pairing()

    mock_ssl.assert_awaited_once_with(
        cert_path=None, ciphers="HIGH", verify_mode=ssl.CERT_NONE
    )
    mock_open.assert_awaited_once_with("192.168.1.50", 8888, ssl=mock_ssl_ctx)
    assert (
        writer2.written_data
        == b"POST /devicetoken/request HTTP/1.1\r\nHost: 192.168.1.100:8891\r\n\r\n"
    )
    assert res2 == {"ok": True, "config": "listener_started"}

    # 3. Custom path, port, verify_mode=CERT_REQUIRED, bytes payload, and existing Content-Length
    custom_cfg = _make_listener_config()
    custom_cfg["tls_config"]["verify_mode"] = "CERT_REQUIRED"
    custom_cfg["request_pairing"] = {
        "port": 7777,
        "path": "/custom/devicetoken",
        "headers": {"Content-Type": "application/json", "Content-Length": "28"},
        "payload": b'{"DeviceToken":"bytes_token"}',
    }
    acq_custom = GenericYamlTokenAcquirer(
        hass, "192.168.1.50", custom_cfg, cert_path="ac14k_m.pem"
    )
    reader3 = MockStreamReader([b"HTTP/1.1 200 OK\r\n\r\n"])
    writer3 = MockStreamWriter()
    with (
        patch.object(acq_custom, "_start_listener_server", new_callable=AsyncMock),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ) as mock_ssl,
        patch("asyncio.open_connection", return_value=(reader3, writer3)) as mock_open,
    ):
        res3 = await acq_custom.async_initiate_pairing()

    mock_ssl.assert_awaited_once_with(
        cert_path=expected_cert,
        ciphers="HIGH:!aNULL:!MD5:@SECLEVEL=0",
        verify_mode=ssl.CERT_REQUIRED,
    )
    mock_open.assert_awaited_once_with("192.168.1.50", 7777, ssl=mock_ssl_ctx)
    assert writer3.written_data == (
        b"POST /custom/devicetoken HTTP/1.1\r\n"
        b"Host: 192.168.1.100:8889\r\n"
        b"Content-Type: application/json\r\n"
        b"Content-Length: 28\r\n"
        b"\r\n"
        b'{"DeviceToken":"bytes_token"}'
    )
    assert res3 == {"ok": True, "config": "listener_started"}

    # 4. Exceptions during response read and writer.wait_closed() are suppressed
    acq_sup = GenericYamlTokenAcquirer(hass, "192.168.1.50", _make_listener_config())
    reader4 = AsyncMock()
    reader4.read.side_effect = TimeoutError("read timed out")
    writer4 = AsyncMock()
    writer4.close = MagicMock()
    writer4.wait_closed.side_effect = Exception("Intentional exception")
    with (
        patch.object(acq_sup, "_start_listener_server", new_callable=AsyncMock),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ),
        patch("asyncio.open_connection", return_value=(reader4, writer4)),
    ):
        res4 = await acq_sup.async_initiate_pairing()
    assert res4 == {"ok": True, "config": "listener_started"}
    writer4.close.assert_called_once()
    writer4.wait_closed.assert_awaited_once()

    # 5. Raw socket write/drain OSError raises CannotConnect and closes writer & acquirer
    acq_err = GenericYamlTokenAcquirer(hass, "192.168.1.50", _make_listener_config())
    writer_err = MockStreamWriter()
    drain_error = OSError("Raw socket write/drain failed")
    writer_err.drain = AsyncMock(side_effect=drain_error)  # type: ignore[method-assign]
    with (
        patch.object(acq_err, "_start_listener_server", new_callable=AsyncMock),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ),
        patch(
            "asyncio.open_connection", return_value=(MockStreamReader([]), writer_err)
        ),
        patch.object(acq_err, "async_close", new_callable=AsyncMock) as mock_close,
    ):
        with pytest.raises(CannotConnect) as exc_info:
            await acq_err.async_initiate_pairing()
    assert exc_info.value.__cause__ is drain_error
    assert (
        str(exc_info.value)
        == "Failed to connect to device via raw socket (192.168.1.50:8888): Raw socket write/drain failed"
    )
    mock_close.assert_awaited_once()
    assert writer_err.closed is True
    assert writer_err.wait_closed_called is True

    # 6. TimeoutError on custom port 7777 raises CannotConnect with custom port
    acq_to = GenericYamlTokenAcquirer(hass, "192.168.1.50", custom_cfg)
    timeout_err = TimeoutError("Connection timed out")
    with (
        patch.object(acq_to, "_start_listener_server", new_callable=AsyncMock),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ),
        patch("asyncio.open_connection", side_effect=timeout_err),
        patch.object(acq_to, "async_close", new_callable=AsyncMock) as mock_close,
    ):
        with pytest.raises(CannotConnect) as exc_info:
            await acq_to.async_initiate_pairing()
    assert exc_info.value.__cause__ is timeout_err
    assert (
        str(exc_info.value)
        == "Failed to connect to device via raw socket (192.168.1.50:7777): Connection timed out"
    )
    mock_close.assert_awaited_once()

    # 7. ConnectionError without request_pairing defaults to port 8888
    acq_conn = GenericYamlTokenAcquirer(
        hass, "192.168.1.50", {"mode": "listener", "listener": {"port": 8889}}
    )
    conn_err = ConnectionError("Connection refused by peer")
    with (
        patch.object(acq_conn, "_start_listener_server", new_callable=AsyncMock),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=mock_ssl_ctx,
        ),
        patch("asyncio.open_connection", side_effect=conn_err),
        patch.object(acq_conn, "async_close", new_callable=AsyncMock) as mock_close,
    ):
        with pytest.raises(CannotConnect) as exc_info:
            await acq_conn.async_initiate_pairing()
    assert exc_info.value.__cause__ is conn_err
    assert (
        str(exc_info.value)
        == "Failed to connect to device via raw socket (192.168.1.50:8888): Connection refused by peer"
    )
    mock_close.assert_awaited_once()


async def test_listener_wait_token() -> None:
    """Verify listener token waiting, timeout defaults/overrides, and missing token error."""
    hass = _make_hass()

    # 1. Custom timeout_seconds=120
    cfg_custom = _make_listener_config()
    cfg_custom["listener"]["timeout_seconds"] = 120
    acq1 = GenericYamlTokenAcquirer(hass, "192.168.1.50", cfg_custom, "ac14k_m.pem")
    acq1._received_token = "custom_timeout_token"
    acq1._token_received_event.set()
    with (
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
            return_value=_make_timeout_cm(),
        ) as mock_timeout,
        patch.object(acq1, "async_close", new_callable=AsyncMock) as mock_close,
    ):
        assert await acq1.async_wait_for_token() == "custom_timeout_token"
    mock_timeout.assert_called_once_with(120)
    mock_close.assert_awaited_once()

    # 2. Default timeout=60 when listener config is absent
    acq2 = GenericYamlTokenAcquirer(hass, "192.168.1.50", {"mode": "listener"})
    acq2._received_token = "token_from_defaults"
    acq2._token_received_event.set()
    with (
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
            return_value=_make_timeout_cm(),
        ) as mock_timeout,
        patch.object(acq2, "async_close", new_callable=AsyncMock) as mock_close,
    ):
        assert await acq2.async_wait_for_token() == "token_from_defaults"
    mock_timeout.assert_called_once_with(60)
    mock_close.assert_awaited_once()

    # 3. Event fires while _received_token is None -> raises TokenAcquisitionError and closes
    acq3 = GenericYamlTokenAcquirer(hass, "192.168.1.50", _make_listener_config())
    acq3._token_received_event.set()
    with (
        patch.object(acq3, "async_close", new_callable=AsyncMock) as mock_close,
        pytest.raises(TokenAcquisitionError, match="Token was not received"),
    ):
        await acq3.async_wait_for_token()
    mock_close.assert_awaited_once()


async def test_stream_connect_plain_tcp() -> None:
    """Verify plain TCP stream connection branches, defaults, and CannotConnect error handling."""
    hass = _make_hass()

    # 1. Explicit tls_config.enabled=False with custom port & buffer_size and exact timeouts
    cfg1 = _make_stream_config()
    cfg1["tls_config"] = {"enabled": False, "strategies": []}
    cfg1["request_pairing"] = {"port": 3310}
    cfg1["buffer_size"] = 2048
    acq1 = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg1)
    reader1 = AsyncMock()
    writer1 = AsyncMock()
    reader1.read.return_value = b"BannerData"
    with (
        patch("asyncio.open_connection", return_value=(reader1, writer1)) as mock_open,
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
            side_effect=asyncio.timeout,
        ) as mock_timeout,
    ):
        res1 = await acq1._connect_stream()
    assert res1 == {"plain_tcp": True}
    assert res1["plain_tcp"] is True
    mock_open.assert_awaited_once_with("192.168.1.100", 3310, ssl=None)
    assert acq1._reader is reader1
    assert acq1._writer is writer1
    reader1.read.assert_awaited_once_with(2048)
    assert mock_timeout.call_args_list == [call(15.0), call(1.0)]

    # 2. request_pairing.method == "tcp" even when tls_config.enabled=True
    cfg2 = _make_stream_config()
    cfg2["tls_config"] = {"enabled": True, "strategies": []}
    cfg2["request_pairing"] = {"method": "tcp", "port": 2878}
    acq2 = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg2)
    reader2 = AsyncMock()
    reader2.read.return_value = b""
    with patch(
        "asyncio.open_connection", return_value=(reader2, AsyncMock())
    ) as mock_open:
        res2 = await acq2._connect_stream()
    assert res2 == {"plain_tcp": True}
    mock_open.assert_awaited_once_with("192.168.1.100", 2878, ssl=None)

    # 3. Missing request_pairing and buffer_size fall back to port 2878 and 4096
    cfg3 = _make_stream_config()
    cfg3["tls_config"] = {"enabled": False}
    cfg3.pop("request_pairing", None)
    cfg3.pop("buffer_size", None)
    acq3 = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg3)
    reader3 = AsyncMock()
    reader3.read.return_value = b""
    with patch(
        "asyncio.open_connection", return_value=(reader3, AsyncMock())
    ) as mock_open:
        res3 = await acq3._connect_stream()
    assert res3 == {"plain_tcp": True}
    mock_open.assert_awaited_once_with("192.168.1.100", 2878, ssl=None)
    reader3.read.assert_awaited_once_with(4096)

    # 4. Connection failure closes existing stream state and raises CannotConnect
    cfg4 = _make_stream_config()
    cfg4["tls_config"] = {"enabled": False}
    cfg4["request_pairing"] = {"port": 2878}
    acq4 = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg4)
    stale_writer = AsyncMock()
    acq4._reader = AsyncMock()
    acq4._writer = stale_writer
    err = OSError("Network unreachable")
    with patch("asyncio.open_connection", side_effect=err):
        with pytest.raises(CannotConnect) as exc_info:
            await acq4._connect_stream()
    assert exc_info.value.__cause__ is err
    assert (
        str(exc_info.value)
        == "Failed to connect via plain TCP to 192.168.1.100:2878: Network unreachable"
    )
    stale_writer.close.assert_called_once()
    stale_writer.wait_closed.assert_awaited_once()
    assert acq4._reader is None
    assert acq4._writer is None


async def test_stream_connect_tls_strategies() -> None:
    """Verify TLS strategy iteration, cert handling, retry delays, and failure fallback."""
    hass = _make_hass()
    mock_ssl_ctx = MagicMock()

    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        # 1. __user_cert__ absolute cert_path and verify_mode propagation
        acq1 = GenericYamlTokenAcquirer(
            hass, "192.168.1.100", _make_stream_config(), cert_path="/my/cert.pem"
        )
        reader1 = AsyncMock()
        with (
            patch(
                "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
                return_value=mock_ssl_ctx,
            ) as mock_ssl,
            patch(
                "asyncio.open_connection", return_value=(reader1, AsyncMock())
            ) as mock_open,
        ):
            cfg_res1 = await acq1._connect_stream()
        assert mock_ssl.call_args_list[0].kwargs == {
            "cert_path": "/my/cert.pem",
            "ciphers": "HIGH:!DH:!aNULL:@SECLEVEL=0",
            "verify_mode": ssl.CERT_REQUIRED,
        }
        mock_open.assert_awaited_once_with("192.168.1.100", 2878, ssl=mock_ssl_ctx)
        assert cfg_res1 == {"cert": "/my/cert.pem", "verify_mode": ssl.CERT_REQUIRED}

        # 2. First strategy fails with SSLError -> closes stale writer, sleeps 0.01, succeeds on default_cert
        mock_sleep.reset_mock()
        acq2 = GenericYamlTokenAcquirer(
            hass, "192.168.1.100", _make_stream_config(), cert_path="/my/cert.pem"
        )
        stale_writer = AsyncMock()
        acq2._writer = stale_writer
        reader2 = AsyncMock()
        with (
            patch(
                "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
                side_effect=[ssl.SSLError("Mock SSL failure"), mock_ssl_ctx],
            ),
            patch(
                "asyncio.open_connection", return_value=(reader2, AsyncMock())
            ) as mock_open,
            patch(
                "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
                return_value=_make_timeout_cm(),
            ) as mock_timeout,
        ):
            cfg_res2 = await acq2._connect_stream()
        stale_writer.close.assert_called_once()
        mock_sleep.assert_awaited_once_with(0.01)
        mock_open.assert_awaited_once_with("192.168.1.100", 2878, ssl=mock_ssl_ctx)
        assert mock_timeout.call_args_list == [call(15.0), call(5.0)]
        reader2.read.assert_awaited_once_with(4096)
        assert cfg_res2 == {"cert": "ac14k_m.pem", "verify_mode": ssl.CERT_NONE}

        # 3. Missing reconnect_delay defaults to 1.5s and missing buffer_size defaults to 4096
        mock_sleep.reset_mock()
        cfg3 = _make_stream_config()
        cfg3.pop("reconnect_delay", None)
        cfg3.pop("buffer_size", None)
        acq3 = GenericYamlTokenAcquirer(
            hass, "192.168.1.100", cfg3, cert_path="/my/cert.pem"
        )
        reader3 = AsyncMock()
        with (
            patch(
                "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
                side_effect=[ssl.SSLError("Mock SSL failure"), mock_ssl_ctx],
            ),
            patch("asyncio.open_connection", return_value=(reader3, AsyncMock())),
            patch(
                "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
                return_value=_make_timeout_cm(),
            ),
        ):
            await acq3._connect_stream()
        mock_sleep.assert_awaited_once_with(1.5)
        reader3.read.assert_awaited_once_with(4096)

        # 4. Strategy without verify_mode defaults to ssl.CERT_NONE
        cfg4 = _make_stream_config()
        cfg4["tls_config"]["strategies"] = [{"cert": "/my/cert.pem"}]
        acq4 = GenericYamlTokenAcquirer(
            hass, "192.168.1.100", cfg4, cert_path="/my/cert.pem"
        )
        mock_ssl_mod = MagicMock()
        mock_ssl_mod.CERT_NONE = 99999
        with (
            patch("custom_components.climate_ip.token_acquirer_yaml.ssl", mock_ssl_mod),
            patch(
                "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
                return_value=mock_ssl_ctx,
            ) as mock_ssl,
            patch("asyncio.open_connection", return_value=(AsyncMock(), AsyncMock())),
            patch(
                "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
                return_value=_make_timeout_cm(),
            ),
        ):
            await acq4._connect_stream()
        assert mock_ssl.call_args_list[0].kwargs["verify_mode"] == 99999

        # 5. Relative __user_cert__ preserves original user_cert_path in returned config
        cfg5 = _make_stream_config()
        cfg5["tls_config"]["strategies"] = [
            {"cert": "__user_cert__", "verify_mode": "CERT_NONE"}
        ]
        acq5 = GenericYamlTokenAcquirer(
            hass, "192.168.1.100", cfg5, cert_path="relative_user.pem"
        )
        with (
            patch(
                "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
                return_value=mock_ssl_ctx,
            ),
            patch("asyncio.open_connection", return_value=(AsyncMock(), AsyncMock())),
            patch(
                "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
                return_value=_make_timeout_cm(),
            ),
        ):
            cfg_res5 = await acq5._connect_stream()
        assert cfg_res5 == {"cert": "relative_user.pem", "verify_mode": ssl.CERT_NONE}

        # 6. Missing user_cert_path skips __user_cert__ strategy cleanly
        acq6 = GenericYamlTokenAcquirer(
            hass, "192.168.1.100", _make_stream_config(), cert_path=None
        )
        with (
            patch(
                "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
                return_value=mock_ssl_ctx,
            ) as mock_ssl,
            patch("asyncio.open_connection", return_value=(AsyncMock(), AsyncMock())),
        ):
            cfg_res6 = await acq6._connect_stream()
        assert mock_ssl.call_count == 1
        assert cfg_res6 == {"cert": "ac14k_m.pem", "verify_mode": ssl.CERT_NONE}

        # 7. Missing ciphers, empty strategies, or FileNotFoundError raise CannotConnect
        cfg7 = _make_stream_config()
        cfg7["tls_config"]["strategies"] = [{"cert": "/my/cert.pem"}]
        cfg7["tls_config"].pop("ciphers", None)
        acq7 = GenericYamlTokenAcquirer(
            hass, "192.168.1.100", cfg7, cert_path="/my/cert.pem"
        )
        with pytest.raises(CannotConnect, match="All YAML TLS strategies failed"):
            await acq7._connect_stream()

        acq_empty = GenericYamlTokenAcquirer(
            hass,
            "192.168.1.100",
            {"mode": "stream", "request_pairing": {"port": 2878}},
        )
        with pytest.raises(CannotConnect, match="All YAML TLS strategies failed"):
            await acq_empty._connect_stream()

        mock_sleep.reset_mock()
        acq_fnf = GenericYamlTokenAcquirer(
            hass, "192.168.1.100", _make_stream_config(), cert_path=None
        )
        with (
            patch(
                "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
                side_effect=FileNotFoundError("missing cert"),
            ),
            pytest.raises(CannotConnect, match="All YAML TLS strategies failed"),
        ):
            await acq_fnf.async_initiate_pairing()
        mock_sleep.assert_awaited_once_with(0.01)


async def test_stream_initiate_pairing() -> None:
    """Verify stream pairing initiation, payload write, template matching, and error states."""
    hass = _make_hass()

    # 1. Missing reader/writer combinations fail fast
    acq_nc = GenericYamlTokenAcquirer(hass, "192.168.1.100", _make_stream_config())
    with patch.object(acq_nc, "_connect_stream", return_value={"cert": None}):
        for writer, reader in (
            (None, None),
            (AsyncMock(), None),
            (None, AsyncMock()),
        ):
            acq_nc._writer = writer
            acq_nc._reader = reader
            with pytest.raises(
                TokenAcquisitionError, match="Connection stream not established"
            ):
                await acq_nc.async_initiate_pairing()

    # 2. Custom buffer_size=1024, exact 15.0s timeout, and primary Ready match
    cfg2 = _make_stream_config()
    cfg2["buffer_size"] = 1024
    acq2 = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg2)
    reader2 = AsyncMock()
    reader2.read.return_value = b'<Response Type="GetToken" Status="Ready"/>'
    writer2 = AsyncMock()
    writer2.write = MagicMock()
    acq2._reader = reader2
    acq2._writer = writer2
    with (
        patch.object(
            acq2, "_connect_stream", return_value={"cert": None, "verify_mode": 0}
        ),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
            return_value=_make_timeout_cm(),
        ) as mock_timeout,
    ):
        res2 = await acq2.async_initiate_pairing()
    writer2.write.assert_called_once_with(b'<Request Type="GetToken" />\r\n')
    writer2.drain.assert_awaited_once()
    mock_timeout.assert_called_once_with(15.0)
    reader2.read.assert_awaited_once_with(1024)
    assert acq2._initial_stream_data == '<Response Type="GetToken" Status="Ready"/>'
    assert res2 == {"cert": None, "verify_mode": 0}

    # 3. Missing payload writes empty bytes
    cfg3 = _make_stream_config()
    cfg3["request_pairing"].pop("payload", None)
    acq3 = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg3)
    reader3 = AsyncMock()
    reader3.read.return_value = b'<Response Type="GetToken" Status="Ready"/>'
    writer3 = AsyncMock()
    writer3.write = MagicMock()
    acq3._reader = reader3
    acq3._writer = writer3
    with (
        patch.object(
            acq3, "_connect_stream", return_value={"cert": None, "verify_mode": 0}
        ),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
            return_value=_make_timeout_cm(),
        ),
    ):
        res3 = await acq3.async_initiate_pairing()
    writer3.write.assert_called_once_with(b"")
    assert res3 == {"cert": None, "verify_mode": 0}

    # 4. success_template.get defaults, explicit UTF-8 decode, and missing success_template
    cfg4 = _make_stream_config()
    mock_succ_cfg = MagicMock()
    mock_succ_cfg.get.side_effect = lambda k, _default: (
        'Status="Ready"' if k == "match" else ""
    )
    cfg4["request_pairing"]["success_template"] = mock_succ_cfg
    acq4 = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg4)
    mock_data = MagicMock(spec=bytes)
    mock_data.decode.return_value = '<Response Type="GetToken" Status="Ready"/>'
    reader4 = AsyncMock()
    reader4.read.return_value = mock_data
    acq4._reader = reader4
    acq4._writer = AsyncMock()
    with (
        patch.object(
            acq4, "_connect_stream", return_value={"cert": None, "verify_mode": 0}
        ),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
            return_value=_make_timeout_cm(),
        ),
    ):
        await acq4.async_initiate_pairing()
    mock_succ_cfg.get.assert_has_calls([call("match", ""), call("fallback_match", "")])
    mock_data.decode.assert_called_once_with("utf-8", errors="ignore")

    cfg5 = _make_stream_config()
    cfg5["request_pairing"].pop("success_template", None)
    acq5 = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg5)
    reader5 = AsyncMock()
    reader5.read.return_value = b'<Response Type="Any"/>'
    acq5._reader = reader5
    acq5._writer = AsyncMock()
    with (
        patch.object(
            acq5, "_connect_stream", return_value={"cert": None, "verify_mode": 0}
        ),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
            return_value=_make_timeout_cm(),
        ),
    ):
        assert await acq5.async_initiate_pairing() == {"cert": None, "verify_mode": 0}

    # 5. fallback_match succeeds when primary match fails
    cfg6 = _make_stream_config()
    cfg6["request_pairing"]["success_template"] = {
        "match": "PrimaryMatchRequired",
        "fallback_match": "SecondaryAccepted",
    }
    acq6 = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg6)
    reader6 = AsyncMock()
    reader6.read.return_value = b'<Response Type="GetToken" SecondaryAccepted="true"/>'
    acq6._reader = reader6
    acq6._writer = AsyncMock()
    with (
        patch.object(
            acq6, "_connect_stream", return_value={"cert": None, "verify_mode": 0}
        ),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
            return_value=_make_timeout_cm(),
        ),
    ):
        assert await acq6.async_initiate_pairing() == {"cert": None, "verify_mode": 0}

    # 6. Rejection and TimeoutError waiting for Ready
    acq7 = GenericYamlTokenAcquirer(hass, "192.168.1.100", _make_stream_config())
    reader7 = AsyncMock()
    reader7.read.return_value = b'<Response Type="GetToken" Status="Error"/>'
    acq7._reader = reader7
    acq7._writer = AsyncMock()
    with patch.object(acq7, "_connect_stream", return_value={"cert": None}):
        with pytest.raises(
            TokenAcquisitionError, match="Device did not accept pairing."
        ):
            await acq7.async_initiate_pairing()

    timeout_err = TimeoutError("ready timeout")
    reader7.read.side_effect = timeout_err
    with patch.object(acq7, "_connect_stream", return_value={"cert": None}):
        with pytest.raises(
            TokenAcquisitionError, match="Timeout waiting for 'Ready' response"
        ) as exc_info:
            await acq7.async_initiate_pairing()
    assert exc_info.value.__cause__ is timeout_err


async def test_stream_wait_token_and_end_to_end_dispatch() -> None:
    """Verify stream token waiting, error templates, end-to-end flow, and mode dispatch."""
    hass = _make_hass()

    # 1. Missing reader raises TokenAcquisitionError and invokes async_close
    acq1 = GenericYamlTokenAcquirer(hass, "192.168.1.100", _make_stream_config())
    stale_writer = AsyncMock()
    acq1._writer = stale_writer
    with pytest.raises(TokenAcquisitionError, match="Connection not established."):
        await acq1.async_wait_for_token()
    stale_writer.close.assert_called_once()
    assert acq1._writer is None

    # 2. _initial_stream_data match avoids read(); non-matching falls through to read()
    cfg2 = _make_stream_config()
    cfg2["extract_template"] = {"regex": r"DeviceToken:\s*([a-zA-Z0-9_-]+)"}
    acq2 = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg2)
    reader2 = AsyncMock()
    acq2._reader = reader2
    acq2._initial_stream_data = "Banner hello DeviceToken: SECRET_TOKEN_1234 trailing"
    assert await acq2.async_wait_for_token() == "SECRET_TOKEN_1234"
    reader2.read.assert_not_called()

    acq2b = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg2)
    reader2b = AsyncMock()
    reader2b.read.return_value = b"DeviceToken: FALLTHROUGH_TOKEN"
    acq2b._reader = reader2b
    acq2b._initial_stream_data = "Banner without token"
    assert await acq2b.async_wait_for_token() == "FALLTHROUGH_TOKEN"
    reader2b.read.assert_awaited_once_with(4096)

    # 3. Custom timeout=99, custom buffer=1024, and explicit UTF-8 decode
    cfg3 = _make_stream_config()
    cfg3["wait_token"] = {"timeout_seconds": 99}
    cfg3["buffer_size"] = 1024
    acq3 = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg3)
    reader3 = AsyncMock()
    reader3.read.return_value = (
        b'<Update Type="Authenticate" Status="Success" Token="custom_99_token"/>'
    )
    acq3._reader = reader3
    with patch(
        "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
        return_value=_make_timeout_cm(),
    ) as mock_timeout:
        assert await acq3.async_wait_for_token() == "custom_99_token"
    mock_timeout.assert_called_once_with(99)
    reader3.read.assert_awaited_once_with(1024)

    acq_utf8 = GenericYamlTokenAcquirer(hass, "192.168.1.100", _make_stream_config())
    mock_data = MagicMock(spec=bytes)
    mock_data.__len__.return_value = 50
    mock_data.decode.return_value = (
        '<Update Type="Authenticate" Status="Success" Token="utf8_stream_tok"/>'
    )
    reader_utf8 = AsyncMock()
    reader_utf8.read.return_value = mock_data
    acq_utf8._reader = reader_utf8
    with patch(
        "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
        return_value=_make_timeout_cm(),
    ):
        assert await acq_utf8.async_wait_for_token() == "utf8_stream_tok"
    mock_data.decode.assert_called_once_with("utf-8", errors="ignore")

    # 4. Minimal stream config defaults (timeout=45, buffer=4096), AuthTurnedOffError, regex failure, missing error_template
    acq_min = GenericYamlTokenAcquirer(
        hass,
        "192.168.1.100",
        {"mode": "stream", "error_template": {"match": "device response"}},
    )
    reader_min = AsyncMock()
    reader_min.read.return_value = b"Some device response"
    acq_min._reader = reader_min
    with (
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
            return_value=_make_timeout_cm(),
        ) as mock_timeout,
        pytest.raises(
            AuthTurnedOffError,
            match="Authentication failed: device is turned off or busy.",
        ),
    ):
        await acq_min.async_wait_for_token()
    mock_timeout.assert_called_once_with(45)
    reader_min.read.assert_awaited_once_with(4096)

    acq_min._reader = reader_min
    acq_min.auth_config["error_template"] = {"match": "NOT_PRESENT"}
    acq_min.auth_config["extract_template"] = {"regex": r"Token: (.*)"}
    with (
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
            return_value=_make_timeout_cm(),
        ),
        pytest.raises(
            TokenAcquisitionError, match="Regex failed to extract token from stream."
        ),
    ):
        await acq_min.async_wait_for_token()

    cfg_no_err = _make_stream_config()
    cfg_no_err.pop("error_template", None)
    cfg_no_err["extract_template"] = {"regex": r"Token: (\d+)"}
    acq_no_err = GenericYamlTokenAcquirer(hass, "192.168.1.100", cfg_no_err)
    reader_no_err = AsyncMock()
    reader_no_err.read.return_value = b"Some device response with Token: 12345"
    acq_no_err._reader = reader_no_err
    with patch(
        "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
        return_value=_make_timeout_cm(),
    ):
        assert await acq_no_err.async_wait_for_token() == "12345"

    # 5. TimeoutError and EOF b"" during stream read
    acq_to = GenericYamlTokenAcquirer(hass, "192.168.1.100", _make_stream_config())
    reader_to = AsyncMock()
    read_timeout_err = TimeoutError("wait timed out")
    reader_to.read.side_effect = read_timeout_err
    acq_to._reader = reader_to
    with pytest.raises(
        TokenAcquisitionError, match="Token not received within timeout window."
    ) as exc_info:
        await acq_to.async_wait_for_token()
    assert exc_info.value.__cause__ is read_timeout_err

    acq_eof = GenericYamlTokenAcquirer(hass, "192.168.1.100", _make_stream_config())
    reader_eof = AsyncMock()
    reader_eof.read.return_value = b""
    acq_eof._reader = reader_eof
    with pytest.raises(TokenAcquisitionError, match="Connection closed by device."):
        await acq_eof.async_wait_for_token()

    # 6. Full unpatched stream end-to-end acquisition (with asyncio.sleep mocked)
    acq_e2e = GenericYamlTokenAcquirer(hass, "192.168.1.100", _make_stream_config())
    reader_e2e = AsyncMock()
    reader_e2e.read.side_effect = [
        b'<Response Type="Initial" />',
        b'<Response Type="GetToken" Status="Ready"/>',
        b'<Update Type="Authenticate" Status="Success" Token="11112222-3333-4444-5555-666677778888"/>',
    ]
    writer_e2e = AsyncMock()
    writer_e2e.write = MagicMock()
    writer_e2e.close = MagicMock()
    with (
        patch("asyncio.sleep", new_callable=AsyncMock),
        patch("asyncio.open_connection", return_value=(reader_e2e, writer_e2e)),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.async_create_samsung_ssl_context",
            return_value=MagicMock(),
        ),
        patch(
            "custom_components.climate_ip.token_acquirer_yaml.asyncio.timeout",
            return_value=_make_timeout_cm(),
        ) as mock_timeout,
    ):
        e2e_cfg = await acq_e2e.async_initiate_pairing()
        writer_e2e.write.assert_called_once_with(b'<Request Type="GetToken" />\r\n')
        e2e_token = await acq_e2e.async_wait_for_token()

    assert e2e_cfg == {"cert": "ac14k_m.pem", "verify_mode": ssl.CERT_NONE}
    assert e2e_token == "11112222-3333-4444-5555-666677778888"
    assert mock_timeout.called
    assert reader_e2e.read.call_args_list == [call(4096), call(4096), call(4096)]
    writer_e2e.close.assert_called_once()
    writer_e2e.wait_closed.assert_awaited_once()
    assert acq_e2e._writer is None
    assert acq_e2e._reader is None

    # 7. Unsupported mode dispatch in both async_initiate_pairing and async_wait_for_token
    acq_bad = GenericYamlTokenAcquirer(hass, "192.168.1.50", {"mode": "invalid"})
    with pytest.raises(
        TokenAcquisitionError, match="Unsupported authentication mode: invalid"
    ):
        await acq_bad.async_initiate_pairing()

    with (
        patch.object(acq_bad, "async_close", new_callable=AsyncMock) as mock_close,
        pytest.raises(
            TokenAcquisitionError, match="Unsupported authentication mode: invalid"
        ),
    ):
        await acq_bad.async_wait_for_token()
    mock_close.assert_awaited_once()
