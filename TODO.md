# TODO

## Pending

- [ ] **Remove `requests` (`urllib3`) dependency and synchronous HTTP engines**:
  - Remove `requests==2.34.2` from `manifest.json`.
  - Migrate SmartThings profiles (`samsung_smartthings_hvac.yaml` and `samsung_smartthings_dhw.yaml`) from `type: request_tls_auto` to the async `aiohttp` engine using `async_get_clientsession(hass)`.
  - Update the default `type: request` in `samsungrac.yaml` and `mim-h03_heatpump.yaml` to `samsung_8888_aiohttp`.
  - Remove `connection_request.py`, `connection_request_tls_auto.py`, `CONN_METHOD_REQUESTS` (`const.py`), its option in `options_flow.py` and translations (`strings.json` / `translations/*.json`), the deprecated fallback in `controller_yaml_config.py`, `tolerant_header_parsing()` in `helpers.py`, and the legacy synchronous layer (`execute` / `_execute_embedded_sync` / `time.sleep`) in `connection.py`.
  - Add a migration in `async_migrate_entry` (`__init__.py`) for existing config entries with `conn_method: "requests"` (automatically migrate to `"aiohttp"`).
  - Update `quality_scale.yaml` (`async-dependency: done`).

- [ ] **Task lifecycle management in `connection_intesisbox.py` (L381, L424, L493, L557)**:
  - Migrate `self._hass.async_create_task(...)` (and review `config_flow.py` and `config_flow_helpers.py`) to `entry.async_create_background_task(hass, ...)` where applicable for `ConfigEntry`-scoped background tasks.

- [ ] **Add `@override` decorators**:
  - Apply `@override` (currently only 4 occurrences in `config_flow.py`) to overridden methods in `CoordinatorEntity`, `ClimateEntity`, `SensorEntity`, `SwitchEntity`, `BinarySensorEntity`, and `SamsungClimateCoordinator._async_update_data`.

- [ ] **Reduce linter suppressions and broad exception catches**:
  - Trim `89` `# pylint: disable`, `79` `# noqa`, `16` `# type: ignore`, and `65` broad `except Exception` blocks (concentrated mainly in `controller_yaml_polling.py`, `helpers.py`, `protocol_8888.py`, and `samsung_2878.py`).

- [ ] **Modularize large monolithic modules**:
  - Split `properties.py` (1,754 LOC), `samsung_2878.py` (1,302 LOC), `controller_yaml_polling.py` (1,270 LOC), and `config_flow_helpers.py` (1,127 LOC) into smaller, focused modules.
