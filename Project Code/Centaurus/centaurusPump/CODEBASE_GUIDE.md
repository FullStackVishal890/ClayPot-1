# `centaurusPump` — Complete Codebase Reference & Production Ramp-Up Guide

> **Location:** `Centaurus/centaurusPump`  
> **Purpose:** Windows edge service for the **Centaurus** BMS / Pump Automation system (Octopus / Claypot). Polls 4 Beckhoff TwinCAT 3 PLCs over ADS, publishes pump telemetry over MQTT, persists data to AWS RDS MySQL (with local MySQL fallback), and dispatches alerts via Email, Telegram, and Blu App tickets.

---

## 1. Execution Flow & Architecture

Entry point is `centaurusPumps.bat`, which executes `py main.py`.

At startup (`main.py` lines `942–944`), the service runs three steps in order:
1. **PLC Availability Check (`plc.check_controller_availability()`)**: Loops every `10s` until `GVL.controller_available` reads `True` over TwinCAT ADS (port `851`).
2. **MQTT Connection (`mqtt.connect()`)**: Connects to the MQTT broker configured in `..\config.json`, starts `mqttc.loop_start()`, and subscribes to `centauruspumps-ask`.
3. **Continuous Polling Loop (`main.data_retrieval_repeater()`)**: Runs `while True` with `time.sleep(0.01)`:
   - Checks ADS connectivity to `192.168.20.69.1.1`.
   - Iterates over all 4 controllers and their items/parameters in `gvl.parameter_list[0]["controllers"]`.
   - Evaluates pump error persistence, trip transitions, actual run status transitions, and filter-feed run status transitions.
   - Immediately writes status-change rows to MySQL and sends Email / Telegram / Blu App notifications on transitions.
   - Every **10 minutes** (`dt.minute % 10 == 0`), transfers any buffered local MySQL records to AWS RDS and batch-inserts all 17 pumps (plus diesel fuel level if `dieselPump` is present).
   - Publishes the cached telemetry JSON (`gvl.data_sendable_from_gvl`) to MQTT topic `centauruspumps` whenever `gvl.sendMqttData == True` (set on status changes or when `"send-data"` arrives on `centauruspumps-ask`).

---

## 2. File-by-File Inventory

| File | Lines | Status | Responsibility |
| :--- | :---: | :--- | :--- |
| `centaurusPumps.bat` | 1 | Active | Runs `py main.py`. |
| `main.py` | 946 | Active | Core polling loop, 5s error persistence tracking, Email/Telegram/Blu App/DB alerting, 10-min batch DB logging, MQTT publishing. |
| `gvl.py` | 1,421 | Active | Global config (`client_id=15`, `location_id=7`, `zone_id=11`, `controller_port=851`), loads `..\config.json` (`mqtt`), defines `parameter_list` for 4 PLCs / 10 tank sensors / 17 pumps. |
| `database.py` | 1,002 | Active (1–621) / Legacy commented (627–1002) | Loads `..\config.json` (`database`). Manages cloud RDS + local MySQL (`local_centaurus_db`) connections, batch/single inserts, local-to-cloud sync (`transfer_and_delete_data`), alert inserts, Blu ticket inserts, and unused `get_previous_em_records`. |
| `plc.py` | 50 | Active (1–29) / Legacy (32–50) | `check_controller_availability()` startup loop. Lines `32–50` contain leftover unused lighting/fan functions (`setLightingAuto`, `startLightGroup`, `stopLightGroup`). |
| `mqtt_service.py` | 98 | Active | `paho-mqtt` wrapper. Subscribes to `centauruspumps-ask`; sets `gvl.sendMqttData = True` on payload `'send-data'`. Exposes `connect()`, `subscribe()`, `publish()`. |
| `web_service.py` | 193 | Active / Partially unused | `sendMail()` (AWS API Gateway), `sendBluAlertforDomestic()` (category `291`), `sendBluAlertforFlushing()` (category `292`). `get_zone_data()`, `send_param_data()`, and `send_device_type_data()` are unused. |
| `database_mongo.py` | 32 | Unused / Legacy | Local MongoDB logger (`mongodb://localhost:27017/`, db `octopus`, collection `octopus-server-room-monitoring-log`). Not imported anywhere. |
| `local_to_aws_data_sync.py` | 59 | Unused / Legacy | Syncs MongoDB logs to AWS RDS `claypot_db.server_monitoring`. Commented out in `main.py`. |
| `session.session` | Binary | Runtime artifact | 28,672-byte SQLite/Telethon session file (used by the external `telegram` module). |
| `centaurusPumps.bat - Shortcut.lnk` | Binary | Windows shortcut | Shortcut to `centaurusPumps.bat`. |

---

## 3. PLC, Device & Tag Mapping (`gvl.py`)

`gvl.parameter_list[0]` configures `device_type = "pumps"`, `mqtt_topic = "centauruspumps"`, `table = "centaurus_water_pumps"`, `frequency = 3600`.

### Controller 1: `DOMESTIC-PLC-PANEL` (`192.168.20.69.1.1`)
- **Tank Sensors (6 items, `PLCTYPE_INT`, excluded from pump MQTT/DB batch):**
  - ` AwingOverheadDomesticTankSensor1` (`overHeadDomesticTankLevelTotalCapacity3`, `Percentage3`, `Liters3`, `Trend3`)
  - `AwingOverheadDomesticTankSensor2` (`overHeadDomesticTankLevelTotalCapacity4`, `Percentage4`, `Liters4`, `Trend4`)
  - `BwingOverheadDomesticTankSensor1` (`overHeadDomesticTankLevelTotalCapacity5`, `Percentage5`, `Liters5`, `Trend5`)
  - `BwingOverheadDomesticTankSensor2` (`overHeadDomesticTankLevelTotalCapacity6`, `Percentage6`, `Liters6`, `Trend6`)
  - `underGroundDomesticTank1` (`underGroundDomesticTankLevelTotalCapacity1`, `Percentage1`, `Liters1`, `Trend1`)
  - `underGroundDomesticTank2` (`underGroundDomesticTankLevelTotalCapacity2`, `Percentage2`, `Liters2`, `Trend2`)
- **Pumps (4 items, `PLCTYPE_BOOL`):**
  - `AwingdomesticPump1`, `AwingdomesticPump2`, `BwingdomesticPump1`, `BwingdomesticPump2`
  - Parameters per pump: `RunStatus`, `TripStatus`, `DpStatus`, `ActualStatus`, `OnOffCommand`, `AutoMatualStatus`, `Error`

### Controller 2: `FLUSHING-CX` (`192.168.20.71.1.1`)
- **Tank Sensors (4 items, `PLCTYPE_INT`, excluded from pump MQTT/DB batch):**
  - ` AwingOverheadFlushingTankSensor1` (`overHeadFlushTankLevelTotalCapacity3`, `Percentage3`, `Liters3`, `Trend3`)
  - ` BwingOverheadFlushingTankSensor1` (`overHeadFlushTankLevelTotalCapacity5`, `Percentage5`, `Liters5`, `Trend5`)
  - `undergroundHVACTankSensor1` (`underGroundHvacTankLevelTotalCapacity`, `Percentage`, `Liters`, `Trend`)
  - `undergroundSTPTankSensor1` (`underGroundStpTank1LevelTotalCapacity`, `Percentage`, `Liters` [MQTT: `underGroundStpTank1Trend`], plus `underGroundHvacTankTrend`)
- **Pumps (4 items, `PLCTYPE_BOOL`):**
  - `AwingflushingPump1`, `AwingflushingPump2`, `BwingflushingPump1`, `BwingflushingPump2`
  - Parameters per pump: `RunStatus`, `TripStatus`, `DpStatus`, `ActualStatus`, `AutoMatualStatus`, `Error` (`OnOffCommand` is commented out; `dcpPump1`/`dcpPump2` are commented out)

### Controller 3: `FIRE-FIGHTING-PLC-PANEL` (`192.168.20.68.1.1`)
- **Pumps (7 items):**
  - `sprinklerJockeyPump`: `RunStatus`, `TripStatus`, `DpStatus`, `ActualStatus`, `AutoManualStatus`, `Error`
  - `sprinklerMainPump`: `RunStatus`, `TripStatus`, `DpStatus`, `ActualStatus`, `sprinklerMainAutoManualStatus`, `Error`
  - `boosterPump1`, `boosterPump2`: `RunStatus`, `TripStatus`, `ActualStatus`, `AutoManualStatus`, `Error` (`DpStatus` commented out)
  - `hydrantJockeyPump`, `hydrantMainPump`: `RunStatus`, `TripStatus`, `DpStatus`, `ActualStatus`, `AutoManualStatus`, `Error`
  - `dieselPump`: same 6 BOOLs + `diesellevel` (`PLCTYPE_REAL`, `columnName: "fuel_level"`)

### Controller 4: `WTP-PLANT-CX` (`192.168.20.82.1.1`)
- **Pumps (2 items, `PLCTYPE_BOOL`):**
  - `FilterFeedPump1` (`FilterFeedPump1RunStatus`)
  - `FilterFeedPump2` (`FilterFeedPump2RunStatus`)
  - (`FilterFeedPump3` is commented out)

> **Important Filtering Note:** In `main.py` line `805`, `if "Pump" in item["name"]:` is used to build `mqtt_obj["items"]` and `gvl.data_sendable_from_gvl["data"]`. Because tank sensor names do not contain `"Pump"`, tank sensors are **not** included in MQTT payloads or the 10-minute MySQL batch insert. Tank levels are only read on-demand during Domestic/Flushing pump ON/OFF Telegram notifications (`main.py` lines `642–659`, `709–723`).

---

## 4. Integrations, MQTT Topics & Database Tables

### MQTT (`mqtt_service.py` & `main.py`)
- **Subscribed topic:** `centauruspumps-ask` — payload `'send-data'` sets `gvl.sendMqttData = True`.
- **Published topics:**
  - `centauruspumps` — JSON of `gvl.data_sendable_from_gvl`: `{"device_type": "pumps", "data": [{"item_id", "item_name", "parameters": {...}}, ...]}`.
  - `centaurus_alerts` — string `"new-alert-notification"` whenever an alert is written to `centaurus_alerts`.

### MySQL (`database.py`)
- **Cloud DB:** Configured via `..\config.json` (`db_config["database"]`).
- **Local Fallback DB:** `localhost`, user `root`, password `root`, database `local_centaurus_db`.
- **Tables written:**
  - `centaurus_water_pumps` (cloud) / `local_centaurus_water_pumps` (local): `(pump_id, pump_name, run_status, trip_status, dt, DP_status, actual_status, auto)`
  - `centaurusDieselpumpFuel` (cloud & local): `(id, fuelLevel, dt, tm, dttm)`
  - `centaurus_alerts` (cloud): `(dt, type, message, ack)` — `type` is `1` (critical/error/trip/fire pump start) or `3` (normal/resolved/reset).
  - `centaurus_blu_app_ticket_record` (cloud): helper `insert_blu_ticket_record(alert_id, blu_ticket_id)` exists, though its call in `main.py` lines `517–519` is currently commented out.

### HTTP APIs (`web_service.py`)
- **Email Alert API:** `POST https://l94nyfvaf3.execute-api.ap-south-1.amazonaws.com/v1/device_update_status` (`quantumEmailAlert: True`)
- **Blu App Service Request API:** `POST https://pay.bluapps.in/api/addnewsr.php`
  - Domestic (`sendBluAlertforDomestic`): `category_id: 291`
  - Flushing (`sendBluAlertforFlushing`): `category_id: 292`

### Alerting Behavior (`main.py`)
- **Error Persistence (`check_error_persistence`):** For any parameter with `"error"` in name/column, reads `<PLCVariableName>Code` (`PLCTYPE_INT`). Only codes `1–5` are valid:
  1. `ON command issued but pump failed to start`
  2. `Flow detected (DP status TRUE) but pump is not running`
  3. `Pump is running but no flow detected (DP status FALSE)`
  4. `Booster pump actual status TRUE but run status FALSE`
  5. `Booster pump run status TRUE but actual status FALSE`
  - If an error persists **≥ 5 seconds**, sends Email (`octopus.qa.centaurus@gmail.com`), Telegram (chat `-1003830730280`), DB alert (level `1`), and MQTT notification. Sends resolution Telegram + DB alert (level `3`) when cleared.
- **Trip Status (`trip_status`):** On transition to `True`, attempts Blu App ticket, writes `centaurus_alerts` (level `1`), emails, sends Telegram, and writes to `centaurus_water_pumps`. On `False`, logs reset (level `3`), emails, sends Telegram, and writes to DB.
- **Actual Status (`actual_status`):** On transition, sends Telegram (with tank levels for non-fire pumps), writes `centaurus_water_pumps` + `centaurus_alerts`, and sends Email for fire pumps.
- **Run Status (`run_status`):** Sends Telegram for `"Feed"` pumps (`FilterFeedPump1/2`).

---

## 5. Known Bugs, Dead Code & Production Risks

Review these before deploying or modifying production code:

1. **Duplicate `data_retrieval_repeater` in `main.py`:**
   - Defined at lines `225–280` (incomplete draft referencing undefined `get_active_error_messages()`), then overwritten at lines `329–939`. Only the second definition runs.
2. **ADS Connection Handle Leak (`main.py` lines `361–364`, `406–407`):**
   - `pyads.Connection(...).open()` is called for tank checks and all 4 controllers on every `0.01s` iteration and is **never closed**.
3. **`NameError` on PLC Disconnect (`main.py` line `394`):**
   - `f"Octopus pump automation system has encountered a sensor error in {tank}."` uses undefined variable `tank`. If PLC connection fails, this crashes the process after sending the email.
4. **Case-Sensitivity Bugs in Alerting (`main.py`):**
   - **Fire pump emails (lines `599–600`, `666–667`):** Checks `["hydrantMain", "diesel", "booster", "sprinklerMain"]` against `param["PLCVariableName"].lower()`. `"hydrantMain"` and `"sprinklerMain"` never match a lowercased string, so Hydrant Main and Sprinkler Main pumps do not trigger fire-pump emails.
   - **Blu App flushing tickets (line `503`):** Checks `if "flush" in item['name']:`, while `gvl.py` names items `"Flushing Pump..."` (capital `F`). Flushing pump trips fail to call `sendBluAlertforFlushing()`, causing `UnboundLocalError` for `bluAppResponse` (caught at line `510`, yielding `Ticket ID: N/A`).
5. **Local DB Fallback Silently Drops 10-Minute Batch Data (`database.py` lines `407–422`):**
   - `insert_pump_batch_to_local()` checks `if 'run_status' in pump:` and executes `else: continue`. The 10-minute batch in `main.py` passes `mqtt_obj['items']` (which uses `'item_id'` and `'parameters'`), so all pump records are skipped if cloud RDS is unreachable during the 10-minute flush.
6. **MQTT Auth & TLS Called After `connect()` (`mqtt_service.py` lines `64–66`):**
   - `mqttc.connect(...)` is called before `mqttc.username_pw_set(...)` and `mqttc.tls_set(...)`. Also, `on_disconnect` (`line 23`) is never assigned to `mqttc.on_disconnect`.
7. **Auto/Manual Alert Dead Path (`main.py` lines `417`, `860–882`):**
   - `hasPumpAutoManualStatusChanged` is checked at line `860`, but there is no `elif columnName == "auto":` handler in the parameter loop to ever set it `True`.
8. **Tag & Naming Typos in `gvl.py` & `main.py`:**
   - Leading spaces in item IDs: `" AwingOverheadDomesticTankSensor1"`, `" AwingOverheadFlushingTankSensor1"`, `" BwingOverheadFlushingTankSensor1"`.
   - `undergroundSTPTankSensor1` (`gvl.py` lines `645–656`) assigns `MQTTVariableName: "underGroundStpTank1Trend"` to `underGroundStpTank1Liters`, and reads `underGroundHvacTankTrend` as its 4th parameter.
   - `main.py` lines `642` & `645` read `overheadDomesticTankLevelPercentage3/4` (lowercase `h`) vs `overHead...` in `gvl.py`.
9. **Hardcoded Secrets & Recipients:**
   - Plaintext RDS password (`local_to_aws_data_sync.py`, commented blocks in `database.py`), Blu App `authkey` (`web_service.py`), email API credentials (`gvl.py`), local MySQL `root`/`root` (`database.py`), and hardcoded email/Telegram targets (`main.py`).

---

## 6. Missing Dependencies & Pre-Production Checklist

Before running or modifying this codebase in production, confirm and obtain the following items that are **not present** in `Centaurus/centaurusPump`:

1. **`Centaurus\config.json` (Required at import time):**
   - Read by both `gvl.py` (line `32`) and `database.py` (line `16`) from the parent `Centaurus` directory.
   - Expected structure:
     ```json
     {
       "mqtt": {
         "server_url": "...",
         "port": 1883,
         "user": "...",
         "pass": "..."
       },
       "database": {
         "host": "...",
         "user": "...",
         "password": "...",
         "database": "centaurus_db"
       }
     }
     ```
2. **`Centaurus\telegram\telegram_send_message.py` (Required for alerts):**
   - Imported by `main.py` (lines `19–28`) from `..\telegram`. Missing from the repo; without it, any alert calling `telegram_send_message.send_to_telegram(...)` raises `NameError`.
3. **`pump.jpg` Image Asset:**
   - `main.py` passes `'pump.jpg'` to `send_to_telegram(...)`, expecting it in the working directory (`centaurusPump`), but `pump.jpg` currently only exists in `Centaurus\centaurus_water_tanks\pump.jpg`.
4. **Python Environment & Packages (No `requirements.txt` in repo):**
   - `__pycache__` shows prior execution under Python `3.10` and `3.12`.
   - Required pip packages inferred from imports: `pyads`, `paho-mqtt`, `mysql-connector-python`, `requests` (plus `pymongo` only if running legacy scripts, and whatever Telegram library `telegram_send_message` uses, likely `telethon` given `session.session`).
   - Windows TwinCAT ADS router/DLL must be configured with AMS Net ID routes to the 4 PLC IPs (`192.168.20.68/69/71/82.1.1`).
5. **Database Schemas & Tests:**
   - No `.sql` DDL files exist in the repo for `centaurus_db` or `local_centaurus_db`, and there are zero automated tests.
6. **Production Scope & Coordination:**
   - Confirm the exact production task/issue list, target Windows IPC environment, and whether `centaurus_water_tanks` shares `..\config.json` and the same MySQL/Telegram setup.
