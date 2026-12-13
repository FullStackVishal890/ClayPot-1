import json
from typing import Any, Optional
import requests
import gvl

TEMPERATURE_RECIEPT_URL = "https://l94nyfvaf3.execute-api.ap-south-1.amazonaws.com/v1/receive-temperature-data"
ZONE_DATA_URL = "https://l94nyfvaf3.execute-api.ap-south-1.amazonaws.com/v1/bms-zone-data"
PARAM_DATA_SEND_URL = "https://l94nyfvaf3.execute-api.ap-south-1.amazonaws.com/v1/bms-param-data"


def get_zone_data():
    print(f'client ID :  {gvl.client_id}')
    print(f'Location ID :  {gvl.location_id}')
    print(f'Zone ID : {gvl.zone_id}')
    print('')
    print("Connecting to AWS for zone data...")
    print('')
    data_json = {"client_id": gvl.client_id, "location_id": gvl.location_id, "zone_id": gvl.zone_id}
    r = requests.post(url=ZONE_DATA_URL, json=data_json, verify=False, timeout=15)
    data = r.json()

    print("...reply recieved from AWS server")
    print('')
    if 'dataAvailable' not in data or not data['dataAvailable']:
        print('No data is available from the AWS server')
        return False

    gvl.zone_name = data['data']['zone_name']
    gvl.controller_net_id = data['data']['controller_address']
    gvl.controller_port = data['data']['controller_port']
    print('')
    print(f'Zone Name : {gvl.zone_name}')
    print(f'Controller AMS NET ID : {gvl.controller_net_id}')
    print(f'Controller Port : {gvl.controller_port}')
    print('')

    if 'mqttData' not in data['data']:
        print('MQTT Data not available from AWS. Cannot continue without MQTT')
        return False
    print('Setting MQTT Data...')
    gvl.mqtt_broker_details = data['data']['mqttData']

    if 'parameter_list' not in data['data']:
        print('Devices and Parameters data (parameter_map) is not available from AWS. Cannot continue without device data')
        return False
    print('Setting Device and Parameter data...')
    gvl.parameter_list = data['data']['parameter_list']

    return True


def _send_blu_alert(category_id: int, description: str) -> Optional[dict[str, Any]]:
    """Send service request alert to Blu App for Bellona building."""
    print("Sending alert to Blu App...")
    send_data = {
        "owntype": "O",
        "building": "Bellona",
        "wing": "",
        "unitno": "000",
        "name": "Octopus",
        "mobile": "0000000000",
        "email": "octopus-alerts@octopusio.io",
        "category_id": category_id,
        "description": description,
        "authkey": "038692fa-25dd-11ee-be56-0242ac120002"
    }

    try:
        response = requests.post(
            "https://pay.bluapps.in/api/addnewsr.php",
            headers={"Content-Type": "application/json"},
            data=json.dumps(send_data),
            timeout=10
        )
        print("Raw Blu App response:", response.text)
        return response.json()
    except requests.RequestException as err:
        print("Error sending alert to Blu App:", err)
        return None
    except json.JSONDecodeError:
        print("Invalid JSON received from Blu App.")
        return None


def sendBluAlertforDomestic(description):
    return _send_blu_alert(291, description)


def sendBluAlertforFlushing(description):
    return _send_blu_alert(292, description)


def send_param_data(param_id, param_value):
    print(f'sending data to aws...({param_id},{param_value})')
    data_json = {"param_id": param_id, "param_value": param_value}
    try:
        requests.post(url=PARAM_DATA_SEND_URL, json=data_json, headers={'Connection': 'close'}, timeout=10)
    except Exception as e:
        print(f"Error sending param data to AWS: {e}")


def send_device_type_data(data_json):
    print('sending data for all devices of a paticular device type to aws...')
    print(data_json)


def sendMail(subject, body, recipients):
    data = {
        "quantumEmailAlert": True,
        "username": gvl.email_details["username"],
        "password": gvl.email_details["password"],
        "emailSubject": subject,
        "emailBody": body,
        "recipients": recipients
    }
    try:
        response = requests.post(gvl.email_details["url"], json=data, timeout=15)
        response.raise_for_status()
        print("Email sent successfully.")
        return True
    except Exception as e:
        print(f"Error while sending email: {e}")
        return False
