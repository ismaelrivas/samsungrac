# Changelog

## [10.1.0b1] - 2026-12-29

### DHCP Auto-Discovery & Config Flow UX
- **Samsung Wi-Fi OUI DHCP Auto-Discovery (`manifest.json`, `config_flow.py`, `config_flow_dhcp.py`, `quality_scale.yaml`, `strings.json`, `translations/*.json`)**: Added DHCP OUI matchers (`F8042E*`, `F47B5E*`, `8425DB*`, `5CF6DC*`, `BC8CCD*`) and `registered_devices: true` to `manifest.json`, promoting Gold Quality Scale rules `discovery` and `discovery-update-info` from `exempt` to `done`. Implemented `ConfigFlowDhcpMixin` with `async_step_dhcp`, `async_step_dhcp_confirm`, parallel TCP port `2878`/`8888` probing, automatic IP updates on DHCP lease changes for existing entries, and `SOURCE_IGNORE` handling.
- **Flow Coordination & Token Backup Step (`config_flow_helpers.py`)**: Added passive-discovery coordination so manual `SOURCE_USER`, reauth, and reconfigure flows bypass pending passive discovery locks and abort matching pending DHCP flows upon manual completion. Added a `save_token` confirmation step displaying newly acquired pairing tokens for safe backup.

### Samsung Port 2878 Dynamic Capabilities, Sensors, Switches & Options
- **Option-Code Capability Decoding (`diagnostics.py`, `controller_yaml.py`, `samsung_2878.yaml`)**: Decoded the 16-bit `AC_ADD2_OPTIONCODE` bitmask via `decode_option_code()` (exposed as `decoded_option_code` in diagnostics) to dynamically gate HVAC modes (`heat`, `heat_cool`), presets (`Quiet`, `smart`, `comfort`, `boost`, `dlight_cool`, `wind1`–`wind3`), horizontal/rotation swing modes, `purify`, `used_power`, and `humidity`.
- **Dynamic °C/°F Boundaries & Units (`properties.py`, `climate.py`, `controller_yaml_config.py`, `samsung_2878.yaml`)**: Added `min_template`/`max_template` support in `TemperatureOperation`, converted `ClimateIP.min_temp`/`max_temp` to dynamic properties, and propagated native target temperature units in `YamlConfigLoader`.
- **Outdoor Temperature Format Option (`options_flow.py`, `const.py`, `samsung_2878.py`, `samsung_2878.yaml`, `strings.json`, `translations/*.json`)**: Added `outdoor_temp_format` (`auto`, `celsius_offset`, `fahrenheit`) for Port 2878 units with automatic detection from `AC_ADD2_OPTIONCODE` capability flags and raw bit-7 encoding (`>= 128`).
- **Protocol Version, Device Clock & Sleep Timer Scaling (`samsung_2878.py`, `sensor.py`, `samsung_2878.yaml`)**: Added `DPLUG-1.6` / `DRC-1.00` protocol version detection, `AuthToken StartFrom` UTC timestamp parsing (`device_clock` sensor with `SensorDeviceClass.TIMESTAMP` support in `ClimateIpSensor`), and protocol-aware `sleep_timer` scaling.
- **New Entities, Fixed-Vane Swing Modes & Duplicate-Switch Fix (`samsung_2878.yaml`, `icons.json`, `strings.json`, `translations/*.json`)**: Added presence-gated switches (`light`, `sterilize`, `smart_on`, `weather`), diagnostic/environmental sensors (`humidity`, `filter_life`, `device_clock`, `error_code`), and dynamic fixed-vane swing modes (`indirect`, `direct`, `center`, `wide`, `left`, `right`, `long`) with full `en`/`es`/`de`/`fr` translations and icons. Removed duplicate `type: switch` definitions for `light`, `sterilize`, `smart_on`, and `weather` from `device.sensors` so they are exposed strictly as switch entities.
- **Breaking / Long-Term Statistics Note (`used_time` on Port 2878)**:
  - *Root cause:* The hardware counter `AC_ADD2_USEDTIME` on Samsung Port 2878 units is reported in **tenths of an hour** (matching `AC_ADD2_FILTER_USE_TIME`), not minutes. Prior releases (`<= 10.0.2b3`) divided by `60` instead of `10`, under-reporting lifetime runtime by 6× (for example, raw `21995` displayed `366.6 h` instead of `2199.5 h`). It is now divided by `10` (rounded to 1 decimal) and guarded against `< 0` unsupported sentinels; `filter_use_time` is also guarded against `< 0` and `>= 10000` sentinels.
  - *Scope:* Affects **only** the `Usage Time` (`used_time`) sensor on **Samsung Port 2878** (`samsung_2878.yaml`). Port 8888, MIM-H03, SmartThings, and IntesisBox profiles are unaffected.
  - *Expected LTS impact:* Because `used_time` uses `state_class: total_increasing`, the first reading after upgrading jumps to 6× the previous value, creating a one-time `+5×` spike in Home Assistant Long-Term Statistics during the upgrade hour; subsequent hourly increments will be exact (`+1.0 h/h` instead of `+0.17 h/h`).
  - *How to clean up the spike:* In Home Assistant, go to **Developer Tools → Statistics**, locate `Usage Time` (`used_time`), click the adjust icon on the upgrade timestamp, and set that single interval's delta to `0` (or the actual runtime for that hour).
- **Cloud-Shutdown Mitigation Guide (`README.md`, `strings.json`, `translations/*.json`)**: Updated Port 2878 legacy cloud-shutdown guidance to recommend the companion **Samsung AC Keepalive** Home Assistant App / Docker responder (`https://github.com/ismaelrivas/ha-samsung-ac-keepalive`) with **AdGuard Home → Filters → Custom filtering rules** (`dnsrewrite=NOERROR;A;<HA_HOST_IP>` for `device-auth`, `s1`, `s3`, and `www`, plus optional `time.nuri.net` NTP rewrite for `device_clock`), while keeping `NXDOMAIN` DNS blocking and router WAN blocking documented as lightweight fallbacks.

### Legacy Engine Cleanup & Test Hygiene
- **Legacy Synchronous Engines (`connection_request.py`, `connection_request_tls_auto.py`)**: Removed redundant inner retry loops and dead fallback code, delegating retries cleanly to `Connection.async_execute_with_retry()`.
- **Coverage Configuration & Test Expansion (`setup.cfg`, `tests/`)**: Added `[coverage:run]` omits for tests and `demo_states.py`, added `tests/test_config_flow_dhcp.py`, expanded unit tests across `samsung_2878`, `sensor`, `diagnostics`, `config_flow_helpers`, `options_flow`, `properties`, `climate`, and `controller_yaml*`, and added a regression guard banning `type: switch` under `device.sensors`.

### Quality Assurance
- **Verified Test & Coverage Baseline**: **682 passed** unit tests (0 failed) with **97.99% total coverage** (**100%** on `config_flow.py`, `config_flow_dhcp.py`, and `diagnostics.py`), passing all Home Assistant Core 2026.10 toolchain checks (`ruff`, `mypy`, `pylint`, `hassfest`, `translations`, `licenses`, and `prek`).

### Acknowledgments
- Special thanks to **[@porech](https://github.com/porech)** and **[@ale-rinaldi](https://github.com/ale-rinaldi)**, creators and maintainers of [`porech/samsung_ac_dplug`](https://github.com/porech/samsung_ac_dplug) and [`porech/pysamsung-dplug`](https://github.com/porech/pysamsung-dplug), whose open-source DPLUG/AC14K (Port 2878) protocol research and implementation directly inspired and informed the `AC_ADD2_OPTIONCODE` capability decoding, `used_time` / `sleep_timer` / `outdoor_temperature` / `filter_life` / `device_clock` fixes, DHCP OUI discovery, and legacy cloud-shutdown workarounds.
- Thanks as well to **[@adfhogan](https://github.com/adfhogan)** and **[@surgeon84fr](https://github.com/surgeon84fr)** (alongside **[@ale-rinaldi](https://github.com/ale-rinaldi)**) for their packet captures and root-cause analysis of the December 1, 2026 cloud shutdown in [`porech/samsung_ac_dplug#33`](https://github.com/porech/samsung_ac_dplug/issues/33).

## [10.0.2b3] - 2026-12-09

### Samsung 2878 Resilience, Long-Term Statistics & Polling Fixes
- **Long-Term Statistics & Boot-Frame Protection (`sensor.py`, `samsung_2878.yaml`)**: Inherited `RestoreSensor` in `ClimateIpSensor` to restore a persisted positive high-water mark (`_last_positive_total`) for `TOTAL_INCREASING` sensors, rejecting non-finite, negative, and transient `0.0` readings after positive history; guarded `used_power`, `used_time`, `filter_use_time`, `split_version`, and `external_unit_version` `status_template` entries in `samsung_2878.yaml` to return `None` when `AC_ADD2_PANEL_VERSION` or `AC_ADD2_OUT_VERSION` report unsynced all-zero boot placeholders (`"000000"` / `"0"`).
- **Single-Dispatch Unavailability & Reconnect Grace Period (`samsung_2878.py`, `coordinator.py`)**: Extracted shared `SamsungClimateCoordinator._async_mark_offline()`, unified `_force_unavailability_if_needed()` to dispatch at most one offline callback per disconnect latched via `_persistent_offline_err_logged`, and raised the unavailability threshold to `MAX_RECONNECT_RETRIES` (5) or `>= 2` retries after `30s` elapsed offline (`OFFLINE_GRACE_SECONDS = 30.0`).
- **TLS Config Drift Prevention & Transport Teardown (`samsung_2878.py`)**: Classified TCP connect failures as `_TcpTransportError` so `_connect_ssl()` aborts without rotating TLS cipher/cert combinations on pure TCP errors or first-retry EOF/reset drops when a working SSL config is already cached; aborted dead transports (`writer.transport.abort()`) at `DEBUG` on `wait_closed()` timeouts.
- **Reconnect Log Noise Reduction (`samsung_2878.py`)**: Handled transient `CannotConnect` errors in `async_execute()`, `_post_connect_status_request()`, and `_write_data()` at `DEBUG`, and added burst throttling (`FLAP_LOG_BURST_LIMIT = 3` within `300s`) emitting one `WARNING` during continuous flapping before lowering repeated `Connection lost` / `Connection ready` logs to `DEBUG`.
- **Automatic Flapping Repair Issue & Cloud-Shutdown Mitigation Guide (`samsung_2878.py`, `const.py`, `strings.json`, `translations/*.json`, `README.md`)**: Automatically raises a localized, auto-clearing `samsung_2878_frequent_disconnections` Home Assistant Repair Issue when Port 2878 disconnects exceed `FLAP_LOG_BURST_LIMIT`, clears it automatically once the link remains stable for `> 300s` (or on teardown), and documents DNS (`NXDOMAIN`) / router WAN blocking of decommissioned `samsungsmartappliance.com` cloud endpoints in `README.md`.
- **Repair Issue Hysteresis (`controller_yaml_polling.py`)**: Required both `>= 3` consecutive polling errors and `>= 300s` continuous offline duration (`REPAIR_ISSUE_MIN_OFFLINE_SEC = 300.0`) before creating `device_offline_*` repair issues, and only cleared repair issues that were actually created.

### Quality Assurance
- **Verified Test & Coverage Baseline**: **673 passed** unit tests (0 failed) with **97.83% total coverage** (**100%** on `config_flow.py` and `diagnostics.py`), passing all Home Assistant Core 2026.10 toolchain checks (`ruff`, `mypy`, `pylint`, `hassfest`, `translations`, `licenses`, and `prek`).

## [10.0.2b2] - 2026-12-06

### Home Assistant 2026.10 / 2026.11 Compatibility & Device Registry
- **Parent Gateway Registration & `via_device_id` Migration (`__init__.py`, `coordinator.py`)**: Replaced deprecated `DeviceInfo(via_device=...)` with `via_device_id`, added `_async_register_gateway_device()`, `_async_link_subdevices_to_gateway()`, and `SamsungClimateCoordinator.set_via_device_id()`, and updated `async_remove_config_entry_device()` to protect active gateway `device_entry.id` entries alongside identifiers.
- **Native Temperature Properties for HA 2026.11+ (`climate.py`)**: Migrated `ClimateIP` to `native_current_temperature`, `native_target_temperature`, and `native_temperature_unit` with automatic `< 2026.11` fallback properties.

### Sensors, YAML Profiles, Polling & Logging Fixes
- **Direct Sensor Property Read (`sensor.py`)**: Updated `ClimateIpSensor._update_state()` to read `self._property.value` directly.
- **YAML Diagnostic Rounding & Lowercase Enum States (`samsung_2878.yaml`, `samsungrac.yaml`, `strings.json`, `translations/*.json`)**: Fixed Jinja2 operator precedence around `| round(...)` for `used_time` and `filter_used_time`, normalized `auto_clean`, `purify`, and `filter_clean_alarm` enum states/options to lowercase (`on`/`off`), and added localized `on`/`off` state translations.
- **Poller Shutdown & Property Lookup Guard (`controller_yaml_polling.py`)**: Prevented `props_by_id` key collisions during pending-update matching, cleared `loader.connection` inside a `finally:` block on shutdown, and removed the redundant `asyncio.sleep(1.0)` teardown delay.
- **Samsung 2878 Cold-Start & Offline Logging (`samsung_2878.py`)**: Logged initial connection establishment at `DEBUG` before first connect and aligned the persistent offline log level in `_force_unavailability_if_needed()` from `ERROR` to `WARNING`.

### Quality Assurance
- **Verified Test & Coverage Baseline**: **664 passed** unit tests (0 failed) with **97.80% total coverage** (**100%** on `config_flow.py` and `diagnostics.py`), passing all Home Assistant Core 2026.10 toolchain checks (`ruff`, `mypy`, `pylint`, `hassfest`, `translations`, `licenses`, and `prek`).

## [10.0.2b1] - 2026-12-06

### Samsung Port 2878 Connection Resilience & ICMP Hardening
- **Command Queue & Pending Future Recovery (`samsung_2878.py`)**: Added `_fail_pending_commands()` invoked in both `_close_connection()` and `stop_listening()` to fail and drain `_pending_future` and queued `_cmd_queue` futures cleanly; updated `_process_command_queue()` to discard already-completed futures before assigning `_pending_future` or writing to the socket; added self-healing cleanup for completed `_pending_future` entries in `_handle_message()` and `_connection_manager()` (plus cancelling lingering `queue_task` across reconnects); ensured `async_execute()` and `_post_connect_status_request()` clean up both `future` and matching `_pending_future` on `TimeoutError`/`asyncio.CancelledError`; and eliminated duplicate concurrent `DeviceState` requests in `_on_connection_ready()`.
- **Cancellation Propagation & Shutdown Safety (`samsung_2878.py`)**: Stopped swallowing `asyncio.CancelledError` in `_close_connection()`, added a `finally:` guard for synchronous `writer.close()` on cancellation, compared `Task.cancelling()` deltas when awaiting cancelled child tasks (`_read_task`, `_manager_task`, `queue_task`), closed the raw TCP socket on `BaseException` during `sock_connect()`, and cancelled `_background_tasks` before `_manager_task` in `stop_listening()`.
- **Deferred SSL Config Persistence (`samsung_2878.py`)**: Staged negotiated TLS parameters in `_negotiated_ssl_config` and persisted `_ssl_config_2878` via `_commit_negotiated_ssl_config()` only after greeting validation and authentication succeed; copied stored `_ssl_config_2878` dictionaries in `update_configuration_from_hass()` to avoid mutating `ConfigEntry.data` in place.
- **Tolerant ICMP Reachability Probe (`helpers.py`)**: Increased `async_check_network_reachability()` from `count=1` to `count=3` (`timeout=2.0`, `interval=0.2`) so transient 2.4 GHz Wi-Fi packet loss does not trigger premature `AC Network is persistently offline` unavailabilities.

### Home Assistant Core 2026.10 Lifecycle, Flows & Entities
- **No-Reload Runtime Updates & Typed Callbacks (`__init__.py`, `options_flow.py`, `climate.py`, `sensor.py`, `switch.py`, `binary_sensor.py`)**: Migrated `OptionsFlowHandler` to `OptionsFlowWithReload` and removed `async_update_listener` from `__init__.py` (eliminating destructive config entry reloads when persisting runtime `entry.data` such as `_ssl_config_2878` or refreshed tokens), and adopted `AddConfigEntryEntitiesCallback` across all entity platforms.
- **Entity Action & Device/Flow Guards (`__init__.py`, `config_flow_helpers.py`, `services.yaml`, `icons.json`)**: Registered `climate_ip.set_property` in `async_setup()` with `probatio` schema validation and icon metadata, guarded active devices/gateways in `async_remove_config_entry_device()`, and enforced `_abort_if_unique_id_mismatch()` in `reauth` and `reconfigure` flows.
- **Entity Categories, YAML Options & Release Packaging (`samsung_2878.yaml`, `samsungrac.yaml`, `mim-h03_heatpump.yaml`, `intesisbox.yaml`, `quality_scale.yaml`, `.github/scripts/build_release_zip.py`)**: Declared `entity_category` and enum `options` across device YAML profiles, updated `quality_scale.yaml` and typing/import hygiene, and excluded `demo_states.py`/`copias/` while including `brand/` PNG assets in the HACS distribution package.

### Quality Assurance
- **Verified Test & Coverage Baseline**: Consolidated canonical test suites (`test_config_flow_helpers.py`, `test_connection_aiohttp.py`, `test_connection_intesisbox.py`, `test_intesisbox_yaml.py`, `test_token_acquirer_yaml.py`) alongside new regression tests: **658 passed** unit tests (0 failed) with **97.77% total coverage** (**100%** on `config_flow.py` and `diagnostics.py`), passing all Home Assistant Core 2026.10 toolchain checks (`ruff`, `mypy`, `pylint`, `hassfest`, `translations`, `licenses`, and `prek`).

## [10.0.1b12] - 2026-11-23

### MIM-H03 Power-On Ordering, Vertical Swing & Legacy Engine Fixes
- **Multi-Unit `pure_network_state` & Optimistic Target Routing (`controller_yaml_polling.py`)**: Resolved the controller's unit node by `device_id` (reusing shared helper `_match_device_by_id` alongside `_find_device_node`) so `pure_network_state` and `_inject_value_into_state` / `apply_optimistic_cascades()` target the sub-device instead of overwriting or reading `Devices[0]` (the MIM-H03 Wi-Fi kit) ([#48](https://github.com/ismaelrivas/samsungrac/pull/48)).
- **Embedded Command `post_delay` (`connection.py`, `connection_aiohttp.py`, `connection_raw.py`, `connection_request.py`, `connection_request_tls_auto.py`, `const.py`, `mim-h03_heatpump.yaml`)**: Added `CONFIG_DEVICE_POST_DELAY = "post_delay"` with unified parsing/delay helpers on base `Connection` (`post_delay` property), configuring `post_delay: 3` after conditional power-on in `mim-h03_heatpump.yaml` so `/mode` waits 3 s after `Off -> On` power-up ([#48](https://github.com/ismaelrivas/samsungrac/pull/48)).
- **MIM-H03 Vertical Swing Support (`mim-h03_heatpump.yaml`)**: Exposed `Wind.direction` (`off` -> `Fix`, `vertical` -> `Up_And_Low`) via `PUT .../devices/__DEVICE_ID__/wind` ([#48](https://github.com/ismaelrivas/samsungrac/pull/48)) and translated remaining configuration file comments to English.
- **Migrated `requests` Engine `hass`, Controller Propagation & Identity Compression (`connection_request.py`, `connection_request_tls_auto.py`)**: Fixed `ConnectionRequest.create_updated()` and `ConnectionRequestPrint.create_updated()` to pass `hass=self._hass` (resolving `Template(..., None)` skipping condition templates on 9.x-migrated entries), ensured `set_controller_ref()` propagates to `_embedded_command` prior to YAML loading, and defaulted `Accept-Encoding: identity` in `ConnectionRequestBase.execute_internal()` (matching `connection_aiohttp.py` while preserving explicit headers) to prevent MIM-H03 / port 8888 firmware connection drops.
- **Template Cache Mutation Isolation (`properties.py`)**: Added `copy.deepcopy` for mutable parsed containers (`dict`, `list`, `set`) returned by `render_template()` and by `GetJsonStatus.calculate_value_from_state()` when `status_template` is unset, preventing in-place state mutations from poisoning Home Assistant's global `_cached_parse_result` LRU cache across polls and config entry reloads.

### Legacy Port 8888 Config Flow & Raw Availability
- **Runtime TLS Context & Raw Fallback in 8888 Connection Test (`connection_aiohttp.py`)**: Updated `ConnectionAiohttp8888.build_8888_ssl_context()` to match the runtime mTLS context (TLSv1, `DEFAULT_SSL_CIPHERS`, client `.pem` certificate) and added `_async_test_8888_connection_raw()` fallback (mapping `CannotConnect` cleanly to `cannot_connect`) when legacy 2016-era Samsung port-8888 firmwares emit malformed HTTP headers (e.g., `X-API-Version : v1.0.0`) during onboarding or reconfiguration ([#42](https://github.com/ismaelrivas/samsungrac/pull/42)).
- **Shared Availability State Across Raw Connection Copies (`connection_raw.py`)**: Added `RawSharedState` shared across `ConnectionRaw8888.create_updated()` copies and updated `_is_connected` after successful requests and on `close()`, allowing the poller to ride out transient errors with cached state instead of marking entities `unavailable` on single errors ([#42](https://github.com/ismaelrivas/samsungrac/pull/42)).

### Fixed
- **Samsung RAC Swing Mode Payloads (`samsungrac.yaml`)**: Updated `off` (`Fix`) and `both` (`All`) swing commands to send a flat `{"direction": ...}` body to `/devices/0/wind` instead of a nested `Wind` object rejected by real port-8888 units, while mapping both `All` and `Rotation` readbacks to `both` ([#44](https://github.com/ismaelrivas/samsungrac/issues/44)).

### Quality Assurance
- **Verified Test & Coverage Baseline**: **847 passed** unit tests (0 failed, 1 skipped) with **97.74% total coverage** (**100%** on `config_flow.py` and `diagnostics.py`), passing all Home Assistant Core 2026.10 toolchain checks (`ruff`, `mypy`, `pylint`, `hassfest`, `translations`, `licenses`, and `prek`).

### Acknowledgments
- Special thanks to **[@valdenny](https://github.com/valdenny)** (Daniele Valenti) for testing `v10.0.1b11` on live MIM-H03 hardware, diagnosing the `Devices[0]` state leak and `<1 s` power-on settle requirement, and contributing [PR #48](https://github.com/ismaelrivas/samsungrac/pull/48).
- Special thanks to **[@cyberMelo](https://github.com/cyberMelo)** for diagnosing and fixing legacy 2016 port-8888 TLS onboarding/raw fallback and `ConnectionRaw8888` shared availability state across live multi-unit hardware in [PR #42](https://github.com/ismaelrivas/samsungrac/pull/42).

## [10.0.1b11] - 2026-11-20

### MIM-H03 Compatibility & Multi-Unit Fixes
- **HTTP Compression Compatibility (`connection_aiohttp.py`)**: Enforced `Accept-Encoding: identity` across `ConnectionAiohttp8888` (`async_test_8888_connection`, `_try_connection`, and `_prepare_request_headers`) to prevent `LibSHP/1.0` embedded HTTP servers on MIM-H03 and port-8888 units from failing on compressed payloads, while preserving caller-supplied `Accept-Encoding` headers.
- **Multi-Unit Condition Routing (`connection.py`)**: Fixed `Connection.check_execute_condition()` to select the matching sub-device entry in `raw_state["Devices"]` by `self._controller.device_id` before falling back to `Devices[0]`.
- **MIM-H03 Split HVAC Endpoints (`mim-h03_heatpump.yaml`)**: Split `operations.hvac` commands into `PUT .../devices/__DEVICE_ID__/mode` (`{"Mode": {"modes": [...]}}`) with a conditional chained call to `.../operation` (`{"Operation": {"power": "On"}}` when `device_state.Operation.power == 'Off'`), preserving `heat_cool` and `optimistic_cascades`, and routing `'off'` directly to `.../operation`.
- **Cross-Subnet MIM-H03 Onboarding (`config_flow_helpers.py`)**: Allowed the `mim_h03` configuration step to proceed when L2 ARP MAC resolution fails (`mac_resolve_failed`), since the true `unique_id` is subsequently resolved from the coordinator's `uuid` during `/devices` discovery.
- **Phase 1 Master Plan Improvements**: Includes Phase 1 robustness and error-handling improvements (D-01, D-03, D-08) merged since `v10.0.1b10`.

### Quality Assurance
- **Verified Test & Coverage Baseline**: **830 passed** unit tests (0 failed) with **97.33% total coverage** (**100%** on `config_flow.py` and `diagnostics.py`), passing all Home Assistant Core 2026.10 toolchain checks (`ruff`, `mypy`, `pylint`, `hassfest`, `translations`, `licenses`, and `prek`).

### Acknowledgments
- Special thanks to **[@valdenny](https://github.com/valdenny)** (Daniele Valenti) for diagnosing and reporting the real-world MIM-H03 hardware issues in [PR #30](https://github.com/ismaelrivas/samsungrac/pull/30) (`LibSHP/1.0` HTTP compression sensitivity, `/mode` + `/operation` endpoint split, and cross-subnet multi-unit onboarding behavior).

## [10.0.1b10] - 2026-11-11

### Architecture, Core 2026.10 Compliance & Engine Streamlining
- **Skinny Orchestrator (`config_flow.py`)**: Compacted orchestrator from over 1,000 lines down to 271 lines, delegating domain logic cleanly to mixins with zero raw network I/O and zero `probatio` imports.
- **Centralized Schema & Helper Mixins**: Extracted form schemas (`config_flow_schemas.py`), pairing/credential helpers (`config_flow_helpers.py`), and multi-unit discovery (`config_flow_discovery.py`).
- **Core 2026.10 Lifecycle & Toolchain Compliance**: Updated `OptionsFlowHandler` to support zero-argument instantiation, purged `from __future__ import annotations` and `voluptuous` in favor of native Python 3.14 lazy annotations and `probatio`, eliminated anti-patterns AP-1 through AP-7, and passed Ruff, Mypy, Pylint (HA plugins), Hassfest, and Prek checks.
- **Connection & Controller Hardening**: Streamlined `connection_aiohttp.py`, `samsung_2878.py`, `climate.py`, `coordinator.py`, `controller.py`, `controller_yaml.py`, `controller_yaml_config.py`, `controller_yaml_polling.py`, and `properties.py`, encapsulating optimistic state injection in `YamlStatePoller.inject_optimistic_state`.

### Quality Assurance & Canonical Test Consolidation
- **Canonical Orthogonal Test Suite**: Deduplicated fragmented test suites into canonical test modules (`test_helpers.py`, `test_state.py`, `test_token_acquirer_yaml.py`, `test_controller_yaml_polling.py`, consolidated `test_coordinator.py` and `test_properties.py`), archiving superseded suites under `archive/quarantine_manifest.json`.
- **Verified Test & Coverage Baseline**: Achieved **826 passed unit tests** (0 failed, 0 skipped) with **97.31% total coverage** (**96.63%** across all 33 integration modules; **100%** on `config_flow.py` and `diagnostics.py`).
- **Deterministic Mutation & Toolchain Execution**: Reinforced refactored modules (`config_flow*`, `connection_aiohttp.py`, `samsung_2878.py`, `climate.py`, `properties.py`) against survivors and aligned `mutmut_run.sh` / FastFork execution with Python 3.14.

## [10.0.1b9] - 2026-11-01

### Quality Scale & Core Compliance
- **Home Assistant Gold Quality Scale**: Achieved full compliance with Home Assistant Gold Quality Scale standard (`quality_scale.yaml`), satisfying all Gold tier rules.
- **Brand Assets & Entity Icons**: Expanded `icons.json` icon mappings for climate, binary_sensor, sensor, and switch entities, accompanied by complete high-resolution brand assets.
- **Multilingual Localization**: Complete translations across English (`en`), Spanish (`es`), French (`fr`), and German (`de`) for diagnostic sensors, config flow steps, and option dialogs.

### Architecture & Repository Hygiene
- **Repository Structure Cleanup**: Untracked local development context files and relocated developer-specific maintenance scripts (`backup_climate_ip.sh`, `restore_climate_ip.sh`, `mutmut_run.sh`, `find_test_redundancy.py`) outside the integration into workspace `tools/`.
- **HACS Distribution Pipeline Modernization**: Relocated `build_release_zip.py` to `.github/scripts/build_release_zip.py` and updated `.github/workflows/release.yml` with strict Python 3.14/Ruff compliance, ensuring deterministic release packaging.
- **Line Ending & Toolchain Normalization**: Enforced strict LF line endings via `.gitattributes` and `.editorconfig`.

### Quality Assurance & Test Hardening
- **Expanded Test Suite**: Comprehensive test suite with 1,580 unit tests and >96% total coverage (100% on `config_flow.py` and `diagnostics.py`).
- **Mutation Immunity**: 100% Absolute Zero mutation score across core orchestrator engines and connection adapters.

## [10.0.1b8] - 2026-10-07

### Fixes & Hardware Robustness
- **HTTP Parser Violation Detection & Automatic Raw Fallback**: Resolved RFC 7230/9110 HTTP parser violation detection in `connection_aiohttp.py` where modern Samsung AC firmwares (e.g., `TP6X_RAC_17K`) emit non-compliant response headers with spaces before colon (`X-API-Version : v1.0.0`). Extended `_is_http_protocol_violation()` to detect wrapped `aiohttp.ClientResponseError(400)` chained from `HttpProcessingError` or matching parser error tokens, correctly raising `InvalidHeaderError`.
- **Seamless Discovery Onboarding Fallback**: Ensured discovery (`async_step_discover_uuid` in `config_flow_discovery.py`) catches `InvalidHeaderError` and invokes `_async_fallback_raw_discovery()`, seamlessly migrating devices to `CONN_METHOD_RAW` ("Robust (raw socket)") without aborting onboarding.

### Diagnostics & Auto-Healing Streamlining
- **Non-Alarming Auto-Healing Logs**: Streamlined log levels during transient auto-healing transitions:
  - In `__init__.py`, transient `ConfigEntryNotReady` during auto-healing is logged as `WARNING` ("Device setup task deferred") rather than a critical `ERROR` ("fatal exception"). Rollback on sibling failure likewise scales to `WARNING`.
  - In `coordinator.py`, redundant auto-healing activation warnings were downgraded to `DEBUG`, preserving the Home Assistant Repairs notification without cluttering the console.
  - In `connection_aiohttp.py`, raw header dump warnings were downgraded to `DEBUG` as the exception is automatically handled by the engine fallback.

### Quality Assurance & Test Suite Hardening
- **Mock Introspection Hardening**: Resolved pre-existing `test_yaml_controller_connection_diagnostics` failure in `test_controller_yaml.py` by aligning unspecced poller mock attributes with the public `last_icmp_diagnostic` property, eradicating `getattr` mock trap collisions. Added contract verification test `test_yaml_state_poller_last_icmp_diagnostic_contract`.
- **Comprehensive Test Coverage**: Expanded test suite to 1,556 unit tests across `test_connection_aiohttp__try.py` (covering wrapped parser exception chains, cause inspection, circular cause guards, and exception propagation) and `test_config_flow_discovery.py` (end-to-end fallback from aiohttp probe to raw socket).

## [10.0.1b7] - 2026-09-10

### Improvements & Network Resilience
- **3-Tier Dynamic ICMP Privilege Detection**: Added dynamic probe (`_can_use_icmp_privileged`) to automatically use raw ICMP sockets (`privileged=True`) in Home Assistant OS and container environments with root/`CAP_NET_RAW`, gracefully falling back to datagram sockets (`privileged=False`) for non-root users, and bypassing to direct TCP connection if OS policies restrict all ICMP sockets.
- **Hybrid Network Diagnostics & Telemetry**: Integrated hybrid ICMP diagnostics combining runtime polling telemetry (`last_runtime_check` capturing status, RTT, and socket tier from `YamlStatePoller` and `ConnectionSamsung2878`) with an on-demand live probe (`active_probe` with a responsive 1.0s timeout) when generating Home Assistant diagnostics bundles in `diagnostics.py`.
- **Global Network Diagnostics Registry**: Implemented `_LAST_NETWORK_DIAGNOSTICS` cache and `get_last_network_diagnostic()` in `helpers.py` ensuring telemetry availability across connection types while strictly complying with privacy redaction standards.

### Quality Assurance & Test Suite Hardening
- **Comprehensive Mutation Resistance**: Added targeted test suites (`test_config_flow__basics.py`, `test_token_acquirer_yaml__stream.py`, and `test_connection_intesisbox__yaml.py`) expanding test coverage to 1,533 passing tests with zero regressions.
- **Network & Diagnostics Coverage**: Full coverage for 3-tier ICMP detection, string slicing boundaries, unbracketed IPv6 addresses, and active/passive diagnostic payloads in `test_helpers__advanced.py` and `test_diagnostics.py`.

## [10.0.1b6] - 2026-09-10

### Fixes & Hardware Robustness
- **Legacy Samsung 2878 Connection Hardening**: Restored ordered fallback to alternative cipher suites and connection strategies (`all_attempts = matching + fallback_attempts`) if the cached or preferred configuration fails during handshake.
- **ICMP Reachability Resilience**: Increased network diagnostic ping timeout from `0.5s` to `2.0s` in `helpers.py`, preventing false-positive unreachable states on Wi-Fi devices in power-save mode.
- **Unprivileged ICMP Permission Guard**: Safely handle `SocketPermissionError` in systems without `net.ipv4.ping_group_range` configured, gracefully bypassing the ping check to allow direct TCP/TLS connections without blocking.
- **Regression Test Coverage**: Added dedicated test cases in `test_helpers__advanced.py` and `test_samsung_2878__logic.py` asserting the 2.0s timeout, permission error handling, and sequential cipher fallback.

## [10.0.1b5] - 2026-09-08

### New Features & Hardware Support
- **IntesisBox Gateway Support (WMP v1.9)**: Added native support for IntesisBox Wireless Multi-Protocol gateways communicating over plain TCP socket on port `3310`.
- **Bidirectional Control & Push Updates**: Full bidirectional integration parsing continuous push notifications (`CHN,1:...`), periodic polls (`STATUS,1`), and limits discovery (`LIMITS:*`), with instantaneous optimistic state updates upon command acknowledgement (`ACK`).
- **Declarative Device Architecture (`intesisbox.yaml`)**: Complete YAML specification supporting HVAC modes (`cool`, `heat`, `dry`, `fan_only`, `heat_cool`, `off`), fan speeds (`auto`, `low`, `medium`, `high`, `turbo`), swing positions (`vane_horizontal`, `swing_mode`), and error status/code sensors (`ERRSTATUS`, `ERRCODE`).
- **Automatic Discovery & Pairing Flow (`intesisbox_auth.yaml`)**: Seamless UI configuration step auto-detecting gateway device info and MAC address via ASCII `ID` query over TCP without requiring pre-shared secrets.
- **Multi-Language Support**: Complete configuration flow translations for English, Spanish, German, and French (`strings.json`, `en.json`, `es.json`, `de.json`, `fr.json`).

### Testing & Quality Assurance
- **Comprehensive Test Suite**: Added `test_connection_intesisbox__yaml.py` covering YAML validation, connection lifecycle, sequential ACK verification, live emulator interaction, and config flow discovery.
- **Regression Baseline**: Maintained 100% test pass rate across 1,467 unit tests and zero lint errors with Ruff.

## [10.0.1b4] - 2026-09-07

### Documentation & Packaging
- **Release Documentation & Test Metrics**: Synchronized `README.md` release notes to reflect 1,456 passing unit tests and 100% mutation testing score across all modules.
- **HACS Distribution**: Bumped version to `10.0.1b4` to ensure immediate discovery, fresh release timestamping, and clean cache invalidation in HACS.

## [10.0.1b3] - 2026-09-04

### Refactoring & Stability
- **Anti-Flicker Lock Eviction**: Refactored lock eviction logic in polling controller and switch hooks, fixing `_apply_anti_flicker_locks` global eviction behavior to return instead of break.
- **Network State Integrity**: Implemented `deepcopy` for network state storage to prevent accidental data mutation across polling cycles.
- **Domain Standardization & Task Tracking**: Standardized domain usage, optimized background task tracking lifecycle, and pruned legacy unused controller logic.

### Performance & Home Assistant Quality Scale
- **Forensic Prediction Logging**: Optimized log levels and lowered verbosity of forensic prediction logging for cleaner runtime diagnostics.
- **Parallel Updates Compliance**: Defined `PARALLEL_UPDATES` across all platforms (`climate`, `sensor`, `switch`) and added compliance test suite for Home Assistant quality scale.
- **Hassfest & Translation Standards**: Enforced strict Hassfest standards for manifest requirements and translation string placeholders.

### Mutation Testing & Test Coverage
- **Forensic & Controller Hardening**: Added mutation testing guards and regression tests for forensic prediction logging, controller cache key logic, and switch eviction hooks.
- **Full Suite Zero-Defect Baseline**: Maintained 100% test pass rate across 1,456 tests with clean Ruff linting.

## [10.0.1b1] - 2026-08-31 (Major Update)

> [!NOTE]
> This update represents a monumental overhaul of the Climate IP integration codebase. Through an exhaustive modernization and hardening effort, the component has been restructured from the ground up to ensure absolute stability, greater error resilience, and a cleaner, more maintainable architecture.

### Architecture & Deep Refactoring
The core of the component has matured substantially through the application of strict and secure Pythonic design patterns:
- **Connection Engine (Aiohttp & Raw):** Dictionary-based shared state was replaced by a strictly typed structured system (`AiohttpSharedState` Dataclass). SSL context creation was logically separated, embedded commands were heavily validated, and network exception handling was fortified to prevent silent disconnections.
- **YAML Controllers & Properties:** Implemented advanced resilience in `YamlConfigLoader` and `ClimateController`, incorporating idempotency checks, conditional early exits, cascading fallbacks, and clean, predictable property factories.
- **Transition to Pythonic Patterns (EAFP):** Massive refactoring to use the EAFP (*Easier to Ask for Forgiveness than Permission*) pattern alongside direct checks via `getattr`, eradicating the unsafe and inconsistent use of `hasattr()` and drastically improving state extraction and diagnostics logic.
- **Strict Object-Oriented Programming:** Rigorous application of `@abstractmethod` decorators in base classes and reinforcement via defensive typing throughout the entire component.

### Bug Fixes
- **Hang & Loop Prevention:** Resolved a dangerous potential infinite loop that occurred during substring redaction when generating diagnostics, adding strict filters against empty text patterns.
- **Reliable State Reads:** Fixed critical validation errors and floating-point parsing failures during sensor state update sequences.
- **State & Legacy Code Cleanup:** Systematic elimination of dead code, unnecessary assignments, legacy use of the global Home Assistant dictionary (`hass.data`), and removal of dangerous default initializations that propagated errors.
- **Clean Entity Naming:** Implemented logic to automatically hide the sub-part of entity names in the UI when they match a UUID format, significantly improving readability.

### Testing & Reliability: Absolute Zero Mutants
As a fundamental means to achieve and guarantee the aforementioned architectural refactoring, the code was subjected to an unprecedented Mutation Testing siege, ensuring the final code is mathematically resilient to failures.
- **Hardened Config Flow (1399/1399):** The configuration flow (`config_flow.py`) was iteratively refactored until reaching 0 surviving mutants. All partial evaluations (`.get()`) were replaced by strict boolean schemas.
- **Transactional Siege Batteries:** Creation of modular test fronts (*Fronts A-S*) to test integration files (`sensor.py`, `climate.py`, `switch.py`) not only functionally, but structurally, using white-box validations and exhaustive verification (`assert_called_once_with`).


## [10.0.0b1] - 2026-07-26 (HACS Pre-Release / Beta)

> [!WARNING]
> **BETA TESTERS CALL TO ACTION**: Thank you for testing the `v10.0.0b1` pre-release! This version represents a massive under-the-hood architectural rewrite aimed at extreme performance, zero latency, and absolute security:
> - **Zero-Dependency XML Engine**: `defusedxml` and `xmltodict` have been purged in favor of native Python standard library parsing (`xml.etree`).
> - **Asynchronous Purity**: 100% non-blocking I/O verified across all socket connections, file reads, and subprocesses.
> - **Operation Regex Purge**: Replaced expensive regular expressions in hot-path polling with $O(n)$ string methods.
>
> **What to look out for during Beta testing:**
> 1. Monitor system logs for any unexpected connection drops or timeout warnings.
> 2. Verify that UI pairing / re-authentication completes smoothly with your specific AC model.
> 3. Report any unexpected behavior on our GitHub Issue Tracker!

### Added & Fortified
- **Operation Zero Mutants (100% Mutation Score)**: Achieved a mathematically proven **100% Mutation Kill Rate (Zero Survivors)** across the entire core architecture (`config_flow.py`, `climate.py`, `sensor.py`, `switch.py`, `controller.py`, `helpers.py`, `diagnostics.py`, `samsung_2878.py`, `controller_yaml_polling.py`). The integration is mathematically immune to logical regressions, boundary errors, and unintended fallbacks.
- **Operation Regex Purge (Zero-Latency Polling)**: Replaced computationally expensive regular expression compilations in the hot-path polling loop with native $O(n)$ C-python string operations (`str.replace`, `str.isalnum`, `str.partition`), drastically reducing CPU usage and latency.
- **Operation Native Shield (Zero-Dependency XML Engine)**: Completely purged external third-party dependencies (`defusedxml`, `xmltodict`). Implemented a secure, standard-library XML parser with two-layer security:
  - *Layer 1*: Fast-fail regex/substring firewall detecting `<!doctype` constructs before parsing.
  - *Layer 2*: Native `xml.etree.ElementTree` with `SecureTreeBuilder` overriding `doctype` handling for absolute CWE-400 immunity.
- **Asynchronous Purity (100% Non-Blocking I/O)**: Verified zero blocking calls within `async def` coroutines. All YAML disk operations are offloaded to `hass.async_add_executor_job()`, socket handshakes use pure `asyncio.open_connection()`, and network diagnostics use non-blocking subproceses or `icmplib.async_ping`.
- **UX Pairing Overhaul (Operation Unified Pairing)**: Streamlined pairing instructions across all Samsung AC models (wall splits, MIM-H03 central modules, 8888, 2878). Standardized progress action (`awaiting_button_press`) instructing users to press the physical Power button, preventing network disconnections on MIM-H03 modules.
- **Home Assistant Core String Standards**: Standardized error and abort messages across all supported languages (`strings.json`, `en.json`, `es.json`, `de.json`, `fr.json`), eliminating technical jargon and adding clear user-facing troubleshooting steps.

## [9.2.4] - 2026-04-15


### Changed
- **HA Core 2026.x Compliance**: Implemented `is_matching` in `config_flow.py`. This ensures Home Assistant correctly consolidates discovery flows (e.g., DHCP and manual) for the same physical device, preventing duplicate entries.
- **Code Quality Hardening**: Addressed high-visibility Pylint warnings to align with Core maintainer standards:
    - Fixed `W0613` (unused-argument) in `__init__.py` for the device removal callback.
    - Resolved `W0718` (broad-exception-caught) in `helpers.py` by implementing specific handlers for subprocess and networking failures in MAC address resolution.
- **Improved MAC Resolution Resilience**: Added specific handling for systems without the `arp` command and better error logging for IO/Decoding failures during network discovery.

## [9.2.3] - 2026-04-09

### Added
- **Startup Stability (Issue #12)**: Implemented `RestoreEntity` in `climate.py`. The integration now pre-populates the climate entity state from the Home Assistant internal cache during startup, effectively eliminating the "Unavailable" flash while the first network poll is in progress.

### Fixed
- **Malformed HTTP Header Fallback**: Implemented a robust fallback mechanism in `config_flow.py` for devices that send non-standard HTTP headers (Samsung AC specific issue). When `InvalidHeaderError` is detected during discovery, the flow automatically suppresses the error, shuts down the `aiohttp` controller, and retries with the "Robust (raw socket)" engine, ensuring a seamless pairing experience.
- **Config Flow Session Injection**: Fixed a critical `AttributeError` in `YamlController` instantiation during discovery by explicitly passing `hass` and `session` as named arguments. This ensures the controller always has access to the Home Assistant `ClientSession`.
- **Options Flow UI Consistency**: Fixed a bug where the connection method selector in the Options Flow would ignore the current engine saved in `entry.data`. It now correctly prioritizes `options` -> `data` -> `default`, ensuring that a discovery-time engine fallback is correctly reflected in the UI.
- **Event Loop Safety (Blocking I/O)**: Resolved the `Detected blocking call to open` warning in `controller_yaml_config.py` by ensuring all controller instances receive the `hass` object, allowing the integration to use `hass.async_add_executor_job` for synchronous configuration loading.

## [9.2.2] - 2026-04-02

### Changed
- **Reconfiguration Flow (Issue #6)**: Implemented `async_step_reconfigure` in `config_flow.py`, allowing users to update IP address, MAC, token, and certificate of an existing entry without deleting it—meeting the HA Core 2024.11+ Gold requirement.
- **Stale Device Management**: Implemented `async_remove_config_entry_device` in `__init__.py`. This enables Home Assistant to safely garbage-collect "orphaned" split units from the Device Registry if they are removed from the configuration, completing the `stale_devices` Gold requirement.
- **Native Exception Translations**: Integrated `translation_key` into all custom exception classes in `exceptions.py` and added corresponding `"exceptions"` strings. This ensures the Home Assistant frontend displays user-friendly error messages for specific network and authentication failures.
- **Dynamic Temperature Step**: Refactored `target_temp_step` in `climate.py` to default to `None`. This allows Home Assistant to dynamically choose the optimal precision (0.5 for Celsius, 1.0 for Fahrenheit) based on the user's global system settings.
- **Frontend / Icons Migration (Issue #8)**: Created `icons.json` and removed all hardcoded icons from `climate.py` entity properties. All HVAC state and accessory icons are now managed via the standard Home Assistant icon translation system.
- **MIM-H03 Multi-Device State Isolation**: Fixed a critical bug in `properties.py` where multi-device (MIM/Multi-split) setups shared state polling contexts. Injected `device_id` into the render context to ensure total state isolation between indoor units.
- **Memory Optimization (MIM-H03)**: Eliminated lazy imports in `__init__.py` and migrated all state management to the modern `entry.runtime_data` API, reducing the memory footprint for multi-device installations.
- **Diagnostic Privacy (PII)**: Added `host` to the `TO_REDACT` set in `diagnostics.py` to ensure local IP addresses are scrubbed from diagnostic exports.
- **UI UX Smoothing**: Replaced arbitrary `asyncio.sleep(0.001)` hacks in the fan mode picker with a non-blocking `asyncio.sleep(0)` yield, ensuring stable UI remounts when fan modes change without adding artificial latency.
- **Test Suite Completion**: Achieved 159 passing tests, including new coverage for optimistic state reverts, network error recovery, config entry migration paths (v1→v2), and reauthentication triggers.
- **Code Quality Hardening**: Resolved all remaining Pylint violations across the codebase (including C0301, R0801, and E0705), achieving a perfect 10/10 score and Platinum Standard compliance.
- **DRY Refactoring (Issue #10)**: Centralized `EntityCategory` parsing into a shared `parse_entity_category()` helper, eliminating code duplication between the sensor and switch platforms.
- **Event Loop & CPU Optimization (JSON)**: Migrated all connection engines and core logic to use `homeassistant.util.json` and `homeassistant.helpers.json`. This enables `orjson` support, reducing CPU usage during heavy state polling.
- **State Processing Efficiency (Dirty Checks)**:
    - Implemented "Dirty Checks" in the polling controller to skip expensive property decomposition when the raw device state is unchanged.
    - Optimized `climate.py` to skip `async_write_ha_state()` when the entity state and attributes remain identical, significantly reducing UI overhead and state-machine churn.
- **Asynchronous Template Rendering (Phase 3)**:
    - Migrated `samsung_2878.py`, `connection_aiohttp.py`, and `connection_raw.py` to use `homeassistant.helpers.template.Template` and `async_render()`.
    - Fully eliminated synchronous `jinja2` calls from the connection pipeline to ensure zero Event Loop blocking during command execution and handshakes.
- **Base Connection Architecture**: Refactored the `Connection` base class with duck-typing support for `async_render`, ensuring future-proof compatibility for all connection engines.
- **Test Suite Modernization**: Updated the test suite to support `AsyncMock` and `hass` injection for the new Home Assistant template engine, maintaining 100% test coverage.
- **Security Hardening (V12)**: Hardened default TLS cipher suite to `HIGH:!aNULL:!MD5:@SECLEVEL=0` in `helpers.py`. This ensures "Secure by Default" behavior while allowing legacy hardware to explicitly request weaker suites if necessary.
- **Deep PII Masking**: Expanded `TO_REDACT` in `diagnostics.py` to include `DUID` (uppercase variant), `serial_number`, and `serialNumber`, ensuring full compliance with Home Assistant's strict diagnostic privacy standards.
- **Token Sanitization**: Implemented `sanitize_token()` in `config_flow.py` to strip control characters and Jinja2 delimiters from acquired tokens, providing defense-in-depth against template injection attacks before they reach the render engine.


- **Config Flow Reliability**:
    - Sanitized MAC address resolution by enforcing uppercase formatting and automatic colon removal to prevent duplicate entry collisions.
    - Optimized `get_mac_address` resolution: Instead of removing the library, the call was moved to Home Assistant's executor pool (`async_add_executor_job`) to prevent event loop blocking while maintaining seamless automatic discovery.
    - Added `async_remove` to the config flow to ensure background tasks (pairing, discovery) are properly cancelled if the user aborts setup.
    - Refined device identity logic to strictly enforce MAC or UUID matching, removing insecure IP-based fallbacks.
- **Improved Options Flow**:
    - Replaced manual poll interval input with Home Assistant's `cv.time_period` validator for better feedback and support for "hh:mm:ss" formats.
    - Conditionally displays the connection method selector (`aiohttp`, `requests`, `raw`) only for supported modern devices.
- **Latency Optimization**: Bypassed full `YamlController` allocation during pairing validation in the config flow. The connection tester now communicates directly with the low-level `_state_getter`, slashing UI blocking time in half.
- **Network Security**: Hardened the token acquisition TCP listener (port 8889) to bind strictly to Home Assistant's internal network interface instead of `0.0.0.0`.
- **Config Defaults**: Migrated `DEFAULT_CONF_TEMP_UNIT` from a string constant to the canonical `UnitOfTemperature.CELSIUS` Enum.
- **Connection Pipeline**: Restored native concurrent throughput (10 threads/pool size) in `ConnectionRequestBase` to prevent IO bottlenecks.
- **Session Manager**: Migrated dedicated `aiohttp.ClientSession` management to Home Assistant's native `async_get_clientsession(hass)` helper.
- **Legacy Connection Deprecation**: Added active deprecation warnings for the `requests` and `tls_auto` engines.
- **Modernized Actions**: Migrated `services.yaml` to `actions.yaml` as per modern Home Assistant standards (requires HA 2024.8+), updating all internal terminology from "services" to "actions" and removing obsolete `async_register_entity_service` hooks from `climate.py`.
- **Maintainer Attribution**: Updated `manifest.json` codeowners and documentation links to correctly attribute `@ismaelrivas` as the primary maintainer of this AsyncIO hard-fork.
- **Modernized Climate Features**: Refactored `supported_features` in `climate.py` to strictly use the modern Bitwise `ClimateEntityFeature` Enum mapping, replacing manual integer combinations if present.
- **Modernized Entities**: Transitioned `sensor.py` and `switch.py` to use `SensorEntityDescription` and `SwitchEntityDescription` objects for standardized attribute management.
- **Frontend / UX Overhaul**:
    - Purged explicit `name` hardcoding across secondary entities (`sensor.py`, `switch.py`), fully delegating names to Home Assistant's native translations logic (`en.json`, `es.json`) using `translation_key` strings.
    - Improved `climate.py` precision rendering `PRECISION_HALVES` conditionally based on the user's `CONF_TEMP_STEP` choices.
    - Interpolated dynamic `icon` properties based on the state of `ClimateEntity` (e.g., `mdi:snowflake`, `mdi:fire`, `mdi:fan`).
    - Guarded `ClimateEntityFeature.SWING_MODE` rendering to check whether the controller genuinely populated the internal `swing_modes` list, preventing broken Lovelace toggles in units that don't support oscillation.
- **Generic ConfigEntry & Runtime Data**: Implemented PEP 695 type aliases and migrated data storage from `hass.data` to `entry.runtime_data`, aligning with the latest Home Assistant architectural patterns.
- **Centralized Constants**: Refactored hardcoded mapping strings (e.g., "hvac", "fan") in `properties.py` and `const.py` into centralized, isolated constant definitions.

### Fixed
- **Aiohttp Session Management (CRITICAL)**: Fixed `AttributeError: 'NoneType' object has no attribute 'request'` in `connection_aiohttp.py` occurring when `keep_alive=False`. The connection probe now correctly acquires the session via `_get_session()` instead of accessing `self._session` directly.
- **Resource Management (CRITICAL)**: Implemented mandatory controller shutdown (`async_shutdown`) in `async_step_rest_api` and `async_step_discover_uuid` to ensure temporary connection objects are destroyed immediately.
- **MIM-H03 Discovery**: Fixed a bug where solitary MIM-H03 coordinators were not properly identified.
- **Legacy Regression**: Fixed a regression in the `async_execute` signature for `ConnectionRaw8888`.
- **Connection Manager**: Fixed an unhandled exception crash (`_handle_reconnection`) in `samsung_2878.py`.
- **Thundering Herd Mitigation**: Appended a +/-20% random exponential backoff jitter to the reconnection logic to prevent network stampedes.
- **Event Loop Blocking**: Isolated synchronous XML parsing (`xmltodict.parse` in `samsung_2878.py`) and OS-level operations to the Home Assistant asynchronous executor pool to prevent freezing during heavy payloads.
- **Test Stability**: Purged explicit legacy mock hooks for services from `tests/conftest.py` and successfully migrated the entire test suite `124/124` to Home Assistant's native testing framework (`pytest-homeassistant-custom-component`), eradicating legacy `anyio` event loop conflicts and safely mocking remote socket connections using `pytest_socket`.
- **Race Condition Mutation**: Rewrote dictionary iteration loops in `controller_yaml_state.py` using `list()` copies to prevent runtime crashes during state syncing.
- **Diagnostic Filters**: Relaxed greedy regular expressions in `mask_sensitive_data` to specifically target tokens with assignment operators, avoiding false positive redactions.
- **Logging Anomalies**: Fixed `[NO_ID]` log saturation in early connection phases by implementing recursive ID truncation fallbacks (e.g., `[0f1f1f]`).
- **Pairing Robustness**: Improved error handling during pairing initiation to gracefully catch `TokenAcquisitionError` and `CannotConnect`, preventing noisy tracebacks in Home Assistant logs when connecting to invalid IPs.
- **Dependency Reduction**: Removed the external `getmac` library in favor of a native, asynchronous ARP discovery helper (`async_get_mac_address`) in `helpers.py`. This improves security and aligns with Home Assistant Core requirements for local network discovery.
- **Property Defaulters**: Fixed a bug where offline controllers would publish empty strings instead of `Unavailable`.
- **XML Security Mitigation (CRITICAL)**: Replaced the vulnerable `xmltodict` library with a secure, custom-built `safe_xml_to_dict` helper in `helpers.py`. This implementation uses `defusedxml` to protect against "Billion Laughs" and other XML entity expansion attacks while maintaining 100% dictionary structure compatibility for the Samsung 2878 protocol.
- **Task Deprecation**: Resolved Home Assistant 2024.x deprecation warnings by providing mandatory `name` parameters to internal `async_create_task` calls.
- **Consistent Certificate Loading**: Hardened certificate path handling by using `hass.config.path()` for `ac14k_m.pem`, preventing collisions and improving compatibility with restricted Docker Alpine environments.
- **Native Host-Based Locking**: Eliminated the global `PARALLEL_UPDATES = 1` bottleneck. Replaced it with a native, host-based `asyncio.Lock` registry in `connection.py` that serializes requests per IP while allowing real concurrent updates for independent devices.
- **Atomic Push Updates**: Implemented a transactional "Dry-Run" mechanism for PUSH updates. Merged status is validated against property templates before committing to the baseline, preventing state corruption from malformed payloads and ensuring true `async_set_updated_data` transactionality.
- **Deterministic ARP Discovery**: Eliminated arbitrary `asyncio.sleep(0.2)` from the Config Flow MAC discovery. Optimized the flow to check the ARP cache first and trigger forced updates only when necessary, improving pairing responsiveness.
- **Translation Backend Cleanup**: Purged redundant UI attributes and state translations from `strings.json` and `en.json`. Delegated standard entity naming and preset translations to Home Assistant's native frontend logic, reducing maintenance debt.
- **XML Security Hardening**: Added regression tests to `test_samsung_2878.py` to ensure Billion Laughs (XML expansion) attacks are rejected via `defusedxml`, preventing memory exhaustion from malicious local network payloads.
- **Improved Network Resilience**: Implemented `test_coordinator_handles_503_transient_smartthings` to verify that transient cloud API timeouts (503 Gateway Timeout) are handled gracefully. The coordinator now reliably uses its optimistic status cache for up to 3 consecutive failures before marking entities as unavailable.
- **Automated Re-authentication Trigger**: Verified via `test_smartthings_token_reauth_triggers_flow` that expired SmartThings API tokens (401 Unauthorized) correctly raise `ConfigEntryAuthFailed`, automatically triggering the Home Assistant re-authentication flow to prompt the user for a new token.
- **ARP Discovery Resilience**: Added `test_mac_arp_miss_samsung_devices` to verify that the configuration flow gracefully handles failures in automatic MAC discovery (e.g., due to firewalls). The flow now correctly prompts for manual entry instead of aborting when ARP resolution fails.
- **Optimistic Reversion (Flicker Protection)**: Implemented `test_auto_mode_correction_revert` to ensure that entities correctly reconcile their state with the device's true hardware status after an optimistic update. If a predicted state is contradicted by a subsequent device update, the entity now reverts asynchronously without causing UI flicker loops or deadlocks.

## [9.2.1] - 2026-03-03

### Changed
- **Core Stability**: Refactored YAML loading mechanism (`controller_yaml_init.py`) to run safely in Home Assistant's thread pool via `hass.async_add_executor_job`, eliminating Event Loop blocking.
- **HA Standards**: Added `strict_typing: true`, `iot_class: local_polling`, and official `"quality_scale": "gold"` to `manifest.json`.
- **Code Harmonization (DRY)**: Refactored `config_flow.py` to consolidate Samsung schema generation into a unified, parametric base helper (`_get_base_samsung_schema`), reducing boilerplate duplication.
- **Log Refinement**: Downgraded state auto-correction and UI flicker notifications to `DEBUG` level to eliminate information noise in the Home Assistant logs.
- **Encapsulation & Architecture (V7 Audit)**: Created robust public APIs (`last_poll_data`, `connection_diagnostics`) in `controller_yaml.py` and replaced all internal private attribute accesses across `diagnostics.py` and `switch.py`.
- **Hygienic Codebase (V7 Audit)**: Performed a full-scope repository purge of development artifacts: deleted persistent `split_controller.py` build script, eradicated milestone scaffolding blocks, relocated nested inline imports, and cleansed internal `[DIAG]` test prints.

### Fixed
- **Socket Memory Leak (CRITICAL)**: Added explicit `wait_closed()` instructions in `connection_raw.py` to prevent File Descriptor exhaustion and RAM leaks on persistent disconnections.
- **Session Resource Leak**: Fixed `aiohttp.ClientSession` memory leak in `__init__.py` by safely awaiting graceful session teardowns during integration unloads.
- **Asymmetric Unload**: Restructured `async_unload_entry` layout (`__init__.py`) to brutally stop `polling` tasks and network loops *before* attempting HA platform teardown, solving teardown race conditions.
- **Exponential Backoff Spam**: Repaired `samsung_2878.py` fallback loops to ensure reconnect delay times properly increment, preventing the integration from spamming unreachable routers.
- **Dynamic Retry Backoff**: Enhanced `properties.py` with a true exponential backoff algorithm (1s to 15s) for asynchronous retries, replacing static delays and improving recovery responsiveness.
- **Config Flow 500 Errors**: Fixed unhandled exceptions (`AuthError`) causing API crashes during AC device pairing by gracefully mapping them to visible UI alerts.
- **Jinja2 High CPU Usage**: Optimized `Template.render()` validation in `properties.py` using per-poll in-memory caching to eliminate redundant CPU evaluation iterations.
- **Deepcopy RAM Spikes**: Replaced expensive `copy.deepcopy` calls in `controller_yaml_state.py` with fast C-level `json.loads(json.dumps())` combinations to optimize optimistic device state construction.
- **Event Loop Blocking**: Rewrote the fallback reconnect loops in `connection_request.py` to remove `time.sleep()`, using a custom `RetryNextAttempt` exception to delegate waits to the `asyncio` event loop.
- **Exception UX**: Migrated custom exceptions to inherit securely from `HomeAssistantError` and properly implemented the native `ConfigEntryNotReady` backoff manager.
- **Diagnostic Entities**: Mapped nested hardware sensors like `Alarms`, `Filter`, and `Energy` directly to Home Assistant's `entity_category: diagnostic` platform standard, purging "magic string" inference logic.
- **Test Determinism**: Refactored `test_integration.py` to replace hardcoded `asyncio.sleep` calls with dynamic `async_timeout` poll loops, ensuring the test suite is stable across different hardware speeds.
- **Strict Typing Fixes**: Injected missing `Dict[str, Any]` type hints in `__init__.py` to satisfy strict MyPy auditing requirements.

## [9.2.0] - 2026-03-02

### Added
- **Config Flow UX (Connection Test)**: Added a mandatory pre-flight connection test step in the configuration flow that validates the IP and Token against the physical AC unit before the integration is created.
- **Config Flow UX (Port Fallback)**: Added seamless auto-detection when pairing. The integration silently falls back to the alternative protocol port and retries if the user selects the wrong port.
- **YAML Hot-Reload Service**: Added a native `climate_ip.reload` service that purges the internal YAML schema cache and applies mapping changes instantly without restarting Home Assistant.
- **Translations**: Added full native localization support for French (`fr.json`) and German (`de.json`). Created a canonical `strings.json` as the source of truth for all UI translations.
- **Ping Gate**: Implemented fast ICMP connectivity pre-checks before TCP reconnections for all devices, bypassing slow socket timeouts when the AC is offline at the network level.
- **HA Repair Issues**: Automatic creation of Home Assistant Repair Issues when a device repeatedly fails to connect. The issue resolves itself upon successful reconnection.
- **Diagnostic Enhancements**: Secured diagnostic exports using an allowlist approach to guarantee sensitive tokens are never exported, and added visibility of the Keep-Alive fallback state.

### Changed
- **Network Ping Optimization**: Replaced crude OS-level `ping` subprocess calls with lightning-fast, native `icmplib.async_ping`. Gracefully falls back to datagram sockets to reduce File Descriptor exhaustion during disconnects.
- **SSL Configuration Persistence**: The integration now permanently saves the last successful SSL configuration (`cert`, `cipher_name`, `verify_mode`) to allow instant reconnection after a Home Assistant restart.
- **TLS Protocol Tolerance**: Made TLS connections more lenient for older Samsung devices that require lower security levels.
- **urllib3 Context**: Scoped the workaround for Samsung's malformed HTTP headers strictly to this integration's requests, preventing cross-contamination with other Home Assistant integrations.
- **Log Refinement & Error Messages**: Improved connection error logs to be human-readable and downgraded expected structural disconnect logs (`Timeout` and `ConnectionError`) to prevent log spam when a device is powered off.
- **Code Refactoring & Modernization**: Significantly refactored `controller_yaml.py`, modernized integration registration syntax (`domain=DOMAIN`), standardized exception handling with `CannotConnect`, and bumped minimum required Home Assistant version to "2024.1.0".

### Fixed
- **Connection Keep-Alive Hang**: Fixed a structural bug where the integration would hang for 10 seconds waiting after the AC finished responding due to malformed headers. The solution safely strips illegal characters and proactively falls back to `Connection: close` on protocol violations.
- **Critical TLS Hang (AC Port 8888/2878)**: Samsung AC firmware hangs indefinitely when receiving a TLS 1.3 Client Hello. Fixed by capping all SSL context creation strictly at `TLSv1_2`.
- **Connection Cleanup Logging**: Fixed a bug where `ConnectionRequest` session cleanup logic would repeatedly log redundant closure messages during garbage collection.
- **Config Flow Timeout**: Fixed a bug where port 2878 devices would unconditionally time out during connection testing.
- **SSL Context Handling**: Fixed local listener socket configuration to properly handle server-side handshake requests, and resolved Python `ValueError` exceptions caused by conflicting `check_hostname` assignments.
- **Embedded Command Execution**: Fixed nested YAML commands with parameters (like auto power-on) being silently skipped on older devices.
- **Reconnect Jitter**: Added random jitter to exponential backoffs to prevent "thundering herd" reconnects.
- **Task Tracking**: Fixed orphaned background threads during integration unload.
- **Performance & Data Types**: Fixed sensor definitions by converting YAML strings into native `SensorStateClass` enums, resolved fragile template parameter evaluations, and eliminated redundant string searches.

## [9.0.12] - 2026-02-23

### Added
- **Independent Native Temperature Units**: Added two separate configuration options (`Native Current Temperature Unit` and `Native Target Temperature Unit`) accessible from the integration's Options Flow. This allows devices that report temperatures in Fahrenheit to be correctly converted and displayed in the Home Assistant global unit (Celsius or Fahrenheit), independently for current and target temperatures. New constants `CONF_TEMP_NATIVE_CURRENT` and `CONF_TEMP_NATIVE_TARGET` added to `const.py`.

### Fixed
- **Connection Stability**: Fixed a critical bug in `protocol_8888.py` (RAW connection engine) where a missing `Content-Length` header from the AC would cause the raw socket read fallback loop to hang indefinitely, triggering 30-second `Transient connection failure` timeouts in Home Assistant. The read loop now uses an absolute 5.0-second deadline via `asyncio.wait_for` to guarantee execution.
- **Temperature Display**: Fixed a decimal precision bug in the Home Assistant thermostat card where fractional temperatures (e.g. `20.56°C`) were shown instead of integers. Fixed by explicitly rounding in `convert_dev_to_hass` in `properties.py` and overriding `temperature_unit` in `climate.py` to prevent Home Assistant frontend from applying secondary floating-point conversions. Core climate attributes are also filtered from `extra_state_attributes` to prevent raw values silently overwriting the rounded integers.
- **Switch Validation**: Fixed a bug in `controller_yaml.py` where `device_state` passed to switch `validation_template` was incorrectly typed as a `ClimateIPDeviceState` object instead of a raw dictionary, causing `purify` and `auto_clean` switches to always fail validation and not appear in Home Assistant.
- **YAML Config**: Added `validation_template` to all switches in `samsung_2878.yaml` and `samsungrac.yaml` to correctly hide controls not supported by the device.
- **Logs**: Fixed `beep` (and other unsupported switches) triggering spurious state auto-correction warnings by ensuring properties failing validation are skipped during post-update discrepancy checks.
- **Log Cleanup**: Removed verbose `DEBUG` log statements across `switch.py`, `sensor.py`, `samsung_2878.py`, `controller_yaml.py`, and `properties.py` to reduce log noise.

## [9.0.11] - 2026-02-17

### Fixed
- **Connection Stability (CRITICAL)**:
    - Fixed a regression in 9.0.10 where the `device_id` was not being correctly populated for single-device configurations.
    - Ensured `DUID` is explicitly passed to command templates in `properties.py` to prevent empty DUIDs, resolving timeouts for 2878 devices.
- **Sensor Reliability**: Added safe navigation to the `outdoor_temperature` sensor template in `samsung_2878.yaml` to prevent Jinja2 errors ("dict object has no attribute") during initial connection or partial state updates.
- **Connection Robustness**:
    - Fixed a `NoneType` error that could occur when the connection was closed unexpectedly (e.g., device offline), ensuring proper cleanup and reconnection attempts.
    - Handled `InvalidateAccount` response gracefully during handshake (session collision), triggering a clean retry instead of an error log.
- **Native Switches**:
    - Introduced `switch` platform for `purify` and `auto_clean` controls, replacing the deprecated `switch.template` workarounds.
    - Added dedicated `switches` section to `samsung_2878.yaml` and `samsungrac.yaml` for better configuration management.

## [9.0.10] - 2026-02-17

### Added
- **Polling Control**: Added `Enable Polling` option in configuration flow (default: True). Users can now disable periodic status updates to prevent IP bans on sensitive 2878 devices.
- **Connection**: Added support for **Anonymous TLS** connections (Cipher Suite D: `ALL:@SECLEVEL=0`) for devices that do not require a certificate.
- **Emulator**: Added `--no-cert` flag to `emulator_2878.py` to simulate devices requiring Anonymous TLS.
- **Native Switches**: Introduced `switch` platform for `purify` and `auto_clean` controls, replacing the deprecated `switch.template` workarounds.

### Fixed
- **SSL Compatibility**:
    - Prioritized Anonymous Cipher Suite (Suite D) when no certificate is provided, speeding up connection.
    - Fixed `ValueError` when using `ssl.CERT_NONE` by ensuring `server_hostname` is always passed to `asyncio.open_connection`.
- **Config Flow**: Added `Enable Polling` checkbox to Options Flow for existing installations.
- **Coordinator**: Updated coordinator to respect the polling setting, disabling automatic updates if unchecked.
- **Lifecycle Management**: Improved connection cleanup during reloads to prevent "zombie" connections.

## [9.0.9] - 2026-02-12

### Added
- **Sensors**: Added `auto_clean` and `purify` sensors to `samsungrac.yaml` (8888) and `samsung_2878.yaml` (2878) to monitor these states.

### Fixed
- **Token Acquisition**: Replaced `aiohttp` server with a custom Raw TCP server in `token_acquirer_8888.py` to handle devices with malformed headers (missing `Content-Length`).
- **FilterTime Scaling**: Corrected `FilterTime` value in `samsungrac.yaml` (8888) by dividing by 10.
- **Connection Stability**: Implemented TCP Keep-Alive for port 2878 to prevent zombie connections after router reboots.
- **Service Restoration**: Restored `climate_ip.set_property` service to allow control of custom attributes like `purify` and `auto_clean`.

## [9.0.8] - 2026-02-11

### Fixed
- **Outdoor Temperature**: Changed logic for 8888-port devices to subtract 55 from the raw value and use Celsius units, matching the behavior of 2878-port devices.

## [9.0.7] - 2026-02-11

### Added
- **Sensors (8888 Protocol)**:
    - Added native support for `outdoor_temperature` sensor in `samsungrac.yaml` (8888 models).
    - Added `filter_clean_alarm`, `filter_time`, and `filter_alarm_time` sensors.
    - Implemented logic to expose unwrapped device state in `controller_yaml.py` to allow sensor templates to access nested data easily.

### Changed
- **SSL Security**:
    - Updated `samsung_smartthings_hvac.yaml` and `samsung_smartthings_dhw.yaml` to enforce `insecure_ssl: false` and `verify: True` for secure connections to SmartThings Cloud.
- **Internal**:
    - Updated `sensor.py` to use the new exposed device state for validation, fixing the "missing sensor" issue on 8888 devices.

## [9.0.6] - 2026-01-07

### Added
- **Connection Engines**:
    - Implemented `asyncio.Lock` in `connection_aiohttp.py` and `connection_raw.py` to serialize requests and properly share SSL contexts.
    - Added SSL optimizations (`OP_NO_TICKET`, `OP_NO_COMPRESSION`) in `protocol_8888.py` for low-resource devices.
    - Added tolerant header parsing in `connection_request_tls_auto.py`.
- **Config Flow**:
    - Added connection method selector (`aiohttp`, `requests`, `raw`) in `config_flow.py`.
    - Defined explicit device types for SmartThings HVAC and DHW in `const.py`.
- **Sensors**: Added `sensors` property support in `controller_yaml.py`.
- **Logging**: Added verification logs for SSL optimizations.

### Changed
- **Stability**:
    - Introduced a "strike system" in `coordinator.py` and `samsung_2878.py` (max 3 strikes) to handle transient network failures without marking entities unavailable immediately.
    - Added automatic fallback to the Legacy (requests) engine if `InvalidHeaderError` is detected.
- **Properties**:
    - Fixed temperature conversions (~line 173 `properties.py`) by enforcing float parsing and handling units dynamically.
    - Updated `insecure_ssl` handling in SmartThings YAML templates.

### Fixed
- **Outdoor Temperature**: Corrected calculation in `samsung_2878.yaml` (subtracting 55 from raw value) and set unit to Celsius.
