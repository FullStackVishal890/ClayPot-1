import ssl
import time
from typing import Any
import paho.mqtt.client as mqtt
import gvl

ASK_TOPIC = "bellonapumps-ask"

_tls_configured = False
_loop_started = False


def _create_mqtt_client() -> Any:
    """Create paho MQTT client compatible with both paho-mqtt 1.x and 2.x."""
    callback_ver = getattr(mqtt, "CallbackAPIVersion", None)
    if callback_ver is not None:
        return mqtt.Client(callback_ver.VERSION1)
    return mqtt.Client()


def handle_message(topic, payload):
    if topic == ASK_TOPIC:
        print("request for data from client....")
        if payload == "send-data":
            gvl.sendMqttData = True


def on_connect(client, userdata, flags, rc):
    print("MQTT connected with rc: " + str(rc))
    if rc == 0:
        client.subscribe(ASK_TOPIC, 0)


def on_disconnect(client, userdata, rc):
    print(f"MQTT disconnected (rc={rc})...")
    if rc != 0:
        # Let paho's background loop handle automatic reconnect without spawning extra threads.
        try:
            client.reconnect()
        except Exception as e:
            print(f"MQTT reconnect attempt failed: {e}")


def on_message(client, obj, msg):
    try:
        handle_message(msg.topic, msg.payload.decode("utf-8"))
    except Exception as e:
        print(f"Error handling MQTT message on {msg.topic}: {e}")


def on_publish(client, obj, mid):
    pass


def on_subscribe(client, obj, mid, granted_qos):
    print("Subscribed: " + str(mid) + " " + str(granted_qos))


def on_log(client, obj, level, string):
    print(string)


mqttc: Any = _create_mqtt_client()
mqttc.on_message = on_message
mqttc.on_connect = on_connect
mqttc.on_disconnect = on_disconnect
mqttc.on_publish = on_publish
mqttc.on_subscribe = on_subscribe


def connect():
    """Configure credentials/TLS before connecting and start the MQTT network loop."""
    global _tls_configured, _loop_started

    is_mqtt_connected = False
    while not is_mqtt_connected:
        try:
            broker = gvl.mqtt_broker_details
            user = broker.get("user")
            password = broker.get("pass")
            port = int(broker.get("port", 8883))

            if user is not None:
                mqttc.username_pw_set(user, password)

            use_tls = broker.get("use_tls", port == 8883)
            if use_tls and not _tls_configured:
                mqttc.tls_set(tls_version=ssl.PROTOCOL_TLSv1_2)
                _tls_configured = True

            mqttc.connect(broker["server_url"], port)
            if not _loop_started:
                mqttc.loop_start()
                _loop_started = True
            is_mqtt_connected = True
        except Exception as e:
            print(f"...unable to connect to MQTT: {e}")
            time.sleep(10)
            is_mqtt_connected = False


def subscribe(topic):
    """Subscribe to an MQTT topic with QoS 0."""
    mqttc.subscribe(topic, 0)


def publish(topic, message):
    """Publish a message to an MQTT topic safely."""
    try:
        return mqttc.publish(topic, message)
    except Exception as e:
        print(f"Error publishing MQTT message to {topic}: {e}")
        return None
