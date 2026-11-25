# TODO

## Pending

- [ ] **Eliminar dependencia `requests` (`urllib3`) y motores HTTP síncronos**:
  - Eliminar `requests==2.34.2` de `manifest.json`.
  - Migrar los perfiles SmartThings (`samsung_smartthings_hvac.yaml` y `samsung_smartthings_dhw.yaml`) de `type: request_tls_auto` a motor asíncrono (`aiohttp` con `async_get_clientsession(hass)`).
  - Actualizar el `type: request` por defecto en `samsungrac.yaml` y `mim-h03_heatpump.yaml` a `samsung_8888_aiohttp`.
  - Eliminar `connection_request.py`, `connection_request_tls_auto.py`, `CONN_METHOD_REQUESTS` (`const.py`), su opción en `options_flow.py` y traducciones (`strings.json` / `translations/*.json`), el fallback deprecado en `controller_yaml_config.py`, `tolerant_header_parsing()` en `helpers.py` y la capa síncrona heredada (`execute` / `_execute_embedded_sync` / `time.sleep`) en `connection.py`.
  - Añadir migración en `async_migrate_entry` (`__init__.py`) para entradas existentes con `conn_method: "requests"` (migrar automáticamente a `"aiohttp"`).
  - Actualizar `quality_scale.yaml` (`async-dependency: done`).

- [ ] **Gestión de tareas en `connection_intesisbox.py` (L381, L424, L493, L557)**:
  - Migrar `self._hass.async_create_task(...)` (al igual que revisar `config_flow.py` y `config_flow_helpers.py`) a `entry.async_create_background_task(hass, ...)` cuando aplique a tareas de ciclo de vida del `ConfigEntry`.

- [ ] **Uso de `@override`**:
  - Aplicar `@override` (actualmente solo aparece 4 veces en `config_flow.py`) en los métodos sobrescritos de `CoordinatorEntity`, `ClimateEntity`, `SensorEntity`, `SwitchEntity`, `BinarySensorEntity` y `SamsungClimateCoordinator._async_update_data`.

- [ ] **Deuda de supresiones y excepciones amplias**:
  - Reducir `89` `# pylint: disable`, `79` `# noqa`, `16` `# type: ignore` y `65` `except Exception` (concentrados sobre todo en `controller_yaml_polling.py`, `helpers.py`, `protocol_8888.py` y `samsung_2878.py`).

- [ ] **Tamaño de módulos monolíticos**:
  - Modularizar `properties.py` (`1.754` LOC), `samsung_2878.py` (`1.302` LOC), `controller_yaml_polling.py` (`1.270` LOC) y `config_flow_helpers.py` (`1.127` LOC) para mantener archivos más manejables.
