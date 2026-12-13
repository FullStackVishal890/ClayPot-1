import json
import os
from typing import Any, Optional, TypedDict
from plc_ads import pyads

client_id = 15
location_id = 7
zone_id = 11
zone_name = ''
controller_net_id = ''

controller_port = 851  # use 801 for tc2, use 851 for tc3
plc_val_prefix = '.'  # use . for tc2, use .GVL for tc3

# Current project directory
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

# Parent directory where config.json is typically located on deployment
PARENT_DIR = os.path.dirname(PROJECT_DIR)


def _resolve_config_path():
    """Resolve config.json path: env override -> parent dir -> project dir -> cwd."""
    env_path = os.environ.get("BELLONE_CONFIG_PATH")
    if env_path:
        if os.path.isfile(env_path):
            return env_path
        raise FileNotFoundError(
            f"BELLONE_CONFIG_PATH points to a missing file: '{env_path}'."
        )

    candidates = [
        os.path.join(PARENT_DIR, "config.json"),
        os.path.join(PROJECT_DIR, "config.json"),
        os.path.join(os.getcwd(), "config.json"),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate

    return None


def _parse_bool_env(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _apply_env_overrides(cfg: dict[str, Any]) -> dict[str, Any]:
    """Allow standard cloud environment variables to override config.json settings."""
    mqtt_cfg = dict(cfg.get("mqtt") or {})
    db_cfg = dict(cfg.get("database") or {})
    local_cfg = dict(cfg.get("local_database") or {})

    env_mqtt = {
        "server_url": os.environ.get("BELLONE_MQTT_SERVER_URL") or os.environ.get("MQTT_SERVER_URL"),
        "user": os.environ.get("BELLONE_MQTT_USER") or os.environ.get("MQTT_USER"),
        "pass": os.environ.get("BELLONE_MQTT_PASS") or os.environ.get("MQTT_PASS"),
    }
    for k, v in env_mqtt.items():
        if v is not None:
            mqtt_cfg[k] = v

    mqtt_port = os.environ.get("BELLONE_MQTT_PORT") or os.environ.get("MQTT_PORT")
    if mqtt_port is not None:
        mqtt_cfg["port"] = int(mqtt_port)
    if "BELLONE_MQTT_USE_TLS" in os.environ:
        mqtt_cfg["use_tls"] = _parse_bool_env("BELLONE_MQTT_USE_TLS", True)

    env_db = {
        "host": os.environ.get("BELLONE_DB_HOST") or os.environ.get("DB_HOST"),
        "user": os.environ.get("BELLONE_DB_USER") or os.environ.get("DB_USER"),
        "password": os.environ.get("BELLONE_DB_PASSWORD") or os.environ.get("DB_PASSWORD"),
        "database": os.environ.get("BELLONE_DB_NAME") or os.environ.get("DB_NAME"),
    }
    for k, v in env_db.items():
        if v is not None:
            db_cfg[k] = v
    db_port = os.environ.get("BELLONE_DB_PORT") or os.environ.get("DB_PORT")
    if db_port is not None:
        db_cfg["port"] = int(db_port)

    env_local_db = {
        "host": os.environ.get("BELLONE_LOCAL_DB_HOST"),
        "user": os.environ.get("BELLONE_LOCAL_DB_USER"),
        "password": os.environ.get("BELLONE_LOCAL_DB_PASSWORD"),
        "database": os.environ.get("BELLONE_LOCAL_DB_NAME"),
    }
    for k, v in env_local_db.items():
        if v is not None:
            local_cfg[k] = v
    local_port = os.environ.get("BELLONE_LOCAL_DB_PORT")
    if local_port is not None:
        local_cfg["port"] = int(local_port)
    if os.environ.get("BELLONE_DISABLE_LOCAL_DB") == "1":
        local_cfg["enabled"] = False

    merged = dict(cfg)
    if mqtt_cfg:
        merged["mqtt"] = mqtt_cfg
    if db_cfg:
        merged["database"] = db_cfg
    if local_cfg:
        merged["local_database"] = local_cfg
    return merged


def _load_config() -> tuple[Optional[str], dict[str, Any]]:
    cfg_path = _resolve_config_path()
    raw_cfg: dict[str, Any] = {}
    if cfg_path is not None:
        with open(cfg_path, "r", encoding="utf-8") as file:
            raw_cfg = json.load(file)

    merged = _apply_env_overrides(raw_cfg)
    if cfg_path is None and not (merged.get("mqtt") and merged.get("database")):
        parent_cfg = os.path.join(PARENT_DIR, "config.json")
        local_cfg = os.path.join(PROJECT_DIR, "config.json")
        raise FileNotFoundError(
            f"config.json not found. Checked '{parent_cfg}' and '{local_cfg}'. "
            "Copy config.example.json to config.json, set BELLONE_CONFIG_PATH, "
            "or provide BELLONE_DB_* and BELLONE_MQTT_* environment variables."
        )

    for section in ("mqtt", "database"):
        if section not in merged or not isinstance(merged[section], dict):
            raise ValueError(f"Missing required '{section}' section in configuration.")

    return cfg_path, merged


def validate_config() -> None:
    """Fail fast on startup if config still contains template placeholder values."""
    placeholders = {
        "your-mqtt-broker-host",
        "your-mqtt-username",
        "your-mqtt-password",
        "your-rds-host",
        "your-db-user",
        "your-db-password",
    }
    bad_fields = []
    for section in ("mqtt", "database"):
        for key, value in (config.get(section) or {}).items():
            if isinstance(value, str) and value.strip() in placeholders:
                bad_fields.append(f"{section}.{key}")
    if bad_fields:
        raise ValueError(
            "config.json still contains template placeholder values for: "
            + ", ".join(bad_fields)
            + ". Replace them with real deployment credentials before starting."
        )


CONFIG_JSON_PATH, config = _load_config()

# ============================================================
# MQTT CONFIGURATION
# ============================================================
mqtt_broker_details: dict[str, Any] = config["mqtt"]
print("✅ MQTT configuration loaded successfully")

# Cached MQTT payload (Centaurus caching logic + Bellone payload structure)
data_sendable_from_gvl: dict[str, Any] = {
    "device_type": "pumps",
    "data": {
        "device_type": "pumps",
        "items": []
    }
}

email_details: dict[str, str] = {
    'url': 'https://l94nyfvaf3.execute-api.ap-south-1.amazonaws.com/v1/device_update_status',
    'username': 'quantum_email_alerts_username',
    'password': 'pwd_email_alerts_user'
}
sendMqttData = True


class _ParameterConfigRequired(TypedDict):
    PLCVariableName: str
    PLCVariableDataType: Any
    MQTTVariableName: str
    dbWrite: bool


class ParameterConfig(_ParameterConfigRequired, total=False):
    columnName: str
    lastValue: Any
    email_sent_for_on: bool
    email_sent_for_off: bool


class _ItemConfigRequired(TypedDict):
    id: str
    name: str
    parameters: list[ParameterConfig]


class ItemConfig(_ItemConfigRequired, total=False):
    dbWrite: bool


class ControllerConfig(TypedDict):
    controller_name: str
    controller_net_id: str
    dbWrite: bool
    controllerObj: Any
    items: list[ItemConfig]


class DeviceTypeConfig(TypedDict):
    device_type: str
    mqtt_topic: str
    table: str
    frequency: int
    counter: int
    controllers: list[ControllerConfig]


parameter_list: list[DeviceTypeConfig] = [
    {
        "device_type": "pumps",
        "mqtt_topic": "bellonapumps",
        "table": "bellona_water_pumps",
        "frequency": 3600,
        "counter": 0,
        "controllers": [
            {
                "controller_name": "LIFT-AND-OVERHEAD-TANK-CX",
                "controller_net_id": '5.103.234.244.1.1',
                "dbWrite": True,
                "controllerObj": None,
                "items": [
                    {
                        "id": "overheadDomestic",
                        "name": "Overhead Domestic Tank",
                        "parameters": [
                            {
                                "PLCVariableName": "overheadDomesticTankLevelTotalCapacity",
                                "PLCVariableDataType": pyads.PLCTYPE_DINT,
                                "MQTTVariableName": "overheadDomesticTankLevelTotalCapacity",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "overheadDomesticTankLevelPercentage",
                                "PLCVariableDataType": pyads.PLCTYPE_INT,
                                "MQTTVariableName": "overheadDomesticTankLevelPercentage",
                                "columnName": "tank_level_percentage",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "overheadDomesticTankLiters",
                                "PLCVariableDataType": pyads.PLCTYPE_DINT,
                                "MQTTVariableName": "overheadDomesticTankLiters",
                                "columnName": "tank_level_litres",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "overheadDomesticTankTrend",
                                "PLCVariableDataType": pyads.PLCTYPE_INT,
                                "MQTTVariableName": "overheadDomesticTankTrend",
                                "dbWrite": True,
                            }
                        ]
                    },
                    {
                        "id": "overheadFlushTank",
                        "name": "Overhead Flush Water Tank",
                        "parameters": [
                            {
                                "PLCVariableName": "overheadFlushTankLevelTotalCapacity",
                                "PLCVariableDataType": pyads.PLCTYPE_DINT,
                                "MQTTVariableName": "overheadFlushTankLevelTotalCapacity",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "overheadFlushTankLevelPercentage",
                                "PLCVariableDataType": pyads.PLCTYPE_INT,
                                "MQTTVariableName": "overheadFlushTankLevelPercentage",
                                "columnName": "tank_level_percentage",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "overheadFlushTankLiters",
                                "PLCVariableDataType": pyads.PLCTYPE_DINT,
                                "MQTTVariableName": "overheadFlushTankLiters",
                                "columnName": "tank_level_litres",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "overheadFlushTankTrend",
                                "PLCVariableDataType": pyads.PLCTYPE_INT,
                                "MQTTVariableName": "overheadFlushTankTrend",
                                "dbWrite": True,
                            },
                        ]
                    },
                ]
            },
            {
                "controller_name": "FIRE-FIGHTING-PUMPS-SYSTEM-CX",
                "controller_net_id": '5.132.94.203.1.1',
                "dbWrite": True,
                "controllerObj": None,
                "items": [
                    {
                        "id": "underGroundFlushTank",
                        "name": "Underground Flush Tank",
                        "parameters": [
                            {
                                "PLCVariableName": "underGroundFlushTankLevelTotalCapacity",
                                "PLCVariableDataType": pyads.PLCTYPE_DINT,
                                "MQTTVariableName": "underGroundFlushTankLevelTotalCapacity",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "underGroundFlushTankLevelPercentage",
                                "PLCVariableDataType": pyads.PLCTYPE_INT,
                                "MQTTVariableName": "underGroundFlushTankLevelPercentage",
                                "columnName": "tank_level_percentage",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "underGroundFlushTankLiters",
                                "PLCVariableDataType": pyads.PLCTYPE_DINT,
                                "MQTTVariableName": "underGroundFlushTankLiters",
                                "columnName": "tank_level_litres",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "underGroundFlushTankTrend",
                                "PLCVariableDataType": pyads.PLCTYPE_INT,
                                "MQTTVariableName": "underGroundFlushTankTrend",
                                "dbWrite": True,
                            }
                        ]
                    },
                    {
                        "id": "underGroundDomestic",
                        "name": "Underground Domestic Tank",
                        "parameters": [
                            {
                                "PLCVariableName": "underGroundDomesticTankLevelTotalCapacity",
                                "PLCVariableDataType": pyads.PLCTYPE_DINT,
                                "MQTTVariableName": "underGroundDomesticTankLevelTotalCapacity",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "underGroundDomesticTankLevelPercentage",
                                "PLCVariableDataType": pyads.PLCTYPE_INT,
                                "MQTTVariableName": "underGroundDomesticTankLevelPercentage",
                                "columnName": "tank_level_percentage",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "underGroundDomesticTankLiters",
                                "PLCVariableDataType": pyads.PLCTYPE_DINT,
                                "MQTTVariableName": "underGroundDomesticTankLiters",
                                "columnName": "tank_level_litres",
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "underGroundDomesticTankTrend",
                                "PLCVariableDataType": pyads.PLCTYPE_INT,
                                "MQTTVariableName": "underGroundDomesticTankTrend",
                                "dbWrite": True,
                            }
                        ]
                    },
                ]
            },
            {
                "controller_name": "WATER-TANK-LEVEL-AND-PUMPS-SYSTEM-CX",
                "controller_net_id": '5.140.131.40.1.1',
                "dbWrite": True,
                "controllerObj": None,
                "items": [
                    {
                        "id": "domesticPump1",
                        "name": "Domestic Pump 1",
                        "parameters": [
                            {
                                "PLCVariableName": "domesticPump1RunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "domesticPump1TripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "domesticPump1DpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "domesticPump1ActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "overheadDomesticTankDataError",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "data_error",
                                "columnName": "data_error",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "overheadDomesticTankCommunicationError",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "communication_error",
                                "columnName": "communication_error",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                    {
                        "id": "domesticPump2",
                        "name": "Domestic Pump 2",
                        "parameters": [
                            {
                                "PLCVariableName": "domesticPump2RunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "domesticPump2TripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "domesticPump2DpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "domesticPump2ActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "underGroundDomesticTankDataError",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "data_error",
                                "columnName": "data_error",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "underGroundDomesticTankCommunicationError",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "communication_error",
                                "columnName": "communication_error",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                    {
                        "id": "flushingPump1",
                        "name": "Flushing Pump 1",
                        "parameters": [
                            {
                                "PLCVariableName": "flushingPump1RunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "flushingPump1TripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "flushingPump1DpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "flushingPump1ActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "underGroundFlushTankDataError",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "data_error",
                                "columnName": "data_error",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "underGroundFlushTankCommunicationError",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "communication_error",
                                "columnName": "communication_error",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                    {
                        "id": "flushingPump2",
                        "name": "Flushing Pump 2",
                        "parameters": [
                            {
                                "PLCVariableName": "flushingPump2RunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "flushingPump2TripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "flushingPump2DpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "flushingPump2ActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "overheadFlushTankDataError",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "data_error",
                                "columnName": "data_error",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "overheadFlushTankCommunicationError",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "communication_error",
                                "columnName": "communication_error",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                    {
                        "id": "DcbPump",
                        "name": "Dcb Pump",
                        "parameters": [
                            {
                                "PLCVariableName": "DcbPumpRunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "DcbPumpTripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "DcbPumpDpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "DcbPumpActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                ]
            },
            {
                "controller_name": "FIRE-FIGHTING-PUMPSSYSTEM-CX",
                "controller_net_id": '5.132.94.203.1.1',
                "dbWrite": True,
                "controllerObj": None,
                "items": [
                    {
                        "id": "sprinklerJockeyPump",
                        "name": "Sprinkler Jockey Pump",
                        "parameters": [
                            {
                                "PLCVariableName": "sprinklerJockeyPumpRunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "sprinklerJockeyPumpTripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "sprinklerJockeyPumpDpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "sprinklerJockeyPumpActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                    {
                        "id": "sprinklerMainPump",
                        "name": "Sprinkler Main Pump",
                        "parameters": [
                            {
                                "PLCVariableName": "sprinklerMainPumpRunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "sprinklerMainPumpTripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "sprinklerMainPumpDpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "sprinklerMainPumpActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                    {
                        "id": "boosterPump1",
                        "name": "Booster Pump 1",
                        "parameters": [
                            {
                                "PLCVariableName": "boosterPump1RunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "boosterPump1TripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "boosterPump1DpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "boosterPump1ActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                    {
                        "id": "boosterPump2",
                        "name": "Booster Pump 2",
                        "parameters": [
                            {
                                "PLCVariableName": "boosterPump2RunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "boosterPump2TripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "boosterPump2DpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "boosterPump2ActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                    {
                        "id": "hydrantJockeyPump",
                        "name": "Hydrant Jockey Pump",
                        "parameters": [
                            {
                                "PLCVariableName": "hydrantJockeyPumpRunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "hydrantJockeyPumpTripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "hydrantJockeyPumpDpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "hydrantJockeyPumpActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                    {
                        "id": "hydrantMainPump",
                        "name": "Hydrant Main Pump",
                        "parameters": [
                            {
                                "PLCVariableName": "hydrantMainPumpRunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "hydrantMainPumpTripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "hydrantMainPumpDpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "hydrantMainPumpActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                    {
                        "id": "dieselPump",
                        "name": "Diesel Pump",
                        "parameters": [
                            {
                                "PLCVariableName": "dieselPumpRunStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "RunStatus",
                                "columnName": "run_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "dieselPumpTripStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "TripStatus",
                                "columnName": "trip_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "dieselPumpDpStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "DPStatus",
                                "columnName": "DP_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                            {
                                "PLCVariableName": "dieselPumpActualStatus",
                                "PLCVariableDataType": pyads.PLCTYPE_BOOL,
                                "MQTTVariableName": "ActualStatus",
                                "columnName": "actual_status",
                                "lastValue": None,
                                "dbWrite": True,
                            },
                        ]
                    },
                ]
            },
            {
                "controller_name": "DIESEL-PUMP-FUEL-LEVEL-CX",
                "controller_net_id": '5.103.234.128.1.1',
                "dbWrite": True,
                "controllerObj": None,
                "items": [
                    {
                        "id": "dieselPumpFuel",
                        "name": "Diesel Pump Fuel Level",
                        "parameters": [
                            {
                                "PLCVariableName": "fuelLevel",
                                "PLCVariableDataType": pyads.PLCTYPE_REAL,
                                "MQTTVariableName": "fuelLevel",
                                "columnName": "fuelLevel",
                                "lastValue": None,
                                "dbWrite": True,
                            }
                        ]
                    }
                ]
            },
        ]
    }
]

pyads_datatype_map = {
    'REAL': pyads.PLCTYPE_REAL,
    'BOOL': pyads.PLCTYPE_BOOL
}

previous_temperature_reading = 0
temperature_difference_trigger = 0.005
fan_trigger_temperature = 30
fan_mode = 0  # 0- auto, 1-manual
fan_status = 0
