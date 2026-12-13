import importlib
import json
import os
import sys
import time
import traceback
from datetime import datetime
from typing import Any, Optional, TypedDict

import database as db
import gvl
import mqtt_service as mqtt
import plc
from plc_ads import pyads
import web_service as ws

sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'telegram'))
try:
    print("will try to import telegram")
    telegram_send_message = importlib.import_module("telegram_send_message")
    print("telegram imported and connected")
except Exception as e:
    print("Telegram Exception:")
    print(e)
    print("telegram exception ended")
    telegram_send_message = None

BELLONE_TELEGRAM_CHAT_ID = "-1002206617641"
BELLONE_ALERT_MQTT_TOPIC = "bellona_alerts"
BELLONE_ADMIN_RECIPIENTS = "gautam@claypot.in"
BELLONE_TRIP_RECIPIENTS = (
    "pratikyadav6895@gmail.com,gautam@claypot.in, chauhan@claypot.in, "
    "nambiar.abhilash@proton.me,tech-assist@claypot.in, sujata@claypot.in, "
    "yogesh@claypot.in, assurance@claypot.in, nilesh@claypot.in, vishal@claypot.in"
)

web_send_counter = 300
web_send_threshold = 300
dbWritten = False

check_plc_connection: Optional[bool] = None
connection_lost_mailsend: bool = False
previous_tripstatus: Any = None

# Error persistence state (Centaurus logic)
class ErrorState(TypedDict):
    start_time: Optional[datetime]
    alert_sent: bool
    was_error: bool
    last_error_code: int
    error_message: Optional[str]


error_tracking: dict[str, ErrorState] = {}

VALID_ERROR_CODES = {1, 2, 3, 4, 5}
ERROR_MESSAGES = {
    1: "ON command issued but pump failed to start",
    2: "Flow detected (DP status TRUE) but pump is not running",
    3: "Pump is running but no flow detected (DP status FALSE)",
    4: "Booster pump actual status TRUE but run status FALSE",
    5: "Booster pump run status TRUE but actual status FALSE",
}


def _build_email_html(header_title, body_html):
    """Build standard Octopus HTML notification email body."""
    return (
        "<html><body>"
        "<table id='octopus-table' border='1' bordercolor='#fff' cellspacing='0' cellpadding='15' style='border-radius:15px'>"
        "<tr style='background-color:black;color:#fff' class='tableheader'>"
        f"<th colspan='3'>{header_title}</th>"
        "</tr>"
        f"<tr><td style='background-color:orange;color:#fff'><b>{body_html}</b></td></tr>"
        "</table>"
        "<br/><br/><img id='kidsImg' style='width:300px;height:auto;align:center;' "
        "src='https://www.octopus-automation.com/apps/eqi/images/kids.png'/>"
        "&nbsp; &nbsp; <img id='logoImg' "
        "src='https://www.octopus-automation.com/apps/eqi/images/octopus-logo-dark-hoh.png' "
        "style='width:150px;height:auto;align:center;'/>"
        "<h5>'CLEANER ENVIRONMENT FOR FUTURE GENERATIONS'</h5>"
        "<span class='smallText lighText' style='font-size:.9em;color:grey;'>"
        "This is an automated email from the Octopus system. Please do not reply to this email.</span>"
        "</body></html>"
    )


def _send_telegram_safe(message, image_path='pump.jpg', chat_id=BELLONE_TELEGRAM_CHAT_ID):
    """Send Telegram notification if telegram module is available, without crashing the loop."""
    if telegram_send_message is None:
        return
    try:
        telegram_send_message.send_to_telegram(message, image_path, chat_id)
    except Exception as e:
        print(f"❌ Failed to send telegram message: {e}")


def _read_tank_level_safe(primary_conn: Any, fallback_net_id: str, var_name: str) -> Any:
    """Read a tank percentage variable from primary PLC connection, with fallback Net ID."""
    if primary_conn is not None:
        try:
            return primary_conn.read_by_name("GVL." + var_name, pyads.PLCTYPE_INT)
        except Exception as e:
            print(f"⚠️ Failed reading {var_name} from primary tank PLC: {e}")

    fallback_conn = None
    try:
        fallback_conn = pyads.Connection(fallback_net_id, gvl.controller_port)
        fallback_conn.open()
        return fallback_conn.read_by_name("GVL." + var_name, pyads.PLCTYPE_INT)
    except Exception as e:
        print(f"⚠️ Failed reading {var_name} from fallback PLC {fallback_net_id}: {e}")
        return "N/A"
    finally:
        if fallback_conn is not None:
            try:
                fallback_conn.close()
            except Exception:
                pass


def _update_mqtt_cache(mqtt_item_data):
    """Update gvl.data_sendable_from_gvl['data']['items'] in place by item_id."""
    cached_items = gvl.data_sendable_from_gvl["data"]["items"]
    for existing_item in cached_items:
        if existing_item.get("item_id") == mqtt_item_data.get("item_id"):
            existing_item["parameters"].update(mqtt_item_data["parameters"])
            return
    cached_items.append(mqtt_item_data)


def check_error_persistence(item, param, x, error_code=0):
    """Check if error persists for 5 seconds and send alert only once per error occurrence."""
    current_time = datetime.now()
    error_key = f"{item['id']}_{param['PLCVariableName']}"

    if error_key not in error_tracking:
        error_tracking[error_key] = {
            "start_time": None,
            "alert_sent": False,
            "was_error": False,
            "last_error_code": 0,
            "error_message": None,
        }

    state = error_tracking[error_key]
    current_is_error = bool(x)
    previous_was_error = state["was_error"]

    if current_is_error and not previous_was_error:
        if error_code in VALID_ERROR_CODES:
            state["start_time"] = current_time
            state["alert_sent"] = False
            state["last_error_code"] = error_code
            state["error_message"] = ERROR_MESSAGES.get(error_code, f"Unknown error code {error_code}")
            print(
                f"New error detected on {item['name']} - {param['PLCVariableName']} "
                f"(Code: {error_code}) at {current_time.strftime('%H:%M:%S')}"
            )
        else:
            print(f"⚠️ Ignoring invalid error code {error_code} for {item['name']} - No alert will be sent")
            state["error_message"] = None

    elif current_is_error and previous_was_error:
        if state["start_time"] is not None and not state["alert_sent"]:
            elapsed = (current_time - state["start_time"]).total_seconds()
            if elapsed >= 5:
                if error_code in VALID_ERROR_CODES:
                    send_error_alert(item, param, state["start_time"], error_code)
                    state["alert_sent"] = True
                    print(f"Alert sent for {item['name']} - {param['PLCVariableName']} after {elapsed:.1f} seconds")
                else:
                    print(f"❌ Alert blocked - Invalid error code {error_code} for {item['name']}")
                    state["alert_sent"] = True

    elif not current_is_error and previous_was_error:
        if state["alert_sent"] and state["last_error_code"] in VALID_ERROR_CODES:
            send_resolution_notification(item, param, state["start_time"], current_time)
        state["start_time"] = None
        state["alert_sent"] = False
        state["error_message"] = None

    state["was_error"] = current_is_error

    if current_is_error and state["error_message"]:
        return state["error_message"]
    return None


def send_error_alert(item, param, start_time, error_code=0):
    """Send single error alert email, Telegram, and Bellona DB/MQTT alert."""
    if error_code not in VALID_ERROR_CODES:
        print(f"❌ Alert NOT sent - Invalid error code {error_code} for {item['name']}")
        return

    current_time = datetime.now()
    elapsed = (current_time - start_time).total_seconds()
    formatted_time = current_time.strftime("%a, %d %B %Y")
    device_name = item["name"]
    description = ERROR_MESSAGES[error_code]

    body_html = (
        "⚠️ PUMP ERROR ⚠️<br><br>"
        f"<strong>Pump : </strong> {device_name}<br>"
        f"<strong>Issue : </strong> {description}<br><br>"
    )
    email_message = _build_email_html("Pump Automation System - Error Alert", body_html)
    subject = f"BELLONA PUMP ERROR ALERT - {device_name}"

    try:
        ws.sendMail(subject, email_message, BELLONE_ADMIN_RECIPIENTS)
    except Exception as e:
        print(f"❌ Failed to send error email: {e}")

    telegram_message = (
        f"⚠️ *PUMP ERROR* ⚠️\n\n"
        f"*Pump:* {device_name}\n"
        f"*Issue:* {description}\n\n"
        f"🔧 Please investigate the issue immediately.\n\n"
        f"_{formatted_time}_"
    )
    _send_telegram_safe(telegram_message)

    try:
        alert_message = f"{device_name} - Error Code {error_code}: {description}. Error persisted for {elapsed:.1f} seconds."
        db.insert_pump_trip_alert(alert_message, 1)
        mqtt.publish(BELLONE_ALERT_MQTT_TOPIC, "new-alert-notification")
    except Exception as e:
        print(f"❌ Failed to insert error alert to DB: {e}")


def get_active_error_for_pump(item_id):
    """Get active error message for a specific pump."""
    for error_key, error_data in error_tracking.items():
        if error_key.startswith(f"{item_id}_") and error_data.get("was_error", False) and error_data.get("alert_sent", False):
            error_message = error_data.get("error_message")
            if error_message:
                return error_message
    return None


def send_resolution_notification(item, param, start_time, current_time):
    """Send resolution notification when a persisted pump error clears."""
    if start_time is None:
        return

    elapsed = (current_time - start_time).total_seconds()
    formatted_time = current_time.strftime("%a, %d %B %Y")
    formatted_hr_min = current_time.strftime("%I:%M %p")
    device_name = item["name"]
    error_variable = param["PLCVariableName"]

    if elapsed >= 5:
        telegram_message = (
            f"✅ *PUMP ERROR RESOLVED* ✅\n\n"
            f"*Device:* {device_name}\n"
            f"*Error Parameter:* {error_variable}\n"
            f"*Resolution Status:* The error condition has been cleared\n"
            f"*Error Duration:* {elapsed:.1f} seconds\n"
            f"*Time Resolved:* {formatted_hr_min} on {formatted_time}\n\n"
            f"🟢 The system has returned to normal operation. No further action is required at this time.\n\n"
            f"_{formatted_time}_"
        )
        _send_telegram_safe(telegram_message)

        try:
            db.insert_pump_trip_alert(
                f"{device_name} - {error_variable} error resolved after {elapsed:.1f} seconds", 3
            )
            mqtt.publish(BELLONE_ALERT_MQTT_TOPIC, "new-alert-notification")
        except Exception as e:
            print(f"❌ Failed to insert error resolution to DB: {e}")


def _handle_tank_error_param(item, param, x, error_kind, formatted_time, formatted_hr_min):
    """Handle Bellone tank data_error and communication_error transitions."""
    if x == param.get("lastValue") or param.get("lastValue") is None:
        param["lastValue"] = x
        return

    gvl.sendMqttData = True
    tank_name_map = {
        "underGroundDomesticTankDataError": "Underground Domestic Tank",
        "overheadDomesticTankDataError": "Over Head Domestic Tank",
        "underGroundFlushTankDataError": "Underground Flush Tank",
        "overheadFlushTankDataError": "Overhead Flush Tank",
        "underGroundDomesticTankCommunicationError": "Underground Domestic Tank",
        "overheadDomesticTankCommunicationError": "Over Head Domestic Tank",
        "underGroundFlushTankCommunicationError": "Underground Flush Tank",
        "overheadFlushTankCommunicationError": "Overhead Flush Tank",
    }
    tank = tank_name_map.get(param["PLCVariableName"], item["name"])

    if x:
        db.insert_pump_trip_alert(f"{item['name']} communication lost", 1)
        mqtt.publish(BELLONE_ALERT_MQTT_TOPIC, "new-alert-notification")

        if error_kind == "data_error":
            subject = "Pump Automation System Error(Sensor)"
            body_html = (
                f"Octopus pump automation system has encountered a sensor error with {tank}"
                "<br> Please operate the domestic and flushing water pump in manual mode."
                "<br> Also, please contact claypot personnel to investigate the issue."
            )
            telegram_message = (
                f"Octopus pump automation system has encountered a sensor error in {tank}."
                "\n\nPlease operate the domestic and flushing water pump in manual mode."
                "Also, please contact claypot personnel to investigate the issue."
            )
        else:
            subject = "Pump Automation System Error(Communication)"
            body_html = (
                f"Octopus pump automation system has encountered a communication error with {tank}."
                "<br> Please operate the domestic and flushing water pump in manual mode."
                "<br> Also, please contact claypot personnel to investigate the issue."
            )
            telegram_message = (
                f"Octopus pump automation system has encountered a communication error with {tank}."
                "\n\nPlease operate the domestic and flushing water pump in manual mode."
                "Also, please contact claypot personnel to investigate the issue"
                f"\n\n<i>* This is an automated AI message by Octopus @ {formatted_time} *</i>"
            )

        email_body = _build_email_html("Pump communication status", body_html)
        ws.sendMail(subject, email_body, BELLONE_ADMIN_RECIPIENTS)
        _send_telegram_safe(telegram_message)

    param["lastValue"] = x


def _handle_trip_status(item, param, x, formatted_time, formatted_hr_min):
    """Handle Bellona pump trip_status transitions and Blu App ticket creation."""
    changed = False
    if x != param.get("lastValue") and param.get("lastValue") is not None:
        gvl.sendMqttData = True
        r_status_body = ""

        if x:
            subject = "Bellona pump trip alert"
            blu_app_response: Optional[dict[str, Any]] = None
            try:
                description = f"{item['name']} has tripped"
                item_name_lower = item["name"].lower()
                if "domestic" in item_name_lower:
                    blu_app_response = ws.sendBluAlertforDomestic(description)
                elif "flush" in item_name_lower:
                    blu_app_response = ws.sendBluAlertforFlushing(description)
                data_obj = blu_app_response.get("data") if isinstance(blu_app_response, dict) else None
                ticket_id = data_obj.get("id", "N/A") if isinstance(data_obj, dict) else "N/A"
            except Exception as e:
                print("Error calling Blu App:", e)
                ticket_id = "N/A"

            db.insert_pump_trip_alert(
                f"{item['name']} has tripped. Blu App ticket raised. Ticket ID: {ticket_id}", 1
            )
            r_status_body += f" has tripped @ {formatted_hr_min} with Ticket ID: {ticket_id}"
        else:
            subject = "Bellona pump trip reverted"
            r_status_body += f" which had tripped before has been reverted to normal status @ {formatted_hr_min} "
            db.insert_pump_trip_alert(f"{item['name']} trip status has been reset", 3)

        mqtt.publish(BELLONE_ALERT_MQTT_TOPIC, "new-alert-notification")
        dynamic_content = f"{item['name']} {r_status_body} on {formatted_time}"
        email_body = _build_email_html("Pump  trip alert", dynamic_content)
        ws.sendMail(subject, email_body, BELLONE_TRIP_RECIPIENTS)

        telegram_message = (
            f"{dynamic_content}"
            f"\n\n<i>* This is an automated AI message by Octopus @ {formatted_time} *</i>"
        )
        _send_telegram_safe(telegram_message)
        changed = True

    param["lastValue"] = x
    return changed


def _handle_actual_status(item, param, x, formatted_time, plc_overhead, plc_underground):
    """Handle Bellona pump actual_status transitions using Centaurus fire-pump dedup + tank Telegram."""
    changed = False
    if x != param.get("lastValue") and param.get("lastValue") is not None:
        gvl.sendMqttData = True
        param.setdefault("email_sent_for_on", False)
        param.setdefault("email_sent_for_off", False)

        plc_var_lower = param["PLCVariableName"].lower()
        is_fire_pump = any(kw in plc_var_lower for kw in ("hydrantmain", "diesel", "booster", "sprinklermain"))
        is_all_fire_pump = any(kw in plc_var_lower for kw in ("hydrant", "diesel", "booster", "sprinkler"))
        state_word = "switched ON" if x else "switched OFF"

        if is_fire_pump:
            flag_key = "email_sent_for_on" if x else "email_sent_for_off"
            other_flag_key = "email_sent_for_off" if x else "email_sent_for_on"
            if not param.get(flag_key, False):
                dynamic_content = f"{item['name']} {state_word}"
                email_body = _build_email_html("Fire Pump Status Alert", dynamic_content)
                subject = f"Bellona Fire Pump Alert - {item['name']} {state_word}"
                ws.sendMail(subject, email_body, BELLONE_TRIP_RECIPIENTS)
                param[flag_key] = True
                param[other_flag_key] = False

        if "domesticpump" in plc_var_lower:
            oh_dom = _read_tank_level_safe(plc_overhead, "5.103.234.244.1.1", "overheadDomesticTankLevelPercentage")
            ug_dom = _read_tank_level_safe(plc_underground, "5.132.94.203.1.1", "underGroundDomesticTankLevelPercentage")
            telegram_message = (
                f"{item['name']} {state_word}"
                f"\n\nOverhead domestic tank water level:- {oh_dom}%"
                f"\nUnderground domestic tank water level:- {ug_dom}%"
                f"\n\n<i>* This is an automated AI message by Octopus @ {formatted_time} *</i>"
            )
            _send_telegram_safe(telegram_message)

        elif "flushingpump" in plc_var_lower:
            oh_flush = _read_tank_level_safe(plc_overhead, "5.103.234.244.1.1", "overheadFlushTankLevelPercentage")
            ug_flush = _read_tank_level_safe(plc_underground, "5.132.94.203.1.1", "underGroundFlushTankLevelPercentage")
            telegram_message = (
                f"{item['name']} {state_word}"
                f"\n\nOverhead flushing tank water level:- {oh_flush}%"
                f"\nUnderground flushing tank water level:- {ug_flush}%"
                f"\n\n<i>* This is an automated AI message by Octopus @ {formatted_time} *</i>"
            )
            _send_telegram_safe(telegram_message)

        elif x or is_all_fire_pump:
            if x:
                telegram_message = (
                    f"{item['name']} {state_word}"
                    f"\n\n<i>* This is an automated AI message by Octopus @ {formatted_time} *</i>"
                )
                _send_telegram_safe(telegram_message)

        changed = True

    param["lastValue"] = x
    return changed


def _process_one_cycle(current_time=None):
    """Execute one full PLC poll, alert evaluation, MQTT publish, and scheduled DB sync cycle."""
    global dbWritten, check_plc_connection, connection_lost_mailsend

    if current_time is None:
        current_time = datetime.now()
    dt = current_time
    formatted_time = current_time.strftime("%a, %d %B %Y")
    formatted_hr_min = current_time.strftime("%I:%M %p")

    for device_type in gvl.parameter_list:
        mqtt_obj: dict[str, Any] = {"device_type": device_type["device_type"], "items": []}

        plc_connection_tank_level_overhead = None
        plc_connection_tank_level_underground = None
        try:
            plc_connection_tank_level_overhead = pyads.Connection('5.140.131.40.1.1', gvl.controller_port)
            plc_connection_tank_level_overhead.open()
            plc_connection_tank_level_underground = pyads.Connection('5.132.94.203.1.1', gvl.controller_port)
            plc_connection_tank_level_underground.open()
            check_plc_connection = True
            connection_lost_mailsend = False
        except Exception as e:
            print(f"error in tank plc connection ---- {e}")
            check_plc_connection = False

        if check_plc_connection is False and not connection_lost_mailsend:
            subject = "Bellona Pump plc connection lost"
            body_html = (
                "Octopus pump automation system has encountered a PLC error."
                "<br> please contact claypot personnel to investigate the issue."
            )
            email_body = _build_email_html("Pump communication status", body_html)
            ws.sendMail(subject, email_body, BELLONE_ADMIN_RECIPIENTS)

            telegram_message = (
                "Octopus pump automation system has encountered a PLC connection error."
                "\n\nPlease operate the domestic and flushing water pump in manual mode."
                "Also, please contact claypot personnel to investigate the issue."
            )
            _send_telegram_safe(telegram_message)
            connection_lost_mailsend = True

        try:
            for controller in device_type["controllers"]:
                plcObj = None
                try:
                    plcObj = pyads.Connection(controller["controller_net_id"], gvl.controller_port)
                    plcObj.open()
                except Exception as conn_err:
                    print(f"❌ Error connecting to controller {controller['controller_name']} ({controller['controller_net_id']}): {conn_err}")
                    continue

                try:
                    for item in controller["items"]:
                        hasPumpTripStatusChanged = False
                        hasPumpActualRunStatusChanged = False

                        mqtt_params: dict[str, Any] = {}
                        mqtt_item_data: dict[str, Any] = {
                            "item_id": item["id"],
                            "item_name": item["name"],
                            "parameters": mqtt_params,
                        }
                        item_table_data: dict[str, Any] = {"id": item["id"], "name": item["name"]}

                        for param in item["parameters"]:
                            try:
                                x = plcObj.read_by_name("GVL." + param["PLCVariableName"], param["PLCVariableDataType"])
                                mqtt_item_data["parameters"][param["MQTTVariableName"]] = x

                                col_name = param.get("columnName")

                                if col_name == "error":
                                    error_code = 0
                                    try:
                                        error_code = plcObj.read_by_name(
                                            "GVL." + param["PLCVariableName"] + "Code", pyads.PLCTYPE_INT
                                        )
                                    except Exception:
                                        error_code = 0
                                    error_message = check_error_persistence(item, param, x, error_code)
                                    if error_message:
                                        mqtt_item_data["parameters"]["errorMsg"] = error_message
                                    elif "errorMsg" in mqtt_item_data["parameters"]:
                                        del mqtt_item_data["parameters"]["errorMsg"]

                                elif col_name == "data_error":
                                    _handle_tank_error_param(
                                        item, param, x, "data_error", formatted_time, formatted_hr_min
                                    )

                                elif col_name == "communication_error":
                                    _handle_tank_error_param(
                                        item, param, x, "communication_error", formatted_time, formatted_hr_min
                                    )

                                elif col_name == "trip_status":
                                    if _handle_trip_status(item, param, x, formatted_time, formatted_hr_min):
                                        hasPumpTripStatusChanged = True

                                elif col_name == "actual_status":
                                    if _handle_actual_status(
                                        item,
                                        param,
                                        x,
                                        formatted_time,
                                        plc_connection_tank_level_overhead,
                                        plc_connection_tank_level_underground,
                                    ):
                                        hasPumpActualRunStatusChanged = True

                                elif col_name == "run_status":
                                    if x != param.get("lastValue") and param.get("lastValue") is not None:
                                        gvl.sendMqttData = True
                                        if "Feed" in param["PLCVariableName"]:
                                            r_status = "switched ON" if x else "switched OFF"
                                            tg_msg = (
                                                f"{item['name']} {r_status}"
                                                f"\n\n<i>* This is an automated AI message by Octopus @ {formatted_time} *</i>"
                                            )
                                            _send_telegram_safe(tg_msg)
                                    param["lastValue"] = x

                                if param.get("dbWrite") and col_name:
                                    item_table_data[col_name] = x

                            except Exception as e:
                                print(f"Error reading {param['PLCVariableName']}: {e}")

                        if "Pump" in item["name"]:
                            mqtt_obj["items"].append(mqtt_item_data)
                            _update_mqtt_cache(mqtt_item_data)

                        if hasPumpTripStatusChanged:
                            db.insert_record(item_table_data)
                            print("trip status changed ==>", item_table_data)

                        if hasPumpActualRunStatusChanged:
                            db.insert_record(item_table_data)
                            actual_status = item_table_data.get("actual_status")
                            if actual_status:
                                pump_name = item_table_data["name"]
                                if pump_name in (
                                    "Hydrant Main Pump",
                                    "Sprinkler Main Pump",
                                    "Booster Pump 1",
                                    "Booster Pump 2",
                                    "Diesel Pump",
                                ):
                                    db.insert_pump_trip_alert(f"{pump_name} has started", 1)
                                else:
                                    db.insert_pump_trip_alert(f"{pump_name} has started", 3)
                            else:
                                db.insert_pump_trip_alert(f"{item_table_data['name']} switched OFF", 3)
                            mqtt.publish(BELLONE_ALERT_MQTT_TOPIC, "new-alert-notification")

                finally:
                    if plcObj is not None:
                        try:
                            plcObj.close()
                        except Exception:
                            pass
        finally:
            for conn in (plc_connection_tank_level_overhead, plc_connection_tank_level_underground):
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass

        # Centaurus 10-minute batch DB write + local-to-cloud sync
        if dt.minute % 10 == 0:
            if not dbWritten:
                db.transfer_and_delete_data(
                    db.local_conn_params, db.cloud_conn_params, db.local_table, db.cloud_table
                )
                db.transfer_diesel_data()

                all_pumps: list[dict[str, Any]] = []
                diesel_pump_data: Optional[dict[str, Any]] = None
                for pump in mqtt_obj["items"]:
                    if pump.get("item_id") == "dieselPumpFuel":
                        diesel_pump_data = pump
                    else:
                        all_pumps.append(pump)

                if all_pumps or diesel_pump_data is not None:
                    db.insert_pump_records_batch(all_pumps, diesel_pump_data)

                dbWritten = True
                db.close_connections()
        else:
            dbWritten = False

        if gvl.sendMqttData:
            print("sending one mqtt data")
            mqtt.publish(device_type["mqtt_topic"], json.dumps(gvl.data_sendable_from_gvl))
            gvl.sendMqttData = False


def data_retrieval_repeater():
    while True:
        try:
            _process_one_cycle()
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            print(f"❌ Unhandled error in polling cycle (continuing): {exc}")
            traceback.print_exc()
        time.sleep(1)


if __name__ == "__main__":
    gvl.validate_config()
    plc.check_controller_availability()
    db.ensure_cloud_tables()
    mqtt.connect()
    try:
        data_retrieval_repeater()
    except KeyboardInterrupt:
        print("Shutting down Bellone pump monitor...")
    finally:
        for cleanup in (mqtt.disconnect, db.close_connections):
            try:
                cleanup()
            except BaseException:
                pass
