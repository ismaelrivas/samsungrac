# pylint: disable=protected-access,too-many-locals,line-too-long,too-many-statements,redefined-outer-name
"""Orthogonal unit tests for ConnectionIntesisBox in connection_intesisbox.py."""

import asyncio
from datetime import timedelta
import json
import logging
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest

from custom_components.climate_ip.connection_intesisbox import ConnectionIntesisBox
from custom_components.climate_ip.const import (
    DEVICE_TYPE_INTESISBOX,
    DEVICE_TYPE_TO_CONFIG_FILE,
)
from custom_components.climate_ip.exceptions import CannotConnect
from homeassistant.const import CONF_HOST, CONF_IP_ADDRESS, CONF_PORT

_LOGGER = logging.getLogger(__name__)
_TEST_SYNC_TIMEOUT = 5.0


async def _start_blocking_task(
    *, raise_on_cancel: Exception | None = None
) -> asyncio.Task[None]:
    """Start a background task guaranteed to be suspended on an Event wait."""
    started = asyncio.Event()
    blocker = asyncio.Event()

    async def _run() -> None:
        started.set()
        try:
            await blocker.wait()
        except asyncio.CancelledError:
            if raise_on_cancel is not None:
                raise raise_on_cancel from None
            raise

    task = asyncio.create_task(_run())
    await started.wait()
    return task


# ---------------------------------------------------------------------------
# 1. Initialization, Properties, YAML Configuration & Updated Clones
# ---------------------------------------------------------------------------
def test_intesisbox_init_properties_and_load_from_yaml() -> None:
    """Test ConnectionIntesisBox initialization, type matching, properties, and load_from_yaml."""
    assert ConnectionIntesisBox.match_type(DEVICE_TYPE_INTESISBOX) is True
    assert ConnectionIntesisBox.match_type("other_type") is False
    assert DEVICE_TYPE_TO_CONFIG_FILE[DEVICE_TYPE_INTESISBOX] == "intesisbox.yaml"

    sentinel_hass = MagicMock()
    sentinel_session = MagicMock()
    conn = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "192.168.1.50", CONF_PORT: 3310},
        logger=_LOGGER,
        hass=sentinel_hass,
        session=sentinel_session,
        ip_address="192.168.1.50",
    )
    assert conn._hass is sentinel_hass
    assert conn._session is sentinel_session
    assert conn._ip_address == "192.168.1.50"
    assert conn._host == "192.168.1.50"
    assert conn._port == 3310
    assert conn._keep_alive is True
    assert conn._closing is False
    assert conn._is_connected is False
    assert conn._is_ready.is_set() is False
    assert conn._ac_num == 1
    assert conn._command_timeout == 5.0
    assert conn._connect_timeout == 10.0
    assert conn._handshake_timeout == 3.0
    assert conn._limits_prefix == "_LIMITS_"
    assert conn._get_handshake_commands() == ["ID", "LIMITS:*", "STATUS,1", "GET,1:*"]

    assert conn.is_async_native is True
    assert conn.is_push_supported is True
    assert conn.is_available is False
    conn._is_connected = True
    assert conn.is_available is True
    conn._closing = True
    assert conn.is_available is False
    conn._is_connected = False
    conn._closing = False
    assert conn.log_prefix == "[IntesisBox 192.168.1.50:3310]"

    # Fallback priority: ip_address -> CONF_IP_ADDRESS -> CONF_HOST
    conn_ip = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "192.168.1.55", CONF_HOST: "192.168.1.60"},
        logger=_LOGGER,
    )
    assert conn_ip._host == "192.168.1.55"

    conn_host = ConnectionIntesisBox(
        config={CONF_HOST: "192.168.1.60"},
        logger=_LOGGER,
    )
    assert conn_host._host == "192.168.1.60"
    assert conn_host._port == 3310

    conn_custom_port = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "192.168.1.50", CONF_PORT: 3399},
        logger=_LOGGER,
    )
    assert conn_custom_port._port == 3399

    # load_from_yaml: falsy returns False, truthy node without "params" succeeds
    assert conn.load_from_yaml(None, None) is False
    assert conn.load_from_yaml({}, None) is False
    assert conn.load_from_yaml({"keep_alive": False}, None) is True
    assert conn._keep_alive is False

    # load_from_yaml: full custom configuration + keep_alive=False
    assert (
        conn.load_from_yaml(
            {
                "keep_alive": False,
                "params": {
                    "host": "192.168.1.55",
                    "port": 3311,
                    "ac_num": 2,
                    "command_timeout": 2.5,
                    "connect_timeout": 4.0,
                    "handshake_timeout": 1.5,
                    "limits_prefix": "_CUSTOM_LIMITS_",
                },
                "handshake_commands": [
                    "ID",
                    "",
                    "LIMITS:*",
                    "STATUS,{{ac_num}}",
                    "CUSTOM,{{ac_num}}",
                ],
                "loop_breakers": {"node": "FANSP", "threshold": 2},
            },
            None,
        )
        is True
    )
    assert conn._keep_alive is False
    assert conn._host == "192.168.1.55"
    assert conn._port == 3311
    assert conn._ac_num == 2
    assert conn._command_timeout == 2.5
    assert conn._connect_timeout == 4.0
    assert conn._handshake_timeout == 1.5
    assert conn._limits_prefix == "_CUSTOM_LIMITS_"
    assert conn._get_handshake_commands() == [
        "ID",
        "LIMITS:*",
        "STATUS,2",
        "CUSTOM,2",
    ]
    assert conn._loop_breakers == [{"node": "FANSP", "threshold": 2}]

    # load_from_yaml: invalid numeric values, placeholder host, single-string handshake, loop_breaker list
    assert (
        conn.load_from_yaml(
            {
                "keep_alive": True,
                "params": {
                    "port": "invalid",
                    "ac_num": "invalid",
                    "command_timeout": "invalid",
                    "connect_timeout": "invalid",
                    "handshake_timeout": "invalid",
                    "host": "__CLIMATE_IP_HOST__",
                },
                "handshake_commands": "STATUS,{{ac_num}}",
                "loop_breaker": [{"bad_value": "STOP"}, "not_a_dict"],
            },
            None,
        )
        is True
    )
    assert conn._keep_alive is True
    assert conn._host == "192.168.1.55"
    assert conn._port == 3311
    assert conn._ac_num == 2
    assert conn._command_timeout == 2.5
    assert conn._connect_timeout == 4.0
    assert conn._handshake_timeout == 1.5
    assert conn._handshake_commands == ["STATUS,2"]
    assert conn._loop_breakers == [{"bad_value": "STOP"}]

    # load_from_yaml: None numeric values + non-list/dict loop_breakers resets to []
    assert (
        conn.load_from_yaml(
            {
                "params": {
                    "port": None,
                    "ac_num": None,
                    "command_timeout": None,
                    "connect_timeout": None,
                    "handshake_timeout": None,
                },
                "loop_breakers": "invalid",
            },
            None,
        )
        is True
    )
    assert conn._port == 3311
    assert conn._loop_breakers == []

    # Synchronous execute is unsupported
    with pytest.raises(NotImplementedError):
        conn.execute("dummy", "val", {})


def test_intesisbox_create_updated() -> None:
    """Test ConnectionIntesisBox.create_updated reuses self or clones with propagated state."""
    sentinel_hass = MagicMock()
    sentinel_session = MagicMock()
    sentinel_controller = MagicMock()
    conn = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1"},
        logger=_LOGGER,
        hass=sentinel_hass,
        session=sentinel_session,
    )
    conn.set_controller_ref(sentinel_controller)
    conn.load_from_yaml(
        {
            "params": {
                "ac_num": 2,
                "command_timeout": 2.5,
                "connect_timeout": 4.0,
                "handshake_timeout": 1.5,
                "limits_prefix": "_CUSTOM_LIMITS_",
            },
            "handshake_commands": ["ID", "STATUS,{{ac_num}}"],
            "loop_breakers": [{"node": "FANSP"}],
        },
        None,
    )

    # Empty, None, invalid, or unchanged params return exact same instance
    assert conn.create_updated(None) is conn
    assert conn.create_updated({}) is conn
    assert conn.create_updated({"value": "DRY"}) is conn
    assert conn.create_updated({"params": {}}) is conn
    assert conn.create_updated({"params": "invalid_params"}) is conn
    assert conn.create_updated({"params": {"host": "127.0.0.1", "port": 3310}}) is conn

    # Port change creates updated clone preserving all metadata & controller ref
    new_conn = conn.create_updated({"params": {"port": 3312}})
    assert new_conn is not conn
    assert new_conn._host == "127.0.0.1"
    assert new_conn._ip_address == "127.0.0.1"
    assert new_conn._port == 3312
    assert new_conn._hass is sentinel_hass
    assert new_conn._session is sentinel_session
    assert new_conn._controller is sentinel_controller
    assert new_conn._ac_num == 2
    assert new_conn._command_timeout == 2.5
    assert new_conn._connect_timeout == 4.0
    assert new_conn._handshake_timeout == 1.5
    assert new_conn._limits_prefix == "_CUSTOM_LIMITS_"
    assert new_conn._get_handshake_commands() == ["ID", "STATUS,2"]
    assert new_conn._loop_breakers == []

    # Host change creates updated clone and applies loop_breakers from yaml_node
    new_host_conn = conn.create_updated(
        {"params": {"host": "10.0.0.99"}, "loop_breakers": [{"node": "MODE"}]}
    )
    assert new_host_conn is not conn
    assert new_host_conn._host == "10.0.0.99"
    assert new_host_conn._ip_address == "10.0.0.99"
    assert new_host_conn._port == 3310
    assert new_host_conn._controller is sentinel_controller
    assert new_host_conn._loop_breakers == [{"node": "MODE"}]


def test_intesisbox_callbacks_and_linking() -> None:
    """Test set_update_callback and _ensure_callback_linked fallback and preservation."""
    conn = ConnectionIntesisBox(config={CONF_IP_ADDRESS: "127.0.0.1"}, logger=_LOGGER)

    # 1. Callable controller callback linked when None passed
    mock_controller = MagicMock()
    controller_cb = AsyncMock()
    mock_controller.on_push_update_callback = controller_cb
    conn.set_controller_ref(mock_controller)

    conn.set_update_callback(None)
    assert conn._update_callback is controller_cb

    # 2. Explicit user callback preserved
    user_cb = AsyncMock()
    conn.set_update_callback(user_cb)
    assert conn._update_callback is user_cb

    # 3. Non-callable controller callback stays None
    mock_controller2 = MagicMock()
    mock_controller2.on_push_update_callback = "not_a_callable"
    conn2 = ConnectionIntesisBox(config={CONF_IP_ADDRESS: "127.0.0.1"}, logger=_LOGGER)
    conn2.set_controller_ref(mock_controller2)
    conn2.set_update_callback(None)
    assert conn2._update_callback is None

    # 4. _ensure_callback_linked links only when _update_callback is None
    conn3 = ConnectionIntesisBox(config={CONF_IP_ADDRESS: "127.0.0.1"}, logger=_LOGGER)
    cb1 = MagicMock()
    cb2 = MagicMock()
    mock_ctrl3 = MagicMock()
    mock_ctrl3.on_push_update_callback = cb1
    conn3._controller = mock_ctrl3
    conn3._ensure_callback_linked()
    assert conn3._update_callback is cb1

    mock_ctrl3.on_push_update_callback = cb2
    conn3._ensure_callback_linked()
    assert conn3._update_callback is cb1


# ---------------------------------------------------------------------------
# 2. Probing, Connection Lifecycle & Socket Resource Management
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_intesisbox_async_probe() -> None:
    """Test async_probe across MAC formats, custom port, non-ASCII bytes, and failures."""
    mock_reader = AsyncMock()
    mock_writer = MagicMock()
    mock_writer.drain = AsyncMock()
    mock_writer.close = MagicMock()
    mock_writer.wait_closed = AsyncMock()

    # 1. 12-char uppercase hex
    mock_reader.read = AsyncMock(
        return_value=b"ID:IS-IR-WIFI-1,AABBCCDDEEFF,192.168.1.50,ASCII,v1.0.0\r\n"
    )
    with patch(
        "asyncio.open_connection", return_value=(mock_reader, mock_writer)
    ) as mock_open:
        mac = await ConnectionIntesisBox.async_probe("192.168.1.50")
        assert mac == "aabbccddeeff"
        mock_open.assert_called_once_with("192.168.1.50", 3310)
        mock_writer.write.assert_called_once_with(b"ID\r\n")
        mock_writer.drain.assert_awaited_once()
        mock_reader.read.assert_awaited_once_with(1024)
        mock_writer.close.assert_called_once()
        mock_writer.wait_closed.assert_awaited_once()

    # 2. Colon-separated MAC + custom port + non-ASCII bytes ignored cleanly
    mock_reader.read = AsyncMock(
        return_value=b"ID:IS-IR-WIFI-1,AA:BB:CC:DD:EE:FF,192.168.1.50,\xc3\x84\r\n"
    )
    with patch(
        "asyncio.open_connection", return_value=(mock_reader, mock_writer)
    ) as mock_open:
        mac_colon = await ConnectionIntesisBox.async_probe(
            "192.168.1.50", port=3311, probe_timeout=2.0
        )
        assert mac_colon == "aabbccddeeff"
        mock_open.assert_called_once_with("192.168.1.50", 3311)

    # 3. Hyphen-separated MAC
    mock_reader.read = AsyncMock(
        return_value=b"ID:IS-IR-WIFI-1,AA-BB-CC-DD-EE-FF,192.168.1.50\r\n"
    )
    with patch("asyncio.open_connection", return_value=(mock_reader, mock_writer)):
        mac_hyphen = await ConnectionIntesisBox.async_probe("192.168.1.50")
        assert mac_hyphen == "aabbccddeeff"

    # 4. Non-matching ID response and non-ID response return None
    mock_reader.read = AsyncMock(return_value=b"ID:INVALID_RESPONSE\r\n")
    with patch("asyncio.open_connection", return_value=(mock_reader, mock_writer)):
        assert await ConnectionIntesisBox.async_probe("192.168.1.50") is None

    mock_reader.read = AsyncMock(return_value=b"ERR\r\n")
    with patch("asyncio.open_connection", return_value=(mock_reader, mock_writer)):
        assert await ConnectionIntesisBox.async_probe("192.168.1.50") is None

    # 5. Connection failure (OSError) and timeout (TimeoutError) raise CannotConnect
    with patch("asyncio.open_connection", side_effect=OSError("Network unreachable")):
        with pytest.raises(
            CannotConnect, match="Could not connect to IntesisBox at 192.168.1.50:3310"
        ):
            await ConnectionIntesisBox.async_probe("192.168.1.50")

    mock_reader.read = AsyncMock(side_effect=TimeoutError("Probe read timeout"))
    with patch("asyncio.open_connection", return_value=(mock_reader, mock_writer)):
        with pytest.raises(CannotConnect, match="Could not connect to IntesisBox"):
            await ConnectionIntesisBox.async_probe("192.168.1.50")


@pytest.mark.asyncio
async def test_intesisbox_async_connect_lifecycle_and_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test async_connect early return, reconnect, handshake writes, timeout, and errors."""
    conn = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )
    conn._connect_timeout = 1.0
    conn._handshake_timeout = 0.05

    # 1. Early return when already connected and writer is not closing
    conn._is_connected = True
    conn._writer = MagicMock()
    conn._writer.is_closing.return_value = False
    with patch("asyncio.open_connection") as mock_open:
        await conn.async_connect()
        mock_open.assert_not_called()

    # 2. Reconnect when writer.is_closing() is True with unpatched _send_raw
    conn._writer.is_closing.return_value = True
    lines = [
        b"ID:TEST,112233445566,127.0.0.1\r\n",
        b"LIMITS:FANSP,[1,2]\r\n",
        b"STATUS,1:ONOFF,OFF\r\n",
    ]

    async def mock_readline() -> bytes:
        if lines:
            return lines.pop(0)
        await asyncio.Event().wait()
        return b""

    mock_reader = AsyncMock()
    mock_reader.readline = AsyncMock(side_effect=mock_readline)
    mock_writer = MagicMock()
    mock_writer.is_closing.return_value = False
    mock_writer.drain = AsyncMock()
    mock_writer.write = MagicMock()
    mock_writer.close = MagicMock()
    mock_writer.wait_closed = AsyncMock()

    with patch(
        "asyncio.open_connection", return_value=(mock_reader, mock_writer)
    ) as mock_open:
        await conn.async_connect()
        mock_open.assert_called_once_with("127.0.0.1", 3310)
        assert conn._closing is False
        assert conn._is_connected is True
        assert conn.is_available is True
        assert conn._reader_task is not None
        assert conn._device_status.get("ONOFF") == "OFF"
        assert conn._limits.get("FANSP") == "[1,2]"
        written_payloads = [c.args[0] for c in mock_writer.write.call_args_list]
        assert written_payloads == [
            b"ID\r\n",
            b"LIMITS:*\r\n",
            b"STATUS,1\r\n",
            b"GET,1:*\r\n",
        ]
        assert mock_writer.drain.await_count == 4

    await conn.close()
    assert conn.is_available is False

    # 3. Handshake send failure logs warning and continues
    conn_hs_err = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )
    conn_hs_err._connect_timeout = 1.0
    conn_hs_err._handshake_timeout = 0.005

    async def broken_send(payload: str) -> None:
        raise OSError("Handshake network error")

    conn_hs_err._send_raw = broken_send  # type: ignore[method-assign]
    mock_reader_eof = AsyncMock()
    mock_reader_eof.readline = AsyncMock(return_value=b"")
    with (
        patch("asyncio.open_connection", return_value=(mock_reader_eof, mock_writer)),
        caplog.at_level(logging.WARNING),
    ):
        await conn_hs_err.async_connect()
        assert "Initial handshake send failed" in caplog.text
    await conn_hs_err.close()

    # 4. Handshake wait timeout logs debug message
    conn_timeout = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )
    conn_timeout._connect_timeout = 1.0
    conn_timeout._handshake_timeout = 0.005

    async def hanging_read() -> bytes:
        await asyncio.Event().wait()
        return b""

    mock_reader_hang = AsyncMock()
    mock_reader_hang.readline = AsyncMock(side_effect=hanging_read)
    with (
        patch("asyncio.open_connection", return_value=(mock_reader_hang, mock_writer)),
        caplog.at_level(logging.DEBUG),
    ):
        await conn_timeout.async_connect()
        assert "Handshake wait timed out" in caplog.text
    await conn_timeout.close()

    # 5. Open connection OSError resets _is_connected and raises CannotConnect
    conn_fail = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )
    with patch("asyncio.open_connection", side_effect=OSError("Refused")):
        with pytest.raises(
            CannotConnect, match="Failed to connect to IntesisBox at 127.0.0.1:3310"
        ):
            await conn_fail.async_connect()
        assert conn_fail._is_connected is False

    # 6. Missing host raises CannotConnect
    conn_no_host = ConnectionIntesisBox(config={}, logger=_LOGGER)
    with pytest.raises(CannotConnect, match="Host IP address is not specified"):
        await conn_no_host.async_connect()


@pytest.mark.asyncio
async def test_intesisbox_send_raw_stop_listening_and_close() -> None:
    """Test _send_raw guards/encoding, stop_listening task cancellation, and close cleanup."""
    conn = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )

    # 1. _send_raw raises when writer is None or closing
    conn._writer = None
    with pytest.raises(CannotConnect, match="IntesisBox socket is not connected"):
        await conn._send_raw("TEST\r\n")

    mock_closing_writer = MagicMock()
    mock_closing_writer.is_closing.return_value = True
    conn._writer = mock_closing_writer
    with pytest.raises(CannotConnect, match="IntesisBox socket is not connected"):
        await conn._send_raw("TEST\r\n")

    # 2. _send_raw encodes ASCII ignoring non-ASCII and drains
    mock_writer = MagicMock()
    mock_writer.is_closing.return_value = False
    mock_writer.drain = AsyncMock()
    mock_writer.write = MagicMock()
    mock_writer.close = MagicMock()
    mock_writer.wait_closed = AsyncMock()
    conn._writer = mock_writer
    await conn._send_raw("TEST\u0100\r\n")
    mock_writer.write.assert_called_once_with(b"TEST\r\n")
    mock_writer.drain.assert_awaited_once()

    # 3. stop_listening: None task, CancelledError suppression, and RuntimeError suppression
    conn._closing = False
    conn._reader_task = None
    await conn.stop_listening()
    assert conn._closing is True

    task_cancel = await _start_blocking_task()
    conn._reader_task = task_cancel
    await conn.stop_listening()
    assert task_cancel.cancelled() is True
    assert conn._reader_task is None

    task_exc = await _start_blocking_task(
        raise_on_cancel=RuntimeError("Cleanup failure on cancel")
    )
    conn._reader_task = task_exc
    await conn.stop_listening()
    assert task_exc.done() is True
    assert isinstance(task_exc.exception(), RuntimeError)
    assert conn._reader_task is None

    # 4. close resets state and suppresses wait_closed errors
    conn._is_connected = True
    conn._is_ready.set()
    conn._reader = AsyncMock()
    conn._writer = mock_writer
    await conn.close()
    mock_writer.close.assert_called_once()
    mock_writer.wait_closed.assert_awaited_once()
    assert conn._is_connected is False
    assert conn._is_ready.is_set() is False
    assert conn._writer is None
    assert conn._reader is None

    err_writer = MagicMock()
    err_writer.close = MagicMock()
    err_writer.wait_closed = AsyncMock(side_effect=OSError("close error"))
    conn._writer = err_writer
    conn._is_connected = True
    await conn.close()
    assert conn._writer is None
    assert conn._is_connected is False


@pytest.mark.asyncio
async def test_intesisbox_reader_loop(caplog: pytest.LogCaptureFixture) -> None:
    """Test _reader_loop closing guard, ASCII decode, EOF, cancellation, and error handling."""
    conn = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )

    # 1. Immediate exit when _closing=True
    conn._closing = True
    mock_reader = AsyncMock()
    conn._reader = mock_reader
    await conn._reader_loop()
    mock_reader.readline.assert_not_called()

    # 2. ASCII decode with errors='ignore', whitespace skipping, and EOF warning
    conn._closing = False
    conn._is_connected = True
    mock_reader = AsyncMock()
    mock_reader.readline = AsyncMock(
        side_effect=[b"CHN,1:FANSP,\xc3\x84VALID\r\n", b"   \r\n", b""]
    )
    conn._reader = mock_reader
    processed: list[str] = []
    conn._process_incoming_line = MagicMock(side_effect=processed.append)  # type: ignore[method-assign]

    with caplog.at_level(logging.WARNING):
        await conn._reader_loop()
        assert processed == ["CHN,1:FANSP,VALID"]
        assert "Remote closed TCP connection (EOF)" in caplog.text
        assert conn._is_connected is False

    # 3. Unexpected exception while not closing logs error
    conn2 = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )
    mock_reader2 = AsyncMock()
    mock_reader2.readline.side_effect = ConnectionResetError("Connection lost abruptly")
    conn2._reader = mock_reader2
    conn2._closing = False
    conn2._is_connected = True

    with caplog.at_level(logging.ERROR):
        await conn2._reader_loop()
        assert "Unexpected error in reader loop" in caplog.text
        assert conn2._is_connected is False

    # 4. CancelledError exits cleanly
    conn3 = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )
    mock_reader3 = AsyncMock()
    mock_reader3.readline.side_effect = asyncio.CancelledError()
    conn3._reader = mock_reader3
    conn3._is_connected = True
    await conn3._reader_loop()
    assert conn3._is_connected is False


# ---------------------------------------------------------------------------
# 3. Protocol Line Parsing & Async Command Execution
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_intesisbox_process_incoming_line_protocol_and_callbacks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test _process_incoming_line for ACK/ERR, ID, LIMITS, state lines, and callback dispatch."""
    conn = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1"},
        logger=_LOGGER,
    )
    conn._limits_prefix = "_CUSTOM_LIMITS_"
    mock_cb = AsyncMock()
    conn.set_update_callback(mock_cb)
    loop = asyncio.get_running_loop()

    # 1. ACK / ERR with active future, done future, and None _pending_ack + RX debug log
    conn._pending_ack = loop.create_future()
    with caplog.at_level(logging.DEBUG):
        conn._process_incoming_line("ACK")
        assert "RX: 'ACK'" in caplog.text
    assert conn._pending_ack.done() and conn._pending_ack.result() is True
    conn._process_incoming_line("ACK")  # already done -> no-op

    conn._pending_ack = loop.create_future()
    conn._process_incoming_line("ERR")
    assert conn._pending_ack.done() and conn._pending_ack.result() is False
    conn._process_incoming_line("ERR")  # already done -> no-op

    conn._pending_ack = None
    conn._process_incoming_line("ACK")
    conn._process_incoming_line("ERR")
    assert conn._pending_ack is None

    # 2. ID line
    conn._process_incoming_line("ID:IS-IR-WMP-1,001DC9A2C911,192.168.1.50,1.9,-65")
    assert conn._device_info_raw == "IS-IR-WMP-1,001DC9A2C911,192.168.1.50,1.9,-65"

    # 3. LIMITS lines (valid, extra colon, and malformed without ':' or ',')
    conn._process_incoming_line("LIMITS")
    conn._process_incoming_line("LIMITS:FANSP")
    assert conn._limits == {}
    assert mock_cb.call_count == 0

    conn._process_incoming_line("LIMITS:FANSP,[AUTO,1:2,3]")
    assert conn._limits.get("FANSP") == "[AUTO,1:2,3]"
    assert conn._device_status.get("_CUSTOM_LIMITS_FANSP") == "[AUTO,1:2,3]"

    conn._process_incoming_line("LIMITS,1:MODE,[AUTO,HEAT,COOL]")
    assert conn._limits.get("MODE") == "[AUTO,HEAT,COOL]"

    # 4. State updates (STATUS, CHN, <ac>:<uid>,<val>, semicolon-delimited, extra ':'/',', no ':')
    conn._process_incoming_line(
        "STATUS,1:ONOFF,ON;MODE,DRY;FANSP,AUTO;VANEUD,AUTO;VANELR,AUTO;"
        "SETPTEMP,260;AMBTEMP,280;ERRSTATUS,OK;ERRCODE,0"
    )
    assert conn._device_status["ONOFF"] == "ON"
    assert conn._device_status["MODE"] == "DRY"
    assert conn._device_status["SETPTEMP"] == "260"
    assert conn._device_status["AMBTEMP"] == "280"
    assert conn._device_status["ERRCODE"] == "0"

    conn._process_incoming_line("CHN,1:SETPTEMP,220")
    assert conn._device_status["SETPTEMP"] == "220"

    conn._process_incoming_line("1:AMBTEMP,235")
    assert conn._device_status["AMBTEMP"] == "235"

    conn._process_incoming_line("STATUS,1:EXTRA:COLON,VAL")
    assert conn._device_status["EXTRA:COLON"] == "VAL"

    conn._process_incoming_line("1:DATA,VAL1,VAL2")
    assert conn._device_status["DATA"] == "VAL1,VAL2"

    callbacks_done = asyncio.Event()

    async def _count_cb(_data: dict[str, Any]) -> None:
        if mock_cb.await_count >= 6:
            callbacks_done.set()

    mock_cb.side_effect = _count_cb
    conn._process_incoming_line("RAW_NODE,RAW_VAL")
    assert conn._device_status["RAW_NODE"] == "RAW_VAL"

    await asyncio.wait_for(callbacks_done.wait(), timeout=_TEST_SYNC_TIMEOUT)
    assert mock_cb.await_count >= 6

    # 5. Custom __await__ awaitable scheduled via hass.async_create_task for both LIMITS and state
    class CustomAwaitable:
        def __await__(self):
            async def _dummy() -> None:
                return None

            return _dummy().__await__()

    mock_hass = MagicMock()
    conn._hass = mock_hass
    custom_state_awaitable = CustomAwaitable()
    conn.set_update_callback(lambda data: custom_state_awaitable)
    conn._process_incoming_line("1:ONOFF,OFF")
    mock_hass.async_create_task.assert_called_with(custom_state_awaitable)

    custom_limits_awaitable = CustomAwaitable()
    conn.set_update_callback(lambda data: custom_limits_awaitable)
    conn._process_incoming_line("LIMITS:MODE,[AUTO,COOL]")
    mock_hass.async_create_task.assert_called_with(custom_limits_awaitable)

    # 6. Truthy _hass lacking async_create_task falls back to asyncio.create_task
    coro_executed = asyncio.Event()

    async def real_coro() -> None:
        coro_executed.set()

    conn._hass = object()  # type: ignore[assignment]
    conn.set_update_callback(lambda data: real_coro())
    conn._process_incoming_line("1:ONOFF,ON")
    await asyncio.wait_for(coro_executed.wait(), timeout=_TEST_SYNC_TIMEOUT)
    assert coro_executed.is_set()

    # 7. Callback exception is caught and logged
    def broken_callback(data: dict[str, Any]) -> None:
        raise RuntimeError("Callback explosion")

    conn.set_update_callback(broken_callback)
    with caplog.at_level(logging.ERROR):
        conn._process_incoming_line("1:ONOFF,OFF")
        assert "Failed dispatching push update" in caplog.text


@pytest.mark.asyncio
async def test_intesisbox_async_execute() -> None:
    """Test async_execute across polling, empty data, ACK writes, ERR rejection, and ACK timeout."""
    conn = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )
    conn._is_connected = True
    conn._writer = MagicMock()
    conn._writer.is_closing.return_value = False
    conn._command_timeout = 0.02
    conn._device_status = {"ONOFF": "ON"}

    # Callback auto-linking during async_execute
    mock_ctrl = MagicMock()
    ctrl_cb = MagicMock()
    mock_ctrl.on_push_update_callback = ctrl_cb
    conn.set_controller_ref(mock_ctrl)

    # 1. Empty/None data returns cached status and links controller callback
    resp1, _ = await conn.async_execute(None, None, data=None, headers=None)
    assert json.loads(resp1 or "{}") == {"ONOFF": "ON"}
    assert conn._update_callback is ctrl_cb

    resp2, _ = await conn.async_execute(None, None, data="", headers=None)
    assert json.loads(resp2 or "{}") == {"ONOFF": "ON"}

    # 2. Polling: explicit command, None default, non-string default, and _send_raw error
    sent_cmds: list[str] = []

    async def poll_send(payload: str) -> None:
        sent_cmds.append(payload)

    conn._send_raw = poll_send  # type: ignore[method-assign]
    conn._ac_num = 2
    await conn.async_execute(None, None, data="STATUS,2", headers=None, _is_poll=True)
    assert sent_cmds[-1] == "STATUS,2\r\n"

    await conn.async_execute(None, None, data=None, headers=None, _is_poll=True)
    assert sent_cmds[-1] == "STATUS,2\r\n"

    conn._ac_num = 1
    res_non_str, _ = await conn.async_execute(
        None,
        None,
        data=123,  # type: ignore[arg-type]
        headers=None,
        _is_poll=True,
    )
    assert sent_cmds[-1] == "STATUS,1\r\n"
    assert json.loads(res_non_str or "{}") == {"ONOFF": "ON"}

    err_poll = OSError("Poll send failed")

    async def failing_send(payload: str) -> None:
        raise err_poll

    conn._send_raw = failing_send  # type: ignore[method-assign]
    with patch.object(conn.logger, "debug") as mock_debug:
        resp_poll, _ = await conn.async_execute(
            None, None, data=None, headers=None, _is_poll=True
        )
        mock_debug.assert_called_once_with(
            "%s Poll status query error: %s", conn.log_prefix, err_poll
        )
    assert json.loads(resp_poll or "{}") == {"ONOFF": "ON"}

    # 3. Multi-line command execution with ACK, TX debug logs, and cache update
    sent_cmds.clear()

    async def ack_send(payload: str) -> None:
        sent_cmds.append(payload)
        if conn._pending_ack and not conn._pending_ack.done():
            conn._pending_ack.set_result(True)

    conn._send_raw = ack_send  # type: ignore[method-assign]
    cmd_data = "\n\nSET,1:FANSP,AUTO\nSET,1:MODE,COOL\nSET,1:SUB:NODE,VAL1,VAL2\n\n"
    with patch.object(conn.logger, "debug") as mock_tx_debug:
        resp_ack, _ = await conn.async_execute(None, None, data=cmd_data, headers=None)
        mock_tx_debug.assert_any_call(
            "%s TX: '%s'", conn.log_prefix, "SET,1:FANSP,AUTO"
        )
        mock_tx_debug.assert_any_call(
            "%s TX: '%s'", conn.log_prefix, "SET,1:SUB:NODE,VAL1,VAL2"
        )
    assert sent_cmds == [
        "SET,1:FANSP,AUTO\r\n",
        "SET,1:MODE,COOL\r\n",
        "SET,1:SUB:NODE,VAL1,VAL2\r\n",
    ]
    status = json.loads(resp_ack or "{}")
    assert status.get("FANSP") == "AUTO"
    assert status.get("MODE") == "COOL"
    assert status.get("SUB:NODE") == "VAL1,VAL2"
    assert conn._pending_ack is None

    # 4. Command rejected with ERR raises CannotConnect and clears _pending_ack
    async def err_send(payload: str) -> None:
        if conn._pending_ack and not conn._pending_ack.done():
            conn._pending_ack.set_result(False)

    conn._send_raw = err_send  # type: ignore[method-assign]
    with pytest.raises(CannotConnect, match="rejected with ERR"):
        await conn.async_execute(None, None, data="SET,1:SETPTEMP,999", headers=None)
    assert conn._pending_ack is None

    # 5. Timeout waiting for ACK raises CannotConnect and clears _pending_ack
    async def hanging_cmd(payload: str) -> None:
        pass

    conn._send_raw = hanging_cmd  # type: ignore[method-assign]
    with pytest.raises(CannotConnect, match="Timed out waiting for ACK"):
        await conn.async_execute(None, None, data="SET,1:SETPTEMP,220", headers=None)
    assert conn._pending_ack is None


# ---------------------------------------------------------------------------
# 4. Loop Breaker Oscillation Detection & Action Execution
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_intesisbox_loop_breaker_oscillation_evaluation(
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test _check_loop_breakers and _evaluate_oscillation_rule boundaries and selection logic."""
    conn = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )
    spy_loop_break = AsyncMock()
    conn._async_execute_loop_break = spy_loop_break  # type: ignore[method-assign]

    # 1. _check_loop_breakers supports 'state_node' and ignores non-matching nodes
    conn._loop_breakers = [
        {
            "state_node": "FANSP",
            "fallback_value": "CUSTOM_STOP",
            "threshold": 2,
            "window_seconds": 1.5,
            "prune_values": ["CUSTOM_PRUNE"],
        }
    ]
    conn._check_loop_breakers("OTHER", "1")
    assert "OTHER" not in conn._node_history
    conn._check_loop_breakers("FANSP", "CUSTOM_PRUNE")
    conn._check_loop_breakers("FANSP", "CUSTOM_STOP")
    conn._check_loop_breakers("FANSP", "CUSTOM_PRUNE")
    spy_loop_break.assert_called_once_with(
        "FANSP", "CUSTOM_PRUNE", "CUSTOM_STOP", conn._loop_breakers[0]
    )

    # 2. Rule defaults: fallback_value="AUTO", threshold=3, window_seconds=3.0
    spy_loop_break.reset_mock()
    conn._node_history.clear()
    rule_no_fb = {"threshold": 3, "window_seconds": 3.0, "prune_values": []}
    for val in ["MANUAL", "AUTO", "MANUAL"]:
        conn._evaluate_oscillation_rule("FANSP", val, rule_no_fb)
    assert not spy_loop_break.called
    conn._evaluate_oscillation_rule("FANSP", "AUTO", rule_no_fb)
    spy_loop_break.assert_called_with("FANSP", "MANUAL", "AUTO", rule_no_fb)

    spy_loop_break.reset_mock()
    conn._node_history.clear()
    rule_no_th = {"fallback_value": "AUTO", "window_seconds": 3.0, "prune_values": []}
    for val in ["1", "2", "1"]:
        conn._evaluate_oscillation_rule("FANSP", val, rule_no_th)
    assert not spy_loop_break.called
    conn._evaluate_oscillation_rule("FANSP", "2", rule_no_th)
    assert spy_loop_break.called

    spy_loop_break.reset_mock()
    conn._node_history.clear()
    rule_minimal = {"fallback_value": "AUTO", "threshold": 3}
    for val in ["1", "2", "1", "2"]:
        conn._evaluate_oscillation_rule("FANSP", val, rule_minimal)
    assert spy_loop_break.called

    # 3. Window boundary precision: custom 2.0s, custom 4.0s, default 3.0s, and exact <= boundary
    freezer.move_to("2026-01-01 00:00:10+00:00")
    spy_loop_break.reset_mock()
    conn._node_history.clear()
    rule_win_2 = {
        "fallback_value": "AUTO",
        "threshold": 3,
        "window_seconds": 2.0,
        "prune_values": [],
    }
    for i, val in enumerate(["1", "2", "1", "2"]):
        if i > 0:
            freezer.tick(timedelta(seconds=0.8))
        conn._evaluate_oscillation_rule("FANSP", val, rule_win_2)
    assert not spy_loop_break.called

    spy_loop_break.reset_mock()
    conn._node_history.clear()
    rule_win_4 = {
        "fallback_value": "AUTO",
        "threshold": 3,
        "window_seconds": 4.0,
        "prune_values": [],
    }
    for step, val in zip((0.0, 0.9, 0.9, 1.7), ("1", "2", "1", "2"), strict=True):
        if step:
            freezer.tick(timedelta(seconds=step))
        conn._evaluate_oscillation_rule("FANSP", val, rule_win_4)
    assert spy_loop_break.called

    spy_loop_break.reset_mock()
    conn._node_history.clear()
    rule_default_win = {"fallback_value": "AUTO", "threshold": 3, "prune_values": []}
    for step, val in zip((0.0, 0.9, 0.9, 1.7), ("1", "2", "1", "2"), strict=True):
        if step:
            freezer.tick(timedelta(seconds=step))
        conn._evaluate_oscillation_rule("FANSP", val, rule_default_win)
    assert not spy_loop_break.called

    conn._node_history.clear()
    now_mono = time.monotonic()
    conn._node_history["FANSP"] = [(now_mono - 3.0, "BOUNDARY_VAL")]
    conn._evaluate_oscillation_rule("FANSP", "NEW_VAL", rule_default_win)
    assert any(v == "BOUNDARY_VAL" for _, v in conn._node_history["FANSP"])

    # 4. bad_val / other_val selection across prune_matches, fallback_val, else, and range boundary
    spy_loop_break.reset_mock()
    conn._node_history.clear()
    rule_prune = {
        "fallback_value": "AUTO",
        "threshold": 3,
        "window_seconds": 3.0,
        "prune_values": ["PRUNE_ME"],
    }
    for val in ["PRUNE_ME", "OTHER_VAL", "PRUNE_ME", "OTHER_VAL"]:
        conn._evaluate_oscillation_rule("FANSP", val, rule_prune)
    spy_loop_break.assert_called_with("FANSP", "PRUNE_ME", "AUTO", rule_prune)

    spy_loop_break.reset_mock()
    conn._node_history.clear()
    rule_fb = {
        "fallback_value": "FB_VAL",
        "threshold": 3,
        "window_seconds": 3.0,
        "prune_values": [],
    }
    for val in ["FB_VAL", "BAD_VAL", "FB_VAL", "BAD_VAL"]:
        conn._evaluate_oscillation_rule("FANSP", val, rule_fb)
    spy_loop_break.assert_called_with("FANSP", "BAD_VAL", "FB_VAL", rule_fb)

    spy_loop_break.reset_mock()
    conn._node_history.clear()
    rule_else = {
        "fallback_value": "NEITHER",
        "threshold": 4,
        "window_seconds": 3.0,
        "prune_values": [],
    }
    for val in ["A", "B", "A", "B"]:
        conn._evaluate_oscillation_rule("FANSP", val, rule_else)
    assert not spy_loop_break.called
    conn._evaluate_oscillation_rule("FANSP", "A", rule_else)
    spy_loop_break.assert_called_with("FANSP", "A", "NEITHER", rule_else)

    # 5. Exact warning logs & task scheduling across hass=None, mock_hass, and object()
    def _close_task(coro: Any) -> MagicMock:
        coro.close()
        return MagicMock()

    conn_log = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )
    send_done = asyncio.Event()

    async def _signal_send(_payload: str) -> None:
        send_done.set()

    conn_log._send_raw = AsyncMock(side_effect=_signal_send)  # type: ignore[method-assign]
    conn_log._loop_breakers = [
        {
            "node": "FANSP",
            "fallback_value": "AUTO",
            "fallback_command": "SET,1:FANSP,AUTO",
            "prune_values": ["1"],
            "threshold": 3,
            "window_seconds": 3.0,
        }
    ]
    with caplog.at_level(logging.WARNING):
        for val in ["1", "AUTO", "1", "AUTO"]:
            conn_log._process_incoming_line(f"CHN,1:FANSP,{val}")
        await send_done.wait()
        assert "oscillation detected between '1' and 'AUTO'" in caplog.text
        assert conn_log._node_history["FANSP"] == []

        send_done.clear()
        caplog.clear()
        for val in ["2", "3", "2", "3"]:
            conn_log._process_incoming_line(f"CHN,1:FANSP,{val}")
        await send_done.wait()
        assert "oscillation detected between '3' and '2'" in caplog.text

    # Non-HA hass (lacks async_create_task) falls back to asyncio.create_task
    conn_obj = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )
    conn_obj._hass = object()  # type: ignore[assignment]
    rule_sched = {
        "node": "FANSP",
        "fallback_value": "AUTO",
        "threshold": 3,
        "window_seconds": 3.0,
        "prune_values": [],
    }
    with patch("asyncio.create_task", side_effect=_close_task) as mock_task:
        for val in ["MANUAL", "AUTO", "MANUAL", "AUTO"]:
            conn_obj._evaluate_oscillation_rule("FANSP", val, rule_sched)
        mock_task.assert_called_once()

    # Valid hass schedules and executes _async_execute_loop_break with all 4 args
    scheduled_tasks: list[asyncio.Task[Any]] = []

    def _schedule_task(coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        scheduled_tasks.append(task)
        return task

    mock_hass = MagicMock()
    mock_hass.async_create_task.side_effect = _schedule_task
    conn_hass = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
        hass=mock_hass,
    )
    hass_sent: list[str] = []

    async def fake_hass_send(payload: str) -> None:
        hass_sent.append(payload)

    conn_hass._send_raw = fake_hass_send  # type: ignore[method-assign]
    conn_hass._limits["FANSP"] = "[AUTO,1,2,3,4]"
    rule_hass = {
        "node": "FANSP",
        "fallback_value": "AUTO",
        "fallback_command": "SET,1:FANSP,AUTO",
        "prune_values": ["1"],
        "prune_command_template": "LIMITS:FANSP,{{new_limits}}",
        "threshold": 3,
        "window_seconds": 3.0,
    }
    for val in ["1", "AUTO", "1", "AUTO"]:
        conn_hass._evaluate_oscillation_rule("FANSP", val, rule_hass)
    await asyncio.gather(*scheduled_tasks)
    mock_hass.async_create_task.assert_called_once()
    assert hass_sent == [
        "SET,1:FANSP,AUTO\r\n",
        "LIMITS:FANSP,[AUTO,2,3,4]\r\n",
    ]
    assert conn_hass._device_status["FANSP"] == "AUTO"
    assert conn_hass._limits["FANSP"] == "[AUTO,2,3,4]"


@pytest.mark.asyncio
async def test_intesisbox_loop_breaker_execution(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test _async_execute_loop_break pruning, templates, callbacks, and error logging."""

    class CustomAwaitable:
        def __await__(self):
            async def _d() -> None:
                return None

            return _d().__await__()

    conn = ConnectionIntesisBox(
        config={CONF_IP_ADDRESS: "127.0.0.1", CONF_PORT: 3310},
        logger=_LOGGER,
    )
    sent_cmds: list[str] = []

    async def fake_send(payload: str) -> None:
        sent_cmds.append(payload)

    conn._send_raw = fake_send  # type: ignore[method-assign]

    rule = {
        "fallback_command": "SET,1:FANSP,AUTO",
        "prune_values": ["1"],
        "prune_command_template": "LIMITS:FANSP,{{new_limits}}",
    }
    conn._limits["FANSP"] = "[AUTO,1,2,3,4]"
    conn._device_status["_LIMITS_FANSP"] = "[AUTO,1,2,3,4]"

    mock_hass = MagicMock()
    custom_cb = CustomAwaitable()
    callback_payloads: list[dict[str, Any]] = []

    def sync_cb_returning_awaitable(payload: dict[str, Any]) -> CustomAwaitable:
        callback_payloads.append(payload)
        return custom_cb

    conn._hass = mock_hass
    conn.set_update_callback(sync_cb_returning_awaitable)

    # 1. Eligible pruning updates limits, status, sends both commands, and schedules callback
    await conn._async_execute_loop_break("FANSP", "1", "AUTO", rule)
    assert sent_cmds == [
        "SET,1:FANSP,AUTO\r\n",
        "LIMITS:FANSP,[AUTO,2,3,4]\r\n",
    ]
    assert conn._limits["FANSP"] == "[AUTO,2,3,4]"
    assert conn._device_status["_LIMITS_FANSP"] == "[AUTO,2,3,4]"
    assert conn._device_status["FANSP"] == "AUTO"
    assert callback_payloads[-1] == {
        "FANSP": "AUTO",
        "_LIMITS_FANSP": "[AUTO,2,3,4]",
    }
    mock_hass.async_create_task.assert_called_with(custom_cb)

    # 2. Non-pruned value, missing template, empty limits, and missing prune_values key
    sent_cmds.clear()
    await conn._async_execute_loop_break("FANSP", "2", "AUTO", rule)
    assert sent_cmds == ["SET,1:FANSP,AUTO\r\n"]

    sent_cmds.clear()
    await conn._async_execute_loop_break(
        "FANSP",
        "1",
        "AUTO",
        {"fallback_command": "SET,1:FANSP,AUTO", "prune_values": ["1"]},
    )
    assert sent_cmds == ["SET,1:FANSP,AUTO\r\n"]

    sent_cmds.clear()
    conn._limits["FANSP"] = ""
    await conn._async_execute_loop_break("FANSP", "1", "AUTO", rule)
    assert sent_cmds == ["SET,1:FANSP,AUTO\r\n"]

    sent_cmds.clear()
    conn._device_status.pop("FANSP", None)
    await conn._async_execute_loop_break(
        "FANSP", "1", "AUTO", {"fallback_command": "SET,1:FANSP,AUTO"}
    )
    assert sent_cmds == ["SET,1:FANSP,AUTO\r\n"]
    assert conn._device_status["FANSP"] == "AUTO"

    # 3. Coroutine callback with hass=None and hass=object()
    async_received: list[dict[str, Any]] = []
    cb_done = asyncio.Event()

    async def async_cb(payload: dict[str, Any]) -> None:
        async_received.append(payload)
        cb_done.set()

    conn._hass = None
    conn.set_update_callback(async_cb)
    await conn._async_execute_loop_break("FANSP", "2", "AUTO", rule)
    await asyncio.wait_for(cb_done.wait(), timeout=_TEST_SYNC_TIMEOUT)
    assert async_received[-1] == {"FANSP": "AUTO"}

    def _close_task(coro: Any) -> MagicMock:
        coro.close()
        return MagicMock()

    conn._hass = object()  # type: ignore[assignment]
    with patch("asyncio.create_task", side_effect=_close_task) as mock_task:
        await conn._async_execute_loop_break("FANSP", "2", "AUTO", rule)
        mock_task.assert_called_once()

    # 4. _send_raw error is caught and logged
    async def broken_send(payload: str) -> None:
        raise OSError("Socket write failure")

    conn._send_raw = broken_send  # type: ignore[method-assign]
    with caplog.at_level(logging.ERROR):
        await conn._async_execute_loop_break("FANSP", "1", "AUTO", rule)
        assert "Error executing loop breaker" in caplog.text
