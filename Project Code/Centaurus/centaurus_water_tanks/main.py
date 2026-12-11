from xmlrpc.client import TRANSPORT_ERROR
import pyads
import threading
import mqtt_service as mqtt
import json
import gvl
import plc
import random
import web_service as ws
import requests
import database as db
from datetime import datetime
import time
import sys, os
import socket

sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'telegram'))

try:
    print("will try to import telegram")
    import telegram_send_message
except Exception as e:
    print("Telegram Exception:")
    print(e)
    print("telegram exception ended")

dbWaterTankLastWriteYear = None
dbWaterTankLastWriteMonth = None
dbWaterTankLastWriteDay = None
dbWaterTankLastWriteHour = None
dbWaterTankLastWriteMinute = None

dbWritten = False
# start_time = time.time()
def data_retrieval_repeater():
    global dbWaterTankLastWriteYear
    global dbWaterTankLastWriteMonth
    global dbWaterTankLastWriteDay
    global dbWaterTankLastWriteHour
    global dbWaterTankLastWriteMinute
    global dbWritten

    while True :
        dt = datetime.now()
        mqtt_obj = {"device_type": gvl.parameter_list[0]["device_type"], "items": []}

        complete_database_data = []

        for device_type in gvl.parameter_list:
            data_sendable = {
                "device_type": device_type["device_type"],
                "data": {}
            }

            for controller in device_type["controllers"]:
                parameter_data = {}
                plcObj = pyads.Connection(controller["controller_net_id"], gvl.controller_port)
                plcObj.open()

                for item in controller['items']:
                    item_table_data = {"id": item["id"], "name": item["name"]}
                    

                    for param in item['parameters']:
                        try:
                            x = plcObj.read_by_name("GVL." + param["PLCVariableName"], param["PLCVariableDataType"])
                            # parameter_data[param["MQTTVariableName"]] = x
                            data_sendable["data"][param["MQTTVariableName"]] = x

                            if "columnName" in param and device_type["device_type"] == "waterTanks":
                                item_table_data[param["columnName"]] = x

                        except pyads.ADSError:
                            print(f"Unable to find PLC variable GVL.{param['PLCVariableName']}")

                    # data_sendable["data"] = parameter_data
                    complete_database_data.append(item_table_data)

            # print("===================================")
            # print("data###", data_sendable)
            # print("===================================")
                # mqtt.publish(device_type['mqtt_topic'], json.dumps(data_sendable))
            # mqtt.publish(device_type['mqtt_topic'], json.dumps(data_sendable))
            if gvl.sendMqttData == True:
                print("sending one mqtt data")
                mqtt.publish(device_type['mqtt_topic'],json.dumps(data_sendable))
                print("Data==",data_sendable)
                gvl.sendMqttData = False

        # In your main.py, update the water tank insertion code:

        if device_type["device_type"] == "waterTanks":
            if not (dbWaterTankLastWriteYear == dt.year and
                    dbWaterTankLastWriteMonth == dt.month and
                    dbWaterTankLastWriteDay == dt.day and
                    dbWaterTankLastWriteHour == dt.hour and
                    dbWaterTankLastWriteMinute // 10 == dt.minute // 10):
                
                if dt.minute % 10 == 0:
                    try:
                        # Transfer any existing local data first
                        db.transfer_and_delete_data(db.local_conn_params, db.cloud_conn_params, db.local_table, db.cloud_table)
                        
                        # Insert all tank records in batch
                        if complete_database_data:
                            db.insert_tank_records_batch(complete_database_data)
                            dbWaterTankLastWriteYear = dt.year
                            dbWaterTankLastWriteMonth = dt.month
                            dbWaterTankLastWriteDay = dt.day
                            dbWaterTankLastWriteHour = dt.hour
                            dbWaterTankLastWriteMinute = dt.minute
                            dbWritten = True
                            
                    except (requests.ConnectionError, socket.gaierror) as e:
                        logger.error(f"Database connection error: {e}")
                        # Fallback to local batch insert
                        if complete_database_data:
                            db.insert_tank_batch_to_local(complete_database_data)
            else:
                dbWritten = False

        # if device_type["device_type"] == "waterTanks":
        #     if not (dbWaterTankLastWriteYear == dt.year and
        #             dbWaterTankLastWriteMonth == dt.month and
        #             dbWaterTankLastWriteDay == dt.day and
        #             dbWaterTankLastWriteHour == dt.hour and
        #             dbWaterTankLastWriteMinute // 10 == dt.minute // 10):
                
        #         if dt.minute % 10 == 0:
        #             try:
        #                 db.transfer_and_delete_data(db.local_conn_params, db.cloud_conn_params, db.local_table, db.cloud_table)
        #                 for tank in complete_database_data:
        #                     if db.insert_tank_record(tank):
        #                         dbWaterTankLastWriteYear = dt.year
        #                         dbWaterTankLastWriteMonth = dt.month
        #                         dbWaterTankLastWriteDay = dt.day
        #                         dbWaterTankLastWriteHour = dt.hour
        #                         dbWaterTankLastWriteMinute = dt.minute
        #                         dbWritten = True
        #             except (requests.ConnectionError, socket.gaierror) as e:
        #                 print("Database connection error:", e)

        #     else:
        #         dbWritten = False   
            
            
        time.sleep(2)

# mqtt.connect()
# plc.check_controller_availability()


# data_retrieval_repeater()
# input("")


mqtt.connect()
# if ws.get_zone_data():
plc.check_controller_availability()
# db.update_count()
data_retrieval_repeater()

input("")