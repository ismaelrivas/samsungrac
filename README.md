# ❄️ Samsung AC / Climate IP (Gold Master Edition)

![Home Assistant](https://img.shields.io/badge/Home%20Assistant-Core%202026.x%20Ready-blue?style=for-the-badge&logo=home-assistant)
![Mutation Score](https://img.shields.io/badge/Mutation%20Score-100%25-brightgreen.svg)
![Unit Tests](https://img.shields.io/badge/Unit%20Tests-682%20Passed-brightgreen?style=for-the-badge)
![Quality Scale](https://img.shields.io/badge/Quality%20Scale-Gold%20Master-gold?style=for-the-badge)
![HACS](https://img.shields.io/badge/HACS-Custom%20Repository-orange?style=for-the-badge)

A highly resilient, mathematically verified, and asynchronously optimized custom component for Home Assistant to control [Samsung](https://www.samsung.com) Air Conditioners, Heat Pumps (MIM-H03), SmartThings EHS HVAC controllers, and [Intesis](https://www.intesisbox.com) WMP gateways via IP.

---

## 🏆 Version History & Release Notes (v10.1.0b1)

This release introduces native **DHCP auto-discovery** for Samsung Wi-Fi air conditioners (promoting Gold Quality Scale `discovery` and `discovery-update-info` to `done`), a **`save_token`** backup step after pairing, full **Port 2878 `AC_ADD2_OPTIONCODE` capability decoding**, dynamic °C/°F boundaries, an **`outdoor_temp_format`** option, new sensors/switches/fixed-vane swing modes, and legacy engine cleanup—backed by **682 passed unit tests** (**97.99% total coverage**, **100%** on `config_flow.py`, `config_flow_dhcp.py`, and `diagnostics.py`).

**Engineering Highlights:**
* 🔍 **DHCP Auto-Discovery & Flow Coordination (`manifest.json`, `config_flow_dhcp.py`, `config_flow_helpers.py`, `quality_scale.yaml`):** Detects Samsung AC units via Wi-Fi OUI matchers and parallel TCP port `2878`/`8888` probing, updates existing entry IPs automatically on DHCP lease changes, respects ignored entries, and aborts matching pending DHCP flows upon manual setup completion.
* 🔑 **Pairing Token Backup (`config_flow_helpers.py`, `strings.json`, `translations/*.json`):** Adds a `save_token` step displaying newly acquired pairing tokens so users can store them for future setups without repeating physical pairing.
* 🧩 **Samsung Port 2878 Dynamic Capabilities & Diagnostics (`diagnostics.py`, `controller_yaml.py`, `samsung_2878.py`, `samsung_2878.yaml`):** Decodes 16-bit `AC_ADD2_OPTIONCODE` flags (`decoded_option_code` in diagnostics), dynamically gates modes/presets/switches/sensors, detects `DPLUG-1.6`/`DRC-1.00` protocol versions and `device_clock` UTC timestamps, adds dynamic °C/°F `min_temp`/`max_temp` bounds, and exposes presence-gated switches (`light`, `sterilize`, `smart_on`, `weather`), sensors (`humidity`, `filter_life`, `device_clock`, `error_code`), preset `dlight_cool`, and fixed-vane swing modes.
* 🌡️ **Outdoor Temperature Format & `used_time` Scaling Fix (`options_flow.py`, `samsung_2878.yaml`):** Adds `outdoor_temp_format` (`auto`, `celsius_offset`, `fahrenheit`) for Port 2878 units and guards `filter_use_time` against `< 0` / `>= 10000` sentinels. **Long-Term Statistics note (Port 2878 only):** `AC_ADD2_USEDTIME` is reported in tenths of an hour (not minutes), so `used_time` now divides by `10` instead of `60` (e.g., raw `21995` → `2199.5 h` instead of `366.6 h`) and ignores `< 0` sentinels. Because it is `total_increasing`, existing Port 2878 users will see a one-time 6× jump (`+5×` spike) on upgrade; fix it if needed via **Developer Tools → Statistics → Adjust a statistic** on that single hour (subsequent increments will be exact).
* 🧹 **Duplicate-Switch Sensor Fix & Legacy Cleanup (`samsung_2878.yaml`, `connection_request*.py`):** Removes duplicate `type: switch` entries from `device.sensors` (with regression test guard) and strips redundant retry loops from legacy synchronous engines.
* 🧪 **Verified Core 2026.10 Baseline:** **682 passed unit tests** (0 failed) with **97.99% total coverage** and `ALL GREEN` across Ruff, Mypy, Pylint HA plugins, Hassfest, Translations, Licenses, and Prek.

---

## 📱 Supported Devices & Hardware Protocols

This integration supports multiple hardware generations of Samsung Air Conditioners, centralized heat pump gateways, and Intesis controllers:

| Protocol / Profile | Port | Communication Method | Compatible Hardware & Model Series |
| :--- | :---: | :--- | :--- |
| **Legacy Sockets (`samsung_2878`)** | `2878` | Raw XML over TLS / TCP | Samsung Smart RAC units (2012–2015): **Jungfrau**, **Maldives**, **Vivace**, **Monte Carlo**, **AR-HSS** series. Requires bundled `ac14k_m.pem` certificate. |
| **Modern REST (`samsung_8888`)** | `8888` | JSON over HTTPS (mTLS) | Samsung RAC Air Conditioners (2016–2019): **Wind-Free Gen 1**, **AR07/09/12/18/24 (K/M/N series)**, **Elite**, **Triangle** models with **TP6X**, **RAC_16K**, and **RAC_17K** firmwares. |
| **SmartThings REST (`smartthings_hvac` / `smartthings_dhw`)** | `443` (Cloud) / Local | HTTPS REST API + Bearer Token | Samsung ACs & **EHS Mono/Split** Heat Pumps connected via SmartThings REST API (`api.smartthings.com`). |
| **MIM-H03 / MIM-H04 (`mim_h03`)** | `8888` / `2878` | Multi-Device Discovery | Samsung Centralized Controllers and Multi-Split VRF Systems with sub-device indoor unit mapping. |
| **IntesisBox Gateway (`intesisbox`)** | `3310` | Plain ASCII over TCP | IntesisBox Wireless Multi-Protocol (**WMP v1.9**) ASCII gateways (e.g. INWMPDAI001I000, INWMPMIT001I000, INWMPPAN001I000). |

> [!TIP]
> **SmartThings Devices & EHS Heat Pumps**: For newer Samsung ACs or heat pumps that communicate via SmartThings, this integration provides dedicated **SmartThings HVAC** and **SmartThings DHW** REST profiles. The integration connects to the SmartThings Cloud API (`api.smartthings.com`) using an access token, which is automatically retrieved if the official Home Assistant SmartThings integration is installed.

> [!WARNING]
> **Samsung Smart Appliance Legacy Cloud Shutdown (December 1, 2026) — Action Recommended for Port `2878` Units:**
> Samsung permanently shut down the legacy **Samsung Smart Appliance** cloud service (`device-auth`, `s1`, `s3`, and `www.samsungsmartappliance.com`) on **December 1, 2026**, replacing those endpoints with a static shutdown notice page.
>
> On 2012–2015 Samsung RAC units (`samsung_2878`), the legacy firmware may enter a **~30-second Wi-Fi disconnect/reset loop** when trying to reach those decommissioned endpoints (causing repeated 10–15 s ICMP/TCP dropouts and `Connection lost` reconnects). Because `climate_ip` communicates **100% locally over LAN (Port 2878)**, choose one of the two mitigations below:
>
> **Option 1 (Recommended — Full Local Keepalive Responder via [`ismaelrivas/ha-samsung-ac-keepalive`](https://github.com/ismaelrivas/ha-samsung-ac-keepalive)):**
> On some Port 2878 firmwares, plain `NXDOMAIN` blocking still causes ~5 s DNS query storms or ~10–60 s TLS 1.0 retry loops. Install the companion **Samsung AC Keepalive** Home Assistant App (or standalone Docker container from [`ismaelrivas/ha-samsung-ac-keepalive`](https://github.com/ismaelrivas/ha-samsung-ac-keepalive)), which answers both HTTP `/OpenAPI/service/cerm/device/test` (`200 OK`) and legacy TLS 1.0 `/openapi/service/cerm/device/auth/seedkey` (`400` XML `2003`) locally. Then add client-scoped rules in **AdGuard Home → Filters → Custom filtering rules** (*not* in `DNS rewrites`, because `DNS rewrites` does not support `$client=`):
> ```text
> ||device-auth.samsungsmartappliance.com^$client='192.168.1.50',dnsrewrite=NOERROR;A;<HA_HOST_IP>
> ||s1.samsungsmartappliance.com^$client='192.168.1.50',dnsrewrite=NOERROR;A;<HA_HOST_IP>
> ||s3.samsungsmartappliance.com^$client='192.168.1.50',dnsrewrite=NOERROR;A;<HA_HOST_IP>
> ||www.samsungsmartappliance.com^$client='192.168.1.50',dnsrewrite=NOERROR;A;<HA_HOST_IP>
> ```
> Optional NTP rewrite to keep the AC's internal clock (and the `device_clock` sensor) synchronized:
> ```text
> ||time.nuri.net^$client='192.168.1.50',dnsrewrite=NOERROR;CNAME;pool.ntp.org
> ```
> * Replace `192.168.1.50` with your AC's static IP and `<HA_HOST_IP>` with your Home Assistant / Docker host IP.
> * Ensure the AC uses AdGuard Home as its DNS server (via your router's DHCP settings).
> * If the AC is added as a *Persistent client* in AdGuard Home with custom settings (`Use global settings` disabled), verify that **Filtering** is enabled for that client so custom rules are evaluated.
> * If the AdGuard Home add-on has `ssl: true`, disable unused AdGuard HTTPS or change its HTTPS port so host port `443/tcp` is free (see the add-on's `DOCS.md` for port-conflict options).
>
> **Option 2 (Lightweight Fallback — DNS `NXDOMAIN` or Router WAN Block):**
> If you cannot free ports `80`/`443` for the keepalive responder, block those domains at DNS level or block outbound WAN traffic for the AC while keeping LAN access open:
> * **AdGuard Home** (**Filters → Custom filtering rules**, replacing `192.168.1.50` with your AC's static IP and ensuring **Filtering** is enabled for that client):
>   ```text
>   ||device-auth.samsungsmartappliance.com^$client='192.168.1.50'
>   ||s1.samsungsmartappliance.com^$client='192.168.1.50'
>   ||s3.samsungsmartappliance.com^$client='192.168.1.50'
>   ||www.samsungsmartappliance.com^$client='192.168.1.50'
>   ```
> * **Pi-hole / Local DNS:** Add `device-auth.samsungsmartappliance.com`, `s1.samsungsmartappliance.com`, `s3.samsungsmartappliance.com`, and `www.samsungsmartappliance.com` to the blocklist (globally or scoped to the AC's client group).
> * **Router Firewall:** Block outbound Internet (WAN) access for the AC's static IP/MAC while allowing local LAN traffic to Home Assistant.

---

## ⚙️ Installation

### Method 1: HACS (Recommended)
1. Open Home Assistant and navigate to **HACS**.
2. Click on **Integrations** -> Top-Right Menu (`⋮`) -> **Custom Repositories**.
3. Paste the repository URL and select Category **Integration**.
4. Search for `Samsung AC / Climate IP` and click **Download**.
5. **Restart Home Assistant.**

### Method 2: Manual Installation
1. Download the source code from the latest release.
2. Copy the `custom_components/climate_ip` directory into your Home Assistant `/config/custom_components/` folder:
   ```text
   config/
   └── custom_components/
       └── climate_ip/
           ├── __init__.py
           ├── climate.py
           ├── config_flow.py
           ├── manifest.json
           └── ...
   ```
3. **Restart Home Assistant.**

---

## 🚀 Configuration Guide (Step-by-Step UI Config Flow)

This integration features a fully native Home Assistant UI Configuration Flow (`config_flow`). **No manual YAML configuration is required.**

### 1. Adding the Device via UI (or DHCP Auto-Discovery)
Samsung AC units on your local network are **automatically discovered via DHCP** using Samsung Wi-Fi OUI matchers (with parallel TCP probing on ports `2878` and `8888`). When a unit is discovered, Home Assistant displays a confirmation dialog (`dhcp_confirm`) showing its IP, MAC, and detected profile. If an already-configured device receives a new DHCP lease IP, its config entry is updated automatically.

To add a device manually:
1. In Home Assistant, go to **Settings** -> **Devices & Services**.
2. Click **+ Add Integration** at the bottom right.
3. Type **Samsung AC / Climate IP** and select it.

---

### 2. Selecting Your Device Profile
You will be prompted to choose the appropriate protocol for your Samsung AC:

* **Samsung AC (Modern - Port 8888):** Recommended for most Wi-Fi AC units manufactured after 2016. Uses HTTPS REST API.
* **Samsung AC (Legacy - Port 2878):** For older units with port 2878 open. Uses TCP TLS XML connection.
* **Samsung SmartThings / EHS (Port 9888):** For EHS Heat Pumps and SmartThings-connected climate controllers.
* **Samsung MIM-H03 Controller:** For multi-split system central controllers.

---

### 3. Connection Parameters & Automated Token Pairing

#### 📋 Installation Parameters Reference

The following parameters are configured during initial setup or reconfiguration:

| Parameter | Type | Required | Default | Description |
| :--- | :--- | :---: | :--- | :--- |
| `ip_address` | String | **Yes** | — | Local IPv4 address or hostname of your Samsung AC, central gateway, or controller (e.g., `192.168.1.50`). |
| `port` | Integer | No | `8888` / `2878` | Communication port on device (`8888` for modern REST HTTPS, `2878` for legacy socket TCP XML). |
| `mac` | String | No | Auto | Network MAC address used for unique entity IDs. Auto-resolved via ARP scan if left blank. |
| `name` | String | No | Auto | Custom user-friendly display name for this air conditioning unit in Home Assistant. |
| `token` | String | No | Auto | Authentication token. Leave blank to acquire automatically via the automated pairing workflow. |
| `cert` | String | No | `ac14k_m.pem` | Path to SSL/TLS certificate file. Accepts bundled filename (`ac14k_m.pem`) or absolute path. |
| `poll_interval` | String | No | `0:01:00` | State polling frequency in `HH:MM:SS` format (e.g. `0:01:00` for 60s; range: 5s to 21600s). |
| `enable_polling` | Boolean | No | `true` | Enable periodic background status polling (`true`/`false`). |
| `temp_native_current` | Select | No | `°C` | Native temperature unit reported by AC unit for current room temperature (`°C` or `°F`). |
| `temp_native_target` | Select | No | `°C` | Native temperature unit expected by AC unit for target temperature setpoints (`°C` or `°F`). |
| `device_id` | String | No | Auto | Unique internal sub-device ID (used for SmartThings and multi-device systems). |

#### 🔹 Port 8888 (Modern REST HTTPS)
1. **Host:** Enter your AC's local IP address (e.g., `192.168.1.50`).
2. **MAC Address:** (Optional) If left empty, the integration auto-discovers the MAC via ARP/network scan.
3. **Token Pairing:**
   - If you already have a token, enter it in the **Token** field.
   - **If you DON'T have a token:** Leave the token field blank or click **Submit**. The integration will automatically initiate the **Token Acquisition Flow**.
   - The integration creates a temporary local listener on port `8889` or sends a token request to the AC. Turn the AC ON/OFF when prompted on screen to grant permission. The integration will automatically capture and save the token securely.

#### 🔹 Port 2878 (Legacy Socket TCP XML)
1. **Host:** Enter the IP Address of the AC.
2. **Token Pairing:**
   - Click **Submit** to start pairing.
   - The UI will prompt: *"Press the Power button on the physical AC remote control within 30 seconds."*
   - Once pressed, the AC sends its authentication token, and setup displays the **`save_token`** confirmation screen so you can copy and back up the token before completing setup.

#### 🔹 SmartThings / EHS (Port 9888/9889)
1. Enter the IP Address and your API Bearer Token (if generated from the SmartThings Developer Portal or local gateway).

---

### 4. Multi-Device & Sub-Device Discovery
For multi-split systems or Wi-Fi kits (e.g. MIM-H03), the integration automatically queries device endpoints (`/devices`).
* **Kit ID 0** (Management Gateway) is safely identified and filtered out.
* Every connected indoor AC unit (Device ID `0`, `1`, `2`...) is discovered and registered as a unique entity in Home Assistant under the parent Config Entry without entity ID collisions.

---

### 5. Options Flow & Re-Authentication

#### ⚙️ Configuration Parameters Reference (Options Flow)

Click the **Configure** button on any active Climate IP config entry in Home Assistant to open the Options Flow and adjust settings dynamically:

| Option Parameter | Type | Default | Choices / Range | Description |
| :--- | :--- | :--- | :--- | :--- |
| `connection_method` | Select | `Modern (aiohttp)` | `aiohttp`, `raw socket`, `requests` | Network communication engine: `Modern (aiohttp)` for standard REST, `Robust (raw socket)` for unstable Wi-Fi or non-compliant HTTP headers, `Legacy` for backward compatibility. |
| `poll_interval` | String | `0:01:00` | `0:00:05` - `6:00:00` | Background update interval in `HH:MM:SS` format. Determines how frequently the device state is queried. |
| `temp_native_current` | Select | `°C` | `°C`, `°F` | Native temperature unit used by the hardware sensor for current ambient room temperature. |
| `temp_native_target` | Select | `°C` | `°C`, `°F` | Native temperature unit used by the hardware controller for target setpoint temperature. |
| `enable_polling` | Boolean | `true` | `true`, `false` | Enable or disable periodic background status polling for this integration instance. |
| `target_temperature_step` | Select | `0.5` | `0.1°`, `0.5°`, `1.0°` | Granularity for target temperature adjustments in Home Assistant climate entity UI controls. |
| `outdoor_temp_format` | Select | `auto` | `auto`, `celsius_offset`, `fahrenheit` | Outdoor temperature wire encoding for Port 2878 units (`auto` detects from unit capability flags/bit-7, or forces `raw - 55` Celsius offset / raw Fahrenheit). |

#### ⚙️ Re-Configuration & Custom Settings
Click the **Configure** button on the integration entry in Home Assistant to open the Options Flow:
* **Poll Interval:** Customize the polling interval (default: `60 seconds / 0:01:00`; min: `5s`, max: `21600s`).
* **Certificate Override:** Specify custom `.pem` certificates (packaged default: `ac14k_m.pem`). Both absolute user paths and packaged integration filenames are supported.
* **Keep-Alive & Timeout Control:** Adjust socket timeout and backoff parameters for unstable networks.

#### 🔑 Re-Authentication Flow
If the device token changes or becomes invalid:
* Home Assistant will trigger a **Re-authentication Notification** in your dashboard.
* Clicking **Re-authenticate** opens the token setup screen directly, allowing seamless credential updating without losing your historical entity data or sensor configurations.

---

## 🔄 Data Update Mechanism

The integration uses protocol-tailored update mechanisms depending on the hardware engine:

* ⚡ **Real-Time Push Stream (Port 2878 - Socket):**
  Maintains a persistent, long-lived TCP TLS socket connection (`samsung_2878.py`). The physical AC unit pushes immediate asynchronous XML state change notifications (power, temperature, mode changes) directly over the socket, which are dispatched to Home Assistant immediately without waiting for a poll.
* ⏱️ **Periodic Coordinator Polling (Port 8888 REST & SmartThings):**
  Modern REST (Port 8888) and SmartThings API devices are updated via periodic polling handled by Home Assistant's `DataUpdateCoordinator` (default: **60 seconds** / `0:01:00`; configurable between **5 seconds** and **6 hours** in the Options Flow).
  * Polling also serves as a resilience fallback for Port 2878, ensuring that cumulative energy meters, filter run-time counters, and connectivity states remain synchronized if transient Wi-Fi drops occur.
  * If a device becomes unreachable, polling intervals automatically back off exponentially to prevent network spam.

---

## 🎛️ Exposed Entities & Controls

### 🌡️ Climate Entity (`climate.samsung_ac_<id>`)
* **HVAC Modes:** `Off`, `Cool`, `Heat`, `Dry`, `Fan Only`, `Heat/Cool` (`Auto`).
* **Preset Modes:**
  * `WindFree` (Samsung signature draft-free cooling)
  * `Quiet`
  * `Sleep`
  * `Boost` / `Turbo`
  * `2 Step`
  * `Comfort`
  * `Single User`
  * `Dlight Cool` (when supported by the unit's option code)
* **Fan Modes:** `Auto`, `Low`, `Medium`, `High`, `Turbo`.
* **Swing Modes:** `Off`, `Vertical`, `Horizontal`, `Both`, plus dynamic fixed-vane modes (`Indirect`, `Direct`, `Center`, `Wide`, `Left`, `Right`, `Long`) when active on Port 2878 units.
* **Temperature Units:** Dynamic conversion between `°C` and `°F` respecting Home Assistant's unit preferences.

### 📊 Sensor Entities
Depending on device capability:
* **Outdoor Temperature Sensor:** `sensor.samsung_ac_outdoor_temperature` (°C/°F)
* **Humidity Sensor:** `sensor.samsung_ac_humidity` (%)
* **Power / Energy Consumption:** `sensor.samsung_ac_power_consumption` (kWh/W)
* **Filter Cleaning Alarm:** `sensor.samsung_ac_filter_alarm`
* **Filter Running Time:** `sensor.samsung_ac_filter_time` (Hours)
* **Filter Life:** `sensor.samsung_ac_filter_life` (%)
* **Device Clock:** `sensor.samsung_ac_device_clock` (UTC timestamp on Port 2878)
* **Error Code / Operation Code:** `sensor.samsung_ac_error_code` / `sensor.samsung_ac_operation_code`

### 🔘 Switch Entities
Depending on device capability:
* **Purify / Auto Clean / Beep:** `switch.<device>_purify`, `switch.<device>_auto_clean`, `switch.<device>_beep`
* **Display Light / Sterilize / Smart On / Weather (Port 2878, presence-gated):** `switch.<device>_light`, `switch.<device>_sterilize`, `switch.<device>_smart_on`, `switch.<device>_weather`
* **Quiet Mode Switch:** `switch.samsung_ac_quiet_mode`

---

## ⚡ Services, Actions & Automation Examples

The integration registers custom services and exposes rich state attributes and events for Home Assistant automations.

### 🛠️ Exposed Services

| Service | Description | Example Parameters |
| :--- | :--- | :--- |
| `climate_ip.reload` | Reloads YAML register profiles without restarting Home Assistant. | *None* |
| `climate_ip.set_property` | Directly sets a low-level property on the Samsung AC controller. | `key: "auto_clean"`, `value: "on"` |

### 🤖 Automation Examples

#### 1. Activate WindFree Mode when Ambient Temperature is High
```yaml
alias: "Climate - Auto WindFree on High Temp"
description: "Turn on Samsung AC in WindFree cooling mode when indoor temperature exceeds 26°C"
trigger:
  - platform: numeric_state
    entity_id: sensor.samsung_ac_indoor_temperature
    above: 26
condition:
  - condition: state
    entity_id: climate.samsung_ac
    state: "off"
action:
  - service: climate.set_hvac_mode
    target:
      entity_id: climate.samsung_ac
    data:
      hvac_mode: cool
  - service: climate.set_preset_mode
    target:
      entity_id: climate.samsung_ac
    data:
      preset_mode: WindFree
  - service: climate.set_temperature
    target:
      entity_id: climate.samsung_ac
    data:
      temperature: 24
```

#### 2. Direct Property Control via `climate_ip.set_property`
```yaml
alias: "Climate - Enable Auto Clean on Shutdown"
trigger:
  - platform: state
    entity_id: climate.samsung_ac
    to: "off"
action:
  - service: climate_ip.set_property
    target:
      entity_id: climate.samsung_ac
    data:
      key: "auto_clean"
      value: "on"
```

#### 3. Filter Cleaning Alert Notification
```yaml
alias: "Climate - Filter Cleaning Reminder"
trigger:
  - platform: state
    entity_id: sensor.samsung_ac_filter_alarm
    to: "on"
action:
  - service: notify.persistent_notification
    data:
      title: "Samsung AC Maintenance"
      message: "The air conditioner filter needs cleaning. Filter usage time has exceeded recommended threshold."
```

---

## 💡 Practical Use Cases & Automations

* 🚶 **Presence-Based Automated Climate Control:**
  Automatically power down the AC or switch into an eco-friendly standby setpoint when all family members leave the home zone, and pre-cool the house when someone is heading home.
* 🌙 **Bedtime WindFree Sleep Comfort:**
  Automate switching from active high-power cooling to Samsung's draft-free `WindFree` preset at bedtime. This eliminates cold air blowing directly on occupants while maintaining a quiet, comfortable sleep temperature throughout the night.
* 🍃 **Indoor Air Quality Purification:**
  Automatically engage the built-in air purifier (`switch.<device>_purify`) and scheduled clean (`switch.<device>_auto_clean`) whenever indoor particulate (PM2.5) or VOC sensors detect elevated pollution levels.
* ☀️ **Photovoltaic Surplus Pre-Cooling:**
  Dynamically lower the target cooling setpoint during midday solar production peaks when net grid export exceeds household threshold, storing solar energy as thermal comfort.

---

## 🗑️ Removal & Uninstallation

To cleanly and deterministically remove the `climate_ip` integration from your Home Assistant instance:

1. **Delete Config Entry via UI:**
   * Go to **Settings** -> **Devices & Services** -> **Integrations**.
   * Locate the **Samsung AC / Climate IP** card.
   * Click on the three dots menu (`⋮`) for the entry and select **Delete**.
   * Confirm deletion. Home Assistant will execute `async_unload_entry` to cleanly terminate all background tasks, close sockets, and purge memory.

2. **Remove Integration Files:**
   * **If installed via HACS:** Open **HACS** -> **Integrations** -> **Samsung AC / Climate IP** -> Menu (`⋮`) -> **Remove**.
   * **If installed manually:** Delete the directory `/config/custom_components/climate_ip/`.

3. **Restart Home Assistant:**
   * Go to **Developer Tools** -> **YAML** -> **Restart Home Assistant** to clear cached component references.

---

## 🧠 Architectural Deep Dive (For Core Maintainers)

This component is built strictly adhering to the **"Fail-Fast"** and **"Zero Trust Object-Oriented"** doctrines:

* 📁 **Strict `pathlib` Enforcement:** Zero reliance on legacy `os.path`. Dual certificate resolution (`ac14k_m.pem`) seamlessly handles both packaged assets (`Path(__file__).parent / cert`) and user-provided overrides via `hass.config.path()`.
* ⚡ **Async Event Loop Purity:** All socket timeouts strictly teardown their resources (`await self.close()`) before bubbling up, preventing zombie tasks. Config entry mutations are scheduled safely on the main loop via `hass.loop.call_soon_threadsafe()`.
* 🛡️ **Fail-Fast Bootstrapping:** Avoids loose `.get("key", None)` in critical execution paths, preferring strict `KeyError` or `AttributeError` exceptions to catch upstream data corruption instantly.
* 🌐 **Non-Standard HTTP Response Parsing:** Samsung Port 8888 devices notoriously violate HTTP/1.1 standards (missing `Content-Length`, splitting HTTP headers, closing sockets prematurely). Our custom `aiohttp` and `connection_raw` engines include dedicated stream parsers and header patching routines heavily documented and tested.

---

## ⚠️ Known Limitations & Hardware Constraints

* 🔒 **Single Concurrent Connection Limit (Port 2878):**
  Samsung Generation 1 AC firmware (Port 2878) accepts only **one** simultaneous TCP socket connection. If an official Samsung smartphone app or other client is connected, Home Assistant cannot establish a connection until the existing socket is closed.
* 💤 **Standby State Required for Port 2878 Pairing:**
  Legacy 2878 units only accept initial token pairing when the air conditioner is plugged into mains power but in **standby mode (powered OFF)**. Attempting to pair while the unit is running will result in pairing rejection.
* 🔑 **Token Persistence & Hardware Factory Reset:**
  Authentication tokens persist indefinitely across AC reboots and network power outages. However, performing a physical factory reset on the AC unit clears its internal token table. If this occurs, simply use the **Re-authenticate** option in the integration's 3-dot menu.
* 🛡️ **Legacy TLS 1.0 / Diffie-Hellman Ciphers:**
  Older Samsung AC units (2012–2015) rely on TLS 1.0 with 1024-bit Diffie-Hellman keys. The integration packages the required `ac14k_m.pem` certificate and configures custom SSL contexts to ensure compatibility on modern Linux hosts.
* ☁️ **Cloud Connectivity for Post-2020 SmartThings Models:**
  Samsung AC units manufactured from 2020 onward that do not expose local socket ports (2878 or 8888) communicate via the SmartThings Cloud API. They can be integrated into Climate IP by selecting the **SmartThings HVAC** or **SmartThings DHW** profile and supplying a SmartThings Personal Access Token (or letting the integration auto-detect it from the official Home Assistant SmartThings integration).

---

## 🩺 Troubleshooting & Diagnostics

### 1. Enabling Debug Logging
If you encounter communication issues or wish to inspect raw protocol frames, add the following to `configuration.yaml` and restart Home Assistant:

```yaml
logger:
  default: info
  logs:
    custom_components.climate_ip: debug
```

### 2. Common Symptoms & Diagnostic Steps

* **Device Unreachable / Timeout:**
  * Ensure your Samsung AC is connected to a 2.4 GHz Wi-Fi network and assigned a static DHCP lease.
  * Verify local IP reachability using ping or by checking port availability (`Test-NetConnection <IP> -Port 8888` on Windows, or `nc -zv <IP> 8888` on Linux).
  * Check that client isolation (AP isolation) is disabled in your router settings.
* **Port 2878 Disconnecting Every ~30 Seconds (`Frequent disconnections detected`):**
  * Caused by Samsung's December 1, 2026 shutdown of the legacy `samsungsmartappliance.com` cloud endpoints (`device-auth`, `s1`, `s3`, `www`).
  * **Recommended fix:** Install the companion [`ismaelrivas/ha-samsung-ac-keepalive`](https://github.com/ismaelrivas/ha-samsung-ac-keepalive) Home Assistant App (or Docker responder) and point those domains to your host via **AdGuard Home → Filters → Custom filtering rules** (`dnsrewrite=NOERROR;A;<HA_HOST_IP>`, with client **Filtering** enabled) or Pi-hole Local DNS.
  * **Fallback:** Block `device-auth`, `s1`, `s3`, and `www.samsungsmartappliance.com` with `NXDOMAIN` in AdGuard Home / Pi-hole, or block outbound Internet (WAN) access for the AC on your router firewall while keeping LAN access enabled.
* **Token Acquisition Fails on Port 2878:**
  * Ensure the unit is plugged into mains power but **powered OFF (standby)** before clicking Submit.
  * When prompted in the UI, press the physical **Power** button on the original Samsung remote control within 30 seconds.
* **Token Acquisition Fails on Port 8888:**
  * Ensure port `8889` is not blocked by local host firewall rules.
  * Press the physical **Power** button on the indoor wall unit (not remote) when prompted.
* **Auto-Healing & Protocol Repair Issue:**
  * Certain Samsung AC firmwares (e.g. `TP6X_RAC_17K`) return non-standard HTTP header formats (RFC 7230 violation).
  * The integration automatically creates a Home Assistant Repair Issue and switches the communication engine to `Robust (raw socket)`. Simply open **Settings** -> **Repairs** to confirm and dismiss the notice.
* **Reconfiguration & Re-Authentication:**
  * If the device IP changes or credentials expire, navigate to **Settings** -> **Devices & Services** -> **Samsung AC / Climate IP** -> Click the three dots (`⋮`) -> Select **Reconfigure** or **Reauthenticate**.

### 3. Native Diagnostics Export
This integration provides full support for Home Assistant's native **Diagnostics**:

1. Go to **Settings** -> **Devices & Services**.
2. Click on **Samsung AC / Climate IP**.
3. Click **Download Diagnostics**.
4. *Privacy Guaranteed:* All sensitive parameters (**Tokens, MAC Addresses, IP Addresses, Device Serial/UUIDs**) are automatically sanitized and redacted (`***REDACTED***`) before export.

---

## 📄 License & Credits

* **License:** MIT License
* **Maintainer:** Senior Home Assistant Core Integration Team
* **Quality Standard:** Home Assistant Core 2026.x Gold Master Standard
* **Acknowledgments:**
  * Thanks to **[@porech](https://github.com/porech)** and **[@ale-rinaldi](https://github.com/ale-rinaldi)**, creators and maintainers of [`porech/samsung_ac_dplug`](https://github.com/porech/samsung_ac_dplug) and [`porech/pysamsung-dplug`](https://github.com/porech/pysamsung-dplug), whose open-source DPLUG/AC14K (Port 2878) protocol research and implementation directly inspired and informed the `AC_ADD2_OPTIONCODE` capability decoding, `used_time` / `sleep_timer` / `outdoor_temperature` / `filter_life` / `device_clock` fixes, DHCP OUI discovery, and legacy cloud-shutdown workarounds.
  * Thanks to **[@adfhogan](https://github.com/adfhogan)** and **[@surgeon84fr](https://github.com/surgeon84fr)** (alongside **[@ale-rinaldi](https://github.com/ale-rinaldi)**) for their packet captures and root-cause analysis of the December 1, 2026 cloud shutdown in [`porech/samsung_ac_dplug#33`](https://github.com/porech/samsung_ac_dplug/issues/33).
  * Thanks to **[@valdenny](https://github.com/valdenny)** (Daniele Valenti) for the MIM-H03 hardware diagnostics and fixes in [PR #30](https://github.com/ismaelrivas/samsungrac/pull/30) and [PR #48](https://github.com/ismaelrivas/samsungrac/pull/48), and to **[@cyberMelo](https://github.com/cyberMelo)** for the legacy port-8888 TLS onboarding and `ConnectionRaw8888` availability fixes in [PR #42](https://github.com/ismaelrivas/samsungrac/pull/42).
