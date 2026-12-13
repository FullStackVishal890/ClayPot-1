import copy
import json
import os
import sys
import tempfile
import types
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

# Import real runtime packages when available; fall back to stubs only if unavailable
# (e.g., pyads raises FileNotFoundError on Windows without Beckhoff TcAdsDll.dll).
try:
    import pyads  # noqa: F401
except (ImportError, OSError):
    pyads_stub = types.ModuleType("pyads")
    pyads_stub.PLCTYPE_BOOL = "BOOL"
    pyads_stub.PLCTYPE_INT = "INT"
    pyads_stub.PLCTYPE_DINT = "DINT"
    pyads_stub.PLCTYPE_REAL = "REAL"
    pyads_stub.ADSError = Exception
    pyads_stub.Connection = MagicMock()
    sys.modules["pyads"] = pyads_stub

try:
    import mysql.connector  # noqa: F401
except ImportError:
    mysql_pkg = types.ModuleType("mysql")
    mysql_conn_mod = types.ModuleType("mysql.connector")

    class _MockMySQLError(Exception):
        def __init__(self, msg="", errno=None):
            super().__init__(msg)
            self.errno = errno

    mysql_conn_mod.Error = _MockMySQLError
    mysql_conn_mod.connect = MagicMock()
    mysql_pkg.connector = mysql_conn_mod
    sys.modules["mysql"] = mysql_pkg
    sys.modules["mysql.connector"] = mysql_conn_mod

try:
    import paho.mqtt.client  # noqa: F401
except ImportError:
    paho_pkg = types.ModuleType("paho")
    paho_mqtt_pkg = types.ModuleType("paho.mqtt")
    paho_client_mod = types.ModuleType("paho.mqtt.client")

    class _MockCallbackVersion:
        VERSION1 = 1

    paho_client_mod.CallbackAPIVersion = _MockCallbackVersion
    paho_client_mod.Client = MagicMock(return_value=MagicMock())
    paho_mqtt_pkg.client = paho_client_mod
    paho_pkg.mqtt = paho_mqtt_pkg
    sys.modules["paho"] = paho_pkg
    sys.modules["paho.mqtt"] = paho_mqtt_pkg
    sys.modules["paho.mqtt.client"] = paho_client_mod

# Point BELLONE_CONFIG_PATH to a temporary config file for isolated unit testing
_tmp_cfg = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
json.dump(
    {
        "mqtt": {
            "server_url": "localhost",
            "user": "bellona_user",
            "pass": "secret",
            "port": 1883,
        },
        "database": {
            "host": "cloud-host",
            "user": "cloud_user",
            "password": "cloud_password",
            "database": "bellona_db",
        },
        "local_database": {
            "host": "localhost",
            "user": "root",
            "password": "root",
            "database": "local_bellona_db",
        },
    },
    _tmp_cfg,
)
_tmp_cfg.close()
os.environ["BELLONE_CONFIG_PATH"] = _tmp_cfg.name

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gvl  # noqa: E402
import database as db  # noqa: E402
import mqtt_service  # noqa: E402
import plc  # noqa: E402
import web_service as ws  # noqa: E402
import main  # noqa: E402


class FakeCursor:
    def __init__(self, rows=None, tables=True):
        self.executed = []
        self.many_executed = []
        self._rows = rows or []
        self._tables = tables
        self.rowcount = 0
        self.lastrowid = 42
        self.description = [
            ("id",),
            ("pump_id",),
            ("pump_name",),
            ("run_status",),
            ("trip_status",),
            ("dt",),
            ("DP_status",),
            ("actual_status",),
        ]

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if "SELECT COUNT(*)" in sql:
            self._next_fetchone = (len(self._rows),)
        elif "SHOW TABLES" in sql:
            self._next_fetchone = ("local_bellona_DieselPump_storage",) if self._tables else None

    def executemany(self, sql, seq):
        items = list(seq)
        self.many_executed.append((sql, items))
        self.rowcount = len(items)

    def fetchone(self):
        return getattr(self, "_next_fetchone", None)

    def fetchall(self):
        return self._rows

    def close(self):
        pass


class FakeConn:
    def __init__(self, rows=None):
        self.cursor_obj = FakeCursor(rows=rows)
        self.committed = False
        self.rolled_back = False
        self.closed = False
        self._connected = True

    def is_connected(self):
        return self._connected and not self.closed

    def ping(self, reconnect=True, attempts=1, delay=0):
        return None

    def cursor(self):
        return self.cursor_obj

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True
        self._connected = False


class TestBelloneUpdated(unittest.TestCase):
    def setUp(self):
        db.close_connections()
        gvl.sendMqttData = True
        gvl.data_sendable_from_gvl["data"]["items"] = []
        main.dbWritten = False
        main.connection_lost_mailsend = False
        main.error_tracking.clear()

    def test_bellone_topics_and_tables(self):
        self.assertEqual(gvl.parameter_list[0]["mqtt_topic"], "bellonapumps")
        self.assertEqual(gvl.parameter_list[0]["table"], "bellona_water_pumps")
        self.assertEqual(mqtt_service.ASK_TOPIC, "bellonapumps-ask")
        self.assertEqual(db.cloud_table, "bellona_water_pumps")
        self.assertEqual(db.local_table, "local_bellona_water_pumps")
        self.assertEqual(db.alerts_table, "bellona_alerts")
        self.assertEqual(db.blu_ticket_table, "bellona_blu_app_ticket_record")
        self.assertEqual(db.cloud_diesel_table, "bellona_DieselPump_storage")
        self.assertEqual(db.local_diesel_table, "local_bellona_DieselPump_storage")
        self.assertEqual(db.cloud_conn_params["database"], "bellona_db")

    def test_batch_cloud_insert_no_auto_column_and_splits_diesel(self):
        cloud_conn = FakeConn()
        with patch.object(db, "get_cloud_connection", return_value=cloud_conn):
            pump_items = [
                {
                    "item_id": "domesticPump1",
                    "item_name": "Domestic Pump 1",
                    "parameters": {
                        "RunStatus": True,
                        "TripStatus": False,
                        "DPStatus": True,
                        "ActualStatus": True,
                    },
                },
                {
                    "item_id": "dieselPumpFuel",
                    "item_name": "Diesel Pump Fuel Level",
                    "parameters": {"fuelLevel": 78.456},
                },
            ]
            db.insert_pump_records_batch(pump_items)

        self.assertTrue(cloud_conn.committed)
        # Water pump insert uses 7 columns without 'auto' and excludes dieselPumpFuel
        sql_pump, rows = cloud_conn.cursor_obj.many_executed[0]
        self.assertIn("INSERT INTO bellona_water_pumps", sql_pump)
        self.assertNotIn("auto", sql_pump)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "domesticPump1")
        self.assertEqual(len(rows[0]), 7)

        # Diesel fuel inserted into bellona_DieselPump_storage
        diesel_sql, diesel_vals = cloud_conn.cursor_obj.executed[0]
        self.assertIn("INSERT INTO bellona_DieselPump_storage", diesel_sql)
        self.assertEqual(diesel_vals[0], 78.46)

    def test_local_fallback_handles_mqtt_items_and_diesel(self):
        local_conn = FakeConn()
        with patch.object(db, "get_cloud_connection", return_value=None), patch.object(
            db, "get_local_connection", return_value=local_conn
        ):
            pump_items = [
                {
                    "item_id": "flushingPump1",
                    "item_name": "Flushing Pump 1",
                    "parameters": {
                        "RunStatus": False,
                        "TripStatus": True,
                        "DPStatus": False,
                        "ActualStatus": False,
                    },
                },
                {
                    "item_id": "dieselPumpFuel",
                    "item_name": "Diesel Pump Fuel Level",
                    "parameters": {"fuelLevel": 42.1},
                },
            ]
            db.insert_pump_records_batch(pump_items)

        self.assertTrue(local_conn.committed)
        sql_pump, rows = local_conn.cursor_obj.many_executed[0]
        self.assertIn("INSERT INTO local_bellona_water_pumps", sql_pump)
        self.assertNotIn("auto", sql_pump)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "flushingPump1")
        self.assertEqual(rows[0][3], True)  # trip_status

        diesel_sql, diesel_vals = local_conn.cursor_obj.executed[0]
        self.assertIn("INSERT INTO local_bellona_DieselPump_storage", diesel_sql)
        self.assertEqual(diesel_vals[0], 42.1)

    def test_transfer_and_delete_data_uses_cloud_config(self):
        rows = [(1, "domesticPump1", "Domestic Pump 1", 1, 0, "2026-12-12 10:00:00", 1, 1)]
        local_conn = FakeConn(rows=rows)
        cloud_conn = FakeConn()

        with patch("mysql.connector.connect", return_value=local_conn), patch.object(
            db, "connect_with_retry", return_value=cloud_conn
        ) as retry_mock:
            db.transfer_and_delete_data(
                db.local_conn_params, db.cloud_conn_params, db.local_table, db.cloud_table
            )

        retry_mock.assert_called_once_with(**db.cloud_conn_params)
        self.assertTrue(cloud_conn.committed)
        self.assertTrue(local_conn.committed)
        self.assertTrue(any("DELETE FROM local_bellona_water_pumps" in s for s, _ in local_conn.cursor_obj.executed))

    def test_mqtt_connect_orders_auth_and_tls_before_connect(self):
        call_order = []
        mock_client = MagicMock()
        mock_client.username_pw_set.side_effect = lambda *a: call_order.append("auth")
        mock_client.tls_set.side_effect = lambda **kw: call_order.append("tls")
        mock_client.connect.side_effect = lambda *a: call_order.append("connect")
        mock_client.loop_start.side_effect = lambda: call_order.append("loop_start")

        old_tls = mqtt_service._tls_configured
        old_loop = mqtt_service._loop_started
        old_broker = dict(gvl.mqtt_broker_details)
        try:
            mqtt_service._tls_configured = False
            mqtt_service._loop_started = False
            gvl.mqtt_broker_details = {
                "server_url": "broker.example.com",
                "user": "u",
                "pass": "p",
                "port": 8883,
            }
            with patch.object(mqtt_service, "mqttc", mock_client):
                mqtt_service.connect()
            self.assertEqual(call_order, ["auth", "tls", "connect", "loop_start"])
        finally:
            mqtt_service._tls_configured = old_tls
            mqtt_service._loop_started = old_loop
            gvl.mqtt_broker_details = old_broker

    def test_flushing_trip_case_insensitive_blu_app_and_dcb_no_crash(self):
        with patch.object(ws, "sendBluAlertforFlushing", return_value={"data": {"id": "SR-99"}}) as flush_mock, patch.object(
            ws, "sendMail"
        ) as mail_mock, patch.object(db, "insert_pump_trip_alert", return_value=1), patch.object(
            mqtt_service, "publish"
        ) as mqtt_pub:
            param = {"PLCVariableName": "flushingPump1TripStatus", "lastValue": False}
            item = {"id": "flushingPump1", "name": "Flushing Pump 1"}
            changed = main._handle_trip_status(item, param, True, "Sat, 12 December 2026", "10:00 PM")
            self.assertTrue(changed)
            flush_mock.assert_called_once()
            mail_mock.assert_called_once()
            mqtt_pub.assert_called_with("bellona_alerts", "new-alert-notification")

            # Non-domestic/non-flush pump (Dcb Pump) must not raise UnboundLocalError
            dcb_param = {"PLCVariableName": "DcbPumpTripStatus", "lastValue": False}
            dcb_item = {"id": "DcbPump", "name": "Dcb Pump"}
            changed_dcb = main._handle_trip_status(dcb_item, dcb_param, True, "Sat, 12 December 2026", "10:00 PM")
            self.assertTrue(changed_dcb)

    def test_fire_pump_actual_status_email_dedup_and_bellone_mqtt_shape(self):
        # Fire pump ON sends email once; repeated transition without OFF doesn't duplicate
        param = {"PLCVariableName": "hydrantMainPumpActualStatus", "lastValue": False}
        item = {"id": "hydrantMainPump", "name": "Hydrant Main Pump"}
        with patch.object(ws, "sendMail") as mail_mock:
            changed1 = main._handle_actual_status(item, param, True, "Sat, 12 December 2026", None, None)
            self.assertTrue(changed1)
            self.assertEqual(mail_mock.call_count, 1)
            self.assertIn("Bellona Fire Pump Alert", mail_mock.call_args[0][0])

            # Simulate staying ON -> no new email
            changed2 = main._handle_actual_status(item, param, True, "Sat, 12 December 2026", None, None)
            self.assertFalse(changed2)
            self.assertEqual(mail_mock.call_count, 1)

        # Bellone MQTT payload caching keeps {"device_type": "pumps", "data": {"device_type": "pumps", "items": [...]}}
        main._update_mqtt_cache({"item_id": "domesticPump1", "item_name": "Domestic Pump 1", "parameters": {"RunStatus": True}})
        main._update_mqtt_cache({"item_id": "domesticPump1", "item_name": "Domestic Pump 1", "parameters": {"RunStatus": False}})
        items = gvl.data_sendable_from_gvl["data"]["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["parameters"]["RunStatus"], False)

    def test_process_one_cycle_10min_batch_and_mqtt_publish(self):
        # Mock PLC reads for all Bellone controllers
        def fake_read(var_name, dtype):
            if "fuelLevel" in var_name:
                return 65.5
            if dtype == "INT" or dtype == "DINT":
                return 80
            return False

        fake_plc = MagicMock()
        fake_plc.read_by_name.side_effect = fake_read

        # Deepcopy parameter_list so test doesn't mutate module state permanently
        orig_params = gvl.parameter_list
        gvl.parameter_list = copy.deepcopy(orig_params)
        try:
            with patch("pyads.Connection", return_value=fake_plc), patch.object(
                db, "transfer_and_delete_data"
            ) as t_pumps, patch.object(db, "transfer_diesel_data") as t_diesel, patch.object(
                db, "insert_pump_records_batch"
            ) as batch_mock, patch.object(db, "close_connections") as close_mock, patch.object(
                mqtt_service, "publish"
            ) as mqtt_pub:
                main._process_one_cycle(datetime(2026, 12, 12, 10, 20, 0))

            t_pumps.assert_called_once()
            t_diesel.assert_called_once()
            batch_mock.assert_called_once()
            all_pumps_arg, diesel_arg = batch_mock.call_args[0]
            self.assertTrue(all(p["item_id"] != "dieselPumpFuel" for p in all_pumps_arg))
            self.assertEqual(diesel_arg["item_id"], "dieselPumpFuel")
            close_mock.assert_called_once()

            mqtt_pub.assert_called_once()
            topic_arg, payload_arg = mqtt_pub.call_args[0]
            self.assertEqual(topic_arg, "bellonapumps")
            decoded = json.loads(payload_arg)
            self.assertEqual(decoded["device_type"], "pumps")
            self.assertIn("items", decoded["data"])
            self.assertGreater(len(decoded["data"]["items"]), 0)
        finally:
            gvl.parameter_list = orig_params

    def test_alerts_blu_ticket_diesel_transfer_and_tank_errors(self):
        cloud_conn = FakeConn()
        with patch.object(db, "connect_with_retry", return_value=cloud_conn):
            alert_id = db.insert_pump_trip_alert("Domestic Pump 1 has tripped", 1)
            self.assertEqual(alert_id, 42)
            ok = db.insert_blu_ticket_record(alert_id, "SR-100")
            self.assertTrue(ok)
        self.assertIn("INSERT INTO bellona_alerts", cloud_conn.cursor_obj.executed[0][0])
        self.assertIn("INSERT INTO bellona_blu_app_ticket_record", cloud_conn.cursor_obj.executed[1][0])

        # Diesel transfer from local_bellona_DieselPump_storage to bellona_DieselPump_storage
        local_diesel_conn = FakeConn(rows=[(55.25, "2026-12-12", "10:00:00", "2026-12-12 10:00:00")])
        cloud_diesel_conn = FakeConn()
        with patch("mysql.connector.connect", return_value=local_diesel_conn), patch.object(
            db, "connect_with_retry", return_value=cloud_diesel_conn
        ):
            db.transfer_diesel_data()
        self.assertIn(
            "INSERT INTO bellona_DieselPump_storage",
            cloud_diesel_conn.cursor_obj.many_executed[0][0],
        )
        self.assertTrue(
            any("DELETE FROM local_bellona_DieselPump_storage" in s for s, _ in local_diesel_conn.cursor_obj.executed)
        )

        # Tank data_error and communication_error transitions do not raise NameError
        with patch.object(db, "insert_pump_trip_alert", return_value=1), patch.object(
            mqtt_service, "publish"
        ), patch.object(ws, "sendMail") as mail_mock:
            err_param = {"PLCVariableName": "overheadDomesticTankDataError", "lastValue": False}
            err_item = {"id": "domesticPump1", "name": "Domestic Pump 1"}
            main._handle_tank_error_param(err_item, err_param, True, "data_error", "Sat, 12 December 2026", "10:00 PM")
            mail_mock.assert_called_once()

        # PLC availability check closes every controller connection
        fake_conn = MagicMock()
        fake_conn.read_by_name.return_value = True
        with patch("pyads.Connection", return_value=fake_conn):
            plc.check_controller_availability()
        self.assertEqual(fake_conn.open.call_count, len(gvl.parameter_list[0]["controllers"]))
        self.assertEqual(fake_conn.close.call_count, len(gvl.parameter_list[0]["controllers"]))

    def test_plc_ads_fallback_mock_and_error(self):
        import plc_ads

        fallback = plc_ads._FallbackPyADS()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BELLONE_MOCK_PLC", None)
            with self.assertRaises(RuntimeError):
                fallback.Connection("5.103.234.244.1.1", 851)

        with patch.dict(os.environ, {"BELLONE_MOCK_PLC": "1"}):
            conn = fallback.Connection("5.103.234.244.1.1", 851)
            conn.open()
            self.assertTrue(conn.read_by_name("GVL.controller_available", fallback.PLCTYPE_BOOL))
            self.assertEqual(conn.read_by_name("GVL.fuelLevel", fallback.PLCTYPE_REAL), 50.0)
            self.assertEqual(conn.read_by_name("GVL.tank", fallback.PLCTYPE_INT), 50)
            self.assertFalse(conn.read_by_name("GVL.pumpRun", fallback.PLCTYPE_BOOL))
            conn.close()

    def test_cloud_hardening_config_mqtt_db_and_repeater(self):
        # 1. MQTT host normalization strips URI schemes and paths
        self.assertEqual(mqtt_service._normalize_broker_host("mqtt://broker.example.com:8883/ws"), "broker.example.com")
        self.assertEqual(mqtt_service._normalize_broker_host("broker.example.com"), "broker.example.com")

        # 2. Placeholder detection and env var overrides
        orig_cfg = copy.deepcopy(gvl.config)
        try:
            gvl.config["database"]["host"] = "your-rds-host"
            with self.assertRaises(ValueError):
                gvl.validate_config()

            with patch.dict(
                os.environ,
                {
                    "BELLONE_DB_HOST": "prod-rds.example.com",
                    "BELLONE_MQTT_SERVER_URL": "mqtt.example.com",
                    "BELLONE_DISABLE_LOCAL_DB": "1",
                },
            ):
                overridden = gvl._apply_env_overrides(orig_cfg)
                self.assertEqual(overridden["database"]["host"], "prod-rds.example.com")
                self.assertEqual(overridden["mqtt"]["server_url"], "mqtt.example.com")
                self.assertFalse(db._is_local_db_enabled(overridden["local_database"]))
        finally:
            gvl.config = orig_cfg

        # 3. ensure_cloud_tables runs idempotent CREATE TABLE IF NOT EXISTS statements
        cloud_conn = FakeConn()
        with patch.object(db, "get_cloud_connection", return_value=cloud_conn):
            self.assertTrue(db.ensure_cloud_tables())
        self.assertTrue(cloud_conn.committed)
        self.assertEqual(len(cloud_conn.cursor_obj.executed), 4)
        self.assertTrue(all("CREATE TABLE IF NOT EXISTS" in sql for sql, _ in cloud_conn.cursor_obj.executed))

        # 4. Partial cloud pump failure must not duplicate diesel insert locally
        partial_conn = FakeConn()
        partial_conn.cursor_obj.executemany = MagicMock(side_effect=Exception("batch fail"))

        def fail_pump_succeed_diesel(sql, params=None):
            if "bellona_water_pumps" in sql:
                raise Exception("pump insert fail")
            partial_conn.cursor_obj.executed.append((sql, params))

        partial_conn.cursor_obj.execute = fail_pump_succeed_diesel
        with patch.object(db, "get_cloud_connection", return_value=partial_conn), patch.object(
            db, "insert_pump_batch_to_local"
        ) as local_batch_mock:
            pump_items = [
                {
                    "item_id": "domesticPump1",
                    "item_name": "Domestic Pump 1",
                    "parameters": {"RunStatus": True, "TripStatus": False, "DPStatus": True, "ActualStatus": True},
                },
                {
                    "item_id": "dieselPumpFuel",
                    "item_name": "Diesel Pump Fuel Level",
                    "parameters": {"fuelLevel": 60.0},
                },
            ]
            db.insert_pump_records_batch(pump_items)
        # Only failed water pumps are buffered locally; diesel succeeded on cloud
        local_batch_mock.assert_called_once()
        self.assertIsNone(local_batch_mock.call_args[0][1])

        # 5. data_retrieval_repeater survives transient exceptions in _process_one_cycle
        calls = {"n": 0}

        def flaky_cycle():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("transient error")
            raise KeyboardInterrupt()

        with patch.object(main, "_process_one_cycle", side_effect=flaky_cycle), patch("time.sleep"):
            with self.assertRaises(KeyboardInterrupt):
                main.data_retrieval_repeater()
        self.assertEqual(calls["n"], 2)

        # 6. Startup PLC gate can be bypassed with BELLONE_SKIP_STARTUP_PLC_CHECK=1
        with patch.dict(os.environ, {"BELLONE_SKIP_STARTUP_PLC_CHECK": "1"}):
            plc.check_controller_availability()

        # 7. Graceful shutdown closes DB without network ping and stops MQTT loop cleanly
        cached_cloud = FakeConn()
        cached_cloud.is_connected = MagicMock(side_effect=AssertionError("should not ping on close"))
        cached_local = FakeConn()
        cached_local.is_connected = MagicMock(side_effect=AssertionError("should not ping on close"))
        db._cloud_connection = cached_cloud
        db._local_connection = cached_local
        db.close_connections()
        self.assertTrue(cached_cloud.closed)
        self.assertTrue(cached_local.closed)
        self.assertIsNone(db._cloud_connection)
        self.assertIsNone(db._local_connection)

        old_loop = mqtt_service._loop_started
        try:
            mqtt_service._loop_started = True
            mock_mqtt = MagicMock()
            with patch.object(mqtt_service, "mqttc", mock_mqtt):
                mqtt_service.disconnect()
            mock_mqtt.loop_stop.assert_called_once()
            mock_mqtt.disconnect.assert_called_once()
            self.assertFalse(mqtt_service._loop_started)
        finally:
            mqtt_service._loop_started = old_loop


def tearDownModule():
    try:
        os.remove(_tmp_cfg.name)
    except OSError:
        pass


if __name__ == "__main__":
    unittest.main()
