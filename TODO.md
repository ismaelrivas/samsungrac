# TODO

## High Priority

- [ ] **Fix `error_code` zero-string normalization on `DRC-1.00` units (`samsung_2878.yaml`)**:
  - Update the `error_code` `status_template` (currently `v.upper() in ("NULL", "0")`) to also normalize multi-zero strings such as `"00000000"` (observed on real `DRC-1.00` hardware in [`porech/samsung_ac_dplug#29`](https://github.com/porech/samsung_ac_dplug/issues/29)) to `"OK"` via `(v | replace("0", "")) == ""`.

- [ ] **Declare minimum Home Assistant version in `hacs.json`**:
  - Production code uses Python 3.14 PEP 758 syntax (`except A, B:` in 22 places), which raises `SyntaxError` on Python 3.13. Add `"homeassistant": "2026.2.0"` (or the target 2026.x minimum) to `hacs.json` to prevent broken HACS updates on older Home Assistant instances.

- [x] **Add GitHub Actions PR/push CI workflow (`.github/workflows/ci.yml`)**:
  - Added `.github/workflows/ci.yml` (`ruff`, `mypy`, `pytest` + coverage thresholds, `hassfest`, `hacs/action`, and HACS ZIP dry-run), standalone `pyproject.toml` (Core 2026.10 Ruff/Mypy rules), and MIT `LICENSE`.
  - *Follow-up for live `hacs/action`:* GitHub repository topics are configured on `ismaelrivas/samsungrac`; only merging `LICENSE` to `master` remains for the `license` check.

- [x] **Eliminate flaky timing dependencies and modernize test suite (`tests/`)**:
  - Replaced all 22 tight `asyncio.wait_for(..., timeout=0.05)` calls in `tests/test_samsung_2878.py` with a generous `_TEST_SYNC_TIMEOUT = 5.0` safety bound and strict `pytest.raises(asyncio.CancelledError)` assertions (no longer suppressing `TimeoutError`).
  - Replaced all real `asyncio.sleep()` synchronization calls across `tests/test_samsung_2878.py`, `tests/test_connection_intesisbox.py`, `tests/test_actions.py`, and `tests/test_coordinator.py` with deterministic `asyncio.Event` gates and tracked task gathering.
  - Adopted `pytest-freezer` (`freezer: FrozenDateTimeFactory`) across time-dependent tests in `test_samsung_2878.py`, `test_connection_intesisbox.py`, `test_controller_yaml_polling.py`, and `test_helpers.py`.
  - Added deterministic `syrupy` platform snapshot tests (`tests/test_snapshots.py` + `tests/snapshots/test_snapshots.ambr`) covering `climate`, `sensor`, `switch`, and `binary_sensor` for both Samsung 2878 (15 sensors, 7 switches) and IntesisBox.

- [ ] **Remove `requests` (`urllib3`) dependency and synchronous HTTP engines**:
  - `requests==2.34.2` was already removed from `manifest.json` (for `hassfest` compliance); synchronous `requests` engines still need to be removed.
  - Migrate SmartThings profiles (`samsung_smartthings_hvac.yaml` and `samsung_smartthings_dhw.yaml`) from `type: request_tls_auto` to the async `aiohttp` engine using `async_get_clientsession(hass)`.
  - Update the default `type: request` in `samsungrac.yaml` and `mim-h03_heatpump.yaml` to `samsung_8888_aiohttp`.
  - Remove `connection_request.py`, `connection_request_tls_auto.py`, `CONN_METHOD_REQUESTS` (`const.py`), its option in `options_flow.py` and translations (`strings.json` / `translations/*.json`), the deprecated fallback in `controller_yaml_config.py`, `tolerant_header_parsing()` in `helpers.py`, and the legacy synchronous layer (`execute` / `_execute_embedded_sync` / `time.sleep`) in `connection.py`.
  - Add a migration in `async_migrate_entry` (`__init__.py`) for existing config entries with `conn_method: "requests"` (automatically migrate to `"aiohttp"`).
  - Update `quality_scale.yaml` (`async-dependency: done`).
  - *Bonus:* Brings total coverage from `97.99%` to `~100%`, since `connection_request.py` (`69%`) and `connection_request_tls_auto.py` (`66%`) are the only 2 of 33 modules below `100%`.

## Medium Priority

- [ ] **Resolve `swing_mode: both` on Port 8888 multi-split units (`samsungrac.yaml`, Issue #44)**:
  - Capture real `GET /devices` `Wind.direction` output from affected multi-split firmware and either map the accepted wire value or gate `both` dynamically based on device capabilities.

- [ ] **Add writable `number` (and optional `select`) platforms (`samsung_2878.yaml`, Issue #19)**:
  - Expose `sleep_timer` (`AC_FUN_SLEEP`, respecting `DPLUG-1.6` half-hours vs. `DRC-1.00` minutes) as a writable `number` entity to resolve Issue #19 (*Switch off timer*).
  - Evaluate adding a `select` entity for the filter cleaning interval (`AC_ADD2_FILTERTIME`).

- [ ] **Expand auto-discovery coverage (DHCP OUIs + optional SSDP)**:
  - Add missing verified Samsung Wi-Fi OUI prefixes (such as `7825AD*`, observed on `DRC-1.00` units) to `manifest.json` `dhcp` matchers.
  - Evaluate SSDP discovery (`SERVER`, `SPEC_VER`, `FIRMCODE`) to identify model families without relying solely on OUI tables.

- [ ] **Evaluate `<Request Type="DeviceList"></Request>` as cross-VLAN MAC auto-resolution fallback (Port 2878 config flow)**:
  - Investigate probing Port 2878 with `<Request Type="DeviceList"></Request>` after the initial TLS greeting (`DPLUG`/`DRC-1.00`) to extract `DUID` (hardware Wi-Fi MAC) when L2 ARP resolution fails across subnets/VLANs (`mac_resolve_failed` in `config_flow_helpers.py`), validating real-hardware support since some units may ignore `DeviceList`.
  - *Source:* Observed in `probe()` of [`porech/samsung_ac_dplug/scripts/provision.py`](https://github.com/porech/samsung_ac_dplug/blob/main/scripts/provision.py).

- [ ] **Document offline Port 2878 Wi-Fi provisioning (`README.md`)**:
  - Link to [`porech/samsung_ac_dplug/scripts/provision.py`](https://github.com/porech/samsung_ac_dplug/blob/main/scripts/provision.py) in `README.md` (and in `ha-samsung-ac-keepalive` docs) for users who need to join a factory-reset Port 2878 unit to Wi-Fi without WPS or the retired Samsung app.

## Low Priority / Core Polish

- [ ] **Purge remaining 6 `os.path` calls in favor of `pathlib.Path`**:
  - Replace `os.path` usages in `config_flow_helpers.py` (L299), `connection_aiohttp.py` (L195, L268–L269), and `samsung_2878.py` (L171, L175) to match the `pathlib`-only claim in `README.md`.

- [ ] **Task lifecycle management in `connection_intesisbox.py` (L381, L424, L493, L557)**:
  - Migrate `self._hass.async_create_task(...)` (and review `config_flow.py` and `config_flow_helpers.py`) to `entry.async_create_background_task(hass, ...)` where applicable for `ConfigEntry`-scoped background tasks.

- [ ] **Add `@override` decorators**:
  - Apply `@override` (currently only 4 occurrences in `config_flow.py`) to overridden methods in `CoordinatorEntity`, `ClimateEntity`, `SensorEntity`, `SwitchEntity`, `BinarySensorEntity`, and `SamsungClimateCoordinator._async_update_data`.

- [ ] **Add `reproduce_state.py` and review `appropriate-polling` for HA Core parity**:
  - Scaffold `reproduce_state.py` for native Home Assistant scene restoration on `climate` entities.
  - Document or re-evaluate exposing `poll_interval` in Options Flow if ever targeting upstream Home Assistant Core (`appropriate-polling` rule).

- [ ] **Reduce linter suppressions and broad exception catches**:
  - Trim `89` `# pylint: disable`, `76` `# noqa`, `13` `# type: ignore`, and `66` broad `except Exception` blocks (concentrated mainly in `controller_yaml_polling.py`, `helpers.py`, `protocol_8888.py`, `config_flow_helpers.py`, `connection_intesisbox.py`, and `samsung_2878.py`).

- [ ] **Modularize large monolithic modules**:
  - Split `properties.py` (1,823 LOC), `samsung_2878.py` (1,707 LOC), `controller_yaml_polling.py` (1,296 LOC), and `config_flow_helpers.py` (1,265 LOC) into smaller, focused modules.
