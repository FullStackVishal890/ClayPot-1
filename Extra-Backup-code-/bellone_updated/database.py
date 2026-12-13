from __future__ import annotations

import os
import time
from contextlib import suppress
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

import gvl
import mysql.connector
from mysql.connector import Error

if TYPE_CHECKING:
    from mysql.connector.types import MySQLConvertibleType

print("database module loaded")


def _sanitize_conn_params(params: dict[str, Any]) -> dict[str, Any]:
    """Return a clean copy of MySQL connection kwargs without meta-keys like 'enabled'."""
    cleaned = {k: v for k, v in params.items() if k != "enabled"}
    cleaned.setdefault("connection_timeout", 10)
    return cleaned


def _is_local_db_enabled(params: dict[str, Any] | None = None) -> bool:
    """Return True when local offline buffering MySQL is enabled and configured."""
    if os.environ.get("BELLONE_DISABLE_LOCAL_DB") == "1":
        return False
    raw = params if params is not None else gvl.config.get("local_database", {})
    if not isinstance(raw, dict):
        return False
    if raw.get("enabled") is False:
        return False
    return bool(raw.get("host"))


# Cloud and local database configuration from config.json (via gvl)
cloud_conn_params: dict[str, Any] = _sanitize_conn_params(dict(gvl.config["database"]))

local_conn_params: dict[str, Any] = _sanitize_conn_params(
    dict(
        gvl.config.get("local_database")
        or {
            "host": "localhost",
            "user": "root",
            "password": "root",
            "database": "local_bellona_db",
        }
    )
)

print("✅ Database configuration loaded successfully")

# Bellone table names
cloud_table = gvl.parameter_list[0].get("table", "bellona_water_pumps")
local_table = f"local_{cloud_table}"
alerts_table = "bellona_alerts"
blu_ticket_table = "bellona_blu_app_ticket_record"
cloud_diesel_table = "bellona_DieselPump_storage"
local_diesel_table = "local_bellona_DieselPump_storage"

# Reusable connection references (Centaurus connection reuse pattern)
_cloud_connection: Any = None
_local_connection: Any = None


def connect_with_retry(max_retries=3, wait_time=2, **kwargs):
    """Attempt to connect to MySQL with exponential backoff on transient/1040 errors."""
    delay = wait_time
    last_err: Exception | None = None
    for attempt in range(max_retries):
        try:
            conn = mysql.connector.connect(**kwargs)
            return conn
        except Error as err:
            last_err = err
            if getattr(err, "errno", None) == 1040:
                print(f"⚠️ Too many connections (1040). Waiting {delay}s before retrying...")
            else:
                print(f"⚠️ Connection attempt {attempt + 1} failed: {err}")
        except Exception as exc:
            last_err = exc
            print(f"❌ Unexpected connection error on attempt {attempt + 1}: {exc}")

        if attempt < max_retries - 1:
            time.sleep(delay)
            delay *= 2

    raise ConnectionError(
        f"❌ Could not establish database connection after {max_retries} retries: {last_err}"
    )


def _safe_rollback(conn: Any) -> None:
    """Rollback safely without raising if the underlying socket already dropped."""
    if conn is None:
        return
    with suppress(Exception):
        conn.rollback()


def _safe_close_cursor(cursor: Any) -> None:
    """Close a database cursor safely without raising."""
    if cursor is None:
        return
    with suppress(Exception):
        cursor.close()


def _safe_close_connection(conn: Any, label: str | None = None) -> None:
    """Close a MySQL connection directly without a blocking network ping."""
    if conn is None:
        return
    with suppress(Exception):
        conn.close()
        if label:
            print(f"✅ Closed {label} connection")


def _is_connection_alive(conn):
    """Verify connection is open and responsive using ping(reconnect=True)."""
    if conn is None:
        return False
    try:
        if not conn.is_connected():
            return False
        conn.ping(reconnect=True, attempts=1, delay=0)
        return True
    except Exception:
        return False


def get_cloud_connection():
    """Get or create reusable cloud database connection."""
    global _cloud_connection
    if _is_connection_alive(_cloud_connection):
        return _cloud_connection

    try:
        _cloud_connection = connect_with_retry(**cloud_conn_params)
        print("✅ Created new cloud connection")
        return _cloud_connection
    except Exception as e:
        print(f"❌ Failed to get cloud connection: {e}")
        _cloud_connection = None
        return None


def get_local_connection():
    """Get or create reusable local database connection."""
    global _local_connection
    if not _is_local_db_enabled():
        return None
    if _is_connection_alive(_local_connection):
        return _local_connection

    try:
        _local_connection = connect_with_retry(max_retries=2, wait_time=1, **local_conn_params)
        print("✅ Created new local connection")
        return _local_connection
    except Exception as e:
        print(f"❌ Failed to get local connection: {e}")
        _local_connection = None
        return None


def ensure_cloud_tables():
    """Ensure required Bellona cloud tables exist (idempotent; safe if user lacks DDL rights)."""
    conn = None
    cursor = None
    ddl_statements = [
        f"""
        CREATE TABLE IF NOT EXISTS {cloud_table} (
            id INT AUTO_INCREMENT PRIMARY KEY,
            pump_id VARCHAR(100) NOT NULL,
            pump_name VARCHAR(255) NOT NULL,
            run_status BOOLEAN NOT NULL DEFAULT FALSE,
            trip_status BOOLEAN NOT NULL DEFAULT FALSE,
            dt DATETIME NOT NULL,
            DP_status BOOLEAN NOT NULL DEFAULT FALSE,
            actual_status BOOLEAN NOT NULL DEFAULT FALSE
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {cloud_diesel_table} (
            id INT AUTO_INCREMENT PRIMARY KEY,
            fuelLevel DECIMAL(10, 2) NOT NULL,
            dt DATE NOT NULL,
            tm TIME NOT NULL,
            dttm DATETIME NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {alerts_table} (
            id INT AUTO_INCREMENT PRIMARY KEY,
            dt DATETIME NOT NULL,
            type INT NOT NULL,
            message TEXT NOT NULL,
            ack TINYINT(1) NOT NULL DEFAULT 0
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {blu_ticket_table} (
            id INT AUTO_INCREMENT PRIMARY KEY,
            alert_id INT,
            blu_id VARCHAR(100),
            resolved TINYINT(1) NOT NULL DEFAULT 0
        )
        """,
    ]
    try:
        conn = get_cloud_connection()
        if not conn:
            print("⚠️ Could not verify cloud tables at startup (cloud DB unreachable).")
            return False
        cursor = conn.cursor()
        for ddl in ddl_statements:
            cursor.execute(ddl)
        conn.commit()
        print("✅ Verified Bellona cloud database tables")
        return True
    except Exception as e:
        print(f"⚠️ Skipping cloud table verification: {e}")
        return False
    finally:
        _safe_close_cursor(cursor)


def close_connections():
    """Close cached cloud and local database connections."""
    global _cloud_connection, _local_connection

    cloud_conn, _cloud_connection = _cloud_connection, None
    local_conn, _local_connection = _local_connection, None

    _safe_close_connection(cloud_conn, "cloud")
    _safe_close_connection(local_conn, "local")


def _is_diesel_fuel_item(pump):
    """Return True when the payload represents Bellone's dieselPumpFuel item."""
    if not isinstance(pump, dict):
        return False
    return pump.get("item_id") == "dieselPumpFuel" or pump.get("id") == "dieselPumpFuel"


def _extract_pump_row(
    pump: dict[str, Any], timestamp: str
) -> tuple[str, str, bool, bool, str, bool, bool]:
    """
    Normalize either item_table_data or mqtt_item_data into a 7-column tuple for
    bellona_water_pumps / local_bellona_water_pumps:
    (pump_id, pump_name, run_status, trip_status, dt, DP_status, actual_status)
    """
    if "parameters" in pump and isinstance(pump["parameters"], dict):
        params = pump["parameters"]
        pump_id = pump.get("item_id") or pump.get("id")
        pump_name = pump.get("item_name") or pump.get("name")
        run_status = bool(params.get("RunStatus", False))
        trip_status = bool(params.get("TripStatus", False))
        dp_status = bool(params.get("DPStatus", False))
        actual_status = bool(params.get("ActualStatus", False))
    else:
        pump_id = pump.get("id") or pump.get("item_id")
        pump_name = pump.get("name") or pump.get("item_name")
        run_status = bool(pump.get("run_status", False))
        trip_status = bool(pump.get("trip_status", False))
        dp_status = bool(pump.get("DP_status", False))
        actual_status = bool(pump.get("actual_status", False))

    if not pump_id or not pump_name:
        raise ValueError(f"Missing pump id or name in payload: {pump}")

    return (
        str(pump_id),
        str(pump_name),
        run_status,
        trip_status,
        timestamp,
        dp_status,
        actual_status,
    )


def _extract_first_cell(row: Any, default: Any = 0) -> Any:
    """Return the first column value from a tuple, list, or dict cursor row."""
    if isinstance(row, dict):
        return next(iter(row.values()), default)
    if isinstance(row, (tuple, list)) and row:
        return row[0]
    return default


def _rows_to_mysql_params(
    rows: list[Any], keep_indices: list[int] | None = None
) -> list[tuple[MySQLConvertibleType, ...]]:
    """Normalize fetched cursor rows into MySQL executemany parameter tuples."""
    result: list[tuple[MySQLConvertibleType, ...]] = []
    for row in rows:
        row_tuple = tuple(row.values()) if isinstance(row, dict) else tuple(row)
        if keep_indices is not None:
            row_tuple = tuple(row_tuple[i] for i in keep_indices)
        result.append(cast("tuple[MySQLConvertibleType, ...]", row_tuple))
    return result


def _extract_diesel_fuel(diesel_pump_data):
    """Extract and round diesel fuel level from Bellone or Centaurus payload shapes."""
    if not isinstance(diesel_pump_data, dict):
        return None
    params = diesel_pump_data.get("parameters")
    raw_level = None
    if isinstance(params, dict):
        raw_level = params.get("fuelLevel", params.get("diesellevel"))
    if raw_level is None:
        raw_level = diesel_pump_data.get("fuelLevel")
    if raw_level is None:
        return None
    return round(float(raw_level), 2)


def _split_pump_and_diesel(pump_list, diesel_pump_data=None):
    """Separate regular water pump records from Bellone's dieselPumpFuel record."""
    water_pumps = []
    detected_diesel = diesel_pump_data
    for pump in pump_list or []:
        if _is_diesel_fuel_item(pump):
            if detected_diesel is None:
                detected_diesel = pump
        else:
            water_pumps.append(pump)
    return water_pumps, detected_diesel


def insert_pump_records_batch(pump_list, diesel_pump_data=None):
    """Insert multiple pump records using a single connection with local DB fallback."""
    water_pumps, diesel_data = _split_pump_and_diesel(pump_list, diesel_pump_data)
    print(f"Inserting {len(water_pumps)} pump records to database")

    cloud_success = insert_pump_batch_to_cloud(water_pumps, diesel_data)
    if not cloud_success:
        print("⚠️ Cloud insert failed, inserting to local database")
        insert_pump_batch_to_local(water_pumps, diesel_data)


def insert_pump_batch_to_cloud(pump_list, diesel_pump_data=None):
    """Insert batch of pump records (and optional diesel fuel) to Bellone cloud DB."""
    water_pumps, diesel_data = _split_pump_and_diesel(pump_list, diesel_pump_data)
    connection = None
    cursor = None
    overall_success = True

    try:
        connection = get_cloud_connection()
        if not connection:
            print("❌ Failed to connect to cloud database")
            return False

        cursor = connection.cursor()
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        if water_pumps:
            sql_pump = (
                f"INSERT INTO {cloud_table} "
                "(pump_id, pump_name, run_status, trip_status, dt, DP_status, actual_status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)"
            )

            pump_values: list[tuple[str, str, bool, bool, str, bool, bool]] = []
            valid_pumps = []
            for pump in water_pumps:
                try:
                    val = _extract_pump_row(pump, timestamp)
                    pump_values.append(val)
                    valid_pumps.append(pump)
                except Exception as prep_err:
                    pump_id = pump.get("item_id", pump.get("id", "unknown"))
                    print(f"⚠️ Failed to prepare pump {pump_id}: {prep_err}")

            if pump_values:
                try:
                    cursor.executemany(sql_pump, pump_values)
                    connection.commit()
                    print(f"✅ Inserted {len(pump_values)} water pump records to cloud")
                except Exception as batch_err:
                    print(f"❌ Error executing cloud batch insert: {batch_err}")
                    _safe_rollback(connection)

                    if not _is_connection_alive(connection):
                        global _cloud_connection
                        _cloud_connection = None
                        reconnected = get_cloud_connection()
                        if reconnected:
                            connection = reconnected
                            _safe_close_cursor(cursor)
                            cursor = connection.cursor()

                    print("⚠️ Attempting individual cloud inserts...")
                    failed_pumps = []
                    for pump_obj, val in zip(valid_pumps, pump_values, strict=True):
                        try:
                            cursor.execute(sql_pump, val)
                            connection.commit()
                        except Exception as row_err:
                            print(f"❌ Failed to insert record {val[0]}: {row_err}")
                            _safe_rollback(connection)
                            failed_pumps.append(pump_obj)

                    if failed_pumps:
                        print(f"⚠️ Saving {len(failed_pumps)} failed pump records to local DB")
                        insert_pump_batch_to_local(failed_pumps, None)
            elif water_pumps:
                print("⚠️ No valid water pump records to insert to cloud")

        if diesel_data is not None:
            fuel_level = _extract_diesel_fuel(diesel_data)
            if fuel_level is not None:
                try:
                    dt_str, tm_str = timestamp.split(" ")
                    sql_fuel = (
                        f"INSERT INTO {cloud_diesel_table} "
                        "(fuelLevel, dt, tm, dttm) VALUES (%s, %s, %s, %s)"
                    )
                    cursor.execute(sql_fuel, (fuel_level, dt_str, tm_str, timestamp))
                    connection.commit()
                    print(f"✅ Diesel fuel level {fuel_level}% inserted at {timestamp}")
                except Exception as diesel_err:
                    print(f"❌ Error inserting diesel fuel level to cloud: {diesel_err}")
                    _safe_rollback(connection)
                    local_insert_diesel_fuel_level(fuel_level)

        return overall_success

    except Exception as e:
        print(f"❌ Error in cloud batch insert: {e}")
        _safe_rollback(connection)
        return False
    finally:
        _safe_close_cursor(cursor)


def insert_pump_batch_to_local(pump_list, diesel_pump_data=None):
    """Insert batch of pump records (and optional diesel fuel) to Bellone local DB."""
    if not _is_local_db_enabled():
        return False
    water_pumps, diesel_data = _split_pump_and_diesel(pump_list, diesel_pump_data)
    connection = None
    cursor = None

    try:
        connection = get_local_connection()
        if not connection:
            print("❌ Failed to connect to local database")
            return False

        cursor = connection.cursor()
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        if water_pumps:
            sql_pump = (
                f"INSERT INTO {local_table} "
                "(pump_id, pump_name, run_status, trip_status, dt, DP_status, actual_status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)"
            )
            pump_values: list[tuple[str, str, bool, bool, str, bool, bool]] = []
            for pump in water_pumps:
                try:
                    pump_values.append(_extract_pump_row(pump, timestamp))
                except Exception as prep_err:
                    print(f"⚠️ Skipping invalid local pump record: {prep_err}")

            if pump_values:
                cursor.executemany(sql_pump, pump_values)
                print(f"✅ Inserted {len(pump_values)} water pump records to local")

        if diesel_data is not None:
            fuel_level = _extract_diesel_fuel(diesel_data)
            if fuel_level is not None:
                dt_str, tm_str = timestamp.split(" ")
                sql_fuel = (
                    f"INSERT INTO {local_diesel_table} "
                    "(fuelLevel, dt, tm, dttm) VALUES (%s, %s, %s, %s)"
                )
                cursor.execute(sql_fuel, (fuel_level, dt_str, tm_str, timestamp))
                print(f"✅ Inserted diesel fuel level {fuel_level}% locally")

        connection.commit()
        print("✅ All records committed to local database")
        return True

    except Exception as e:
        print(f"❌ Error in local batch insert: {e}")
        _safe_rollback(connection)
        return False
    finally:
        _safe_close_cursor(cursor)


def insert_record(data):
    """Insert a single pump or diesel fuel record using the batch pipeline."""
    print("data=-=-=-==-=", data)
    if _is_diesel_fuel_item(data):
        fuel_level = _extract_diesel_fuel(data)
        if fuel_level is not None:
            insert_diesel_fuel_level(fuel_level)
        return
    insert_pump_records_batch([data])


def local_insert_record(data):
    """Backward-compatible single local record insert."""
    print("data inserting in local db=-=-=-==-=")
    if _is_diesel_fuel_item(data):
        fuel_level = _extract_diesel_fuel(data)
        if fuel_level is not None:
            local_insert_diesel_fuel_level(fuel_level)
        return
    insert_pump_batch_to_local([data])


def insert_blu_ticket_record(alert_id, blu_ticket_id):
    """Insert Blu App ticket reference into bellona_blu_app_ticket_record."""
    mydb, mycursor = None, None
    try:
        mydb = connect_with_retry(**cloud_conn_params)
        mycursor = mydb.cursor()
        sql = f"INSERT INTO {blu_ticket_table} (alert_id, blu_id, resolved) VALUES (%s, %s, %s)"
        val = (alert_id, blu_ticket_id, 0)
        mycursor.execute(sql, val)
        mydb.commit()
        print(f"✅ {mycursor.rowcount} Blu ticket record inserted. Alert ID = {alert_id}, Blu ID = {blu_ticket_id}")
        return True
    except Error as e:
        print(f"❌ Error inserting Blu ticket record: {e}")
        return False
    except Exception as e:
        print(f"❌ Unexpected error inserting Blu ticket record: {e}")
        return False
    finally:
        _safe_close_cursor(mycursor)
        _safe_close_connection(mydb)


def get_previous_em_records():
    """Retrieve last positive kWh readings for meters em5, em6, em8."""
    mydb, mycursor = None, None
    try:
        mydb = connect_with_retry(**cloud_conn_params)
        mycursor = mydb.cursor()
        readings = []
        for meter in ("em5", "em6", "em8"):
            sql = (
                "SELECT kwh FROM quantum_electric_meters "
                "WHERE meter_id=%s AND kwh>0 ORDER BY id DESC LIMIT 1"
            )
            mycursor.execute(sql, (meter,))
            rows = mycursor.fetchall()
            readings.append(_extract_first_cell(rows[0]) if rows else 0)
        return readings
    except Exception as e:
        print(f"Error retrieving EM records: {e}")
        return [0, 0, 0]
    finally:
        _safe_close_cursor(mycursor)
        _safe_close_connection(mydb)


def transfer_and_delete_data(local_params, cloud_params, local_tbl, cloud_tbl):
    """Transfer buffered records from local_bellona_water_pumps to bellona_water_pumps."""
    if not _is_local_db_enabled(local_params):
        return
    close_connections()
    local_conn, cloud_conn = None, None
    local_cursor, cloud_cursor = None, None
    try:
        print("Inside data transfer process...")
        local_conn = mysql.connector.connect(**_sanitize_conn_params(local_params))
        local_cursor = local_conn.cursor()

        local_cursor.execute(f"SHOW TABLES LIKE '{local_tbl}'")
        if not local_cursor.fetchone():
            print(f"ℹ️ Local table '{local_tbl}' doesn't exist yet")
            return

        local_cursor.execute(f"SELECT COUNT(*) FROM {local_tbl}")
        record_count = int(_extract_first_cell(local_cursor.fetchone(), 0))
        if record_count == 0:
            print("No data to transfer.")
            return

        local_cursor.execute(f"SELECT * FROM {local_tbl}")
        rows = local_cursor.fetchall()
        description = local_cursor.description
        if not description:
            print(f"ℹ️ Local table '{local_tbl}' returned no column metadata.")
            return

        cloud_conn = connect_with_retry(**_sanitize_conn_params(cloud_params))
        cloud_cursor = cloud_conn.cursor()

        column_names = [col[0] for col in description if col[0] != "id"]
        columns = ", ".join(column_names)
        placeholders = ", ".join(["%s"] * len(column_names))
        keep_indices = [i for i, col in enumerate(description) if col[0] != "id"]
        filtered_rows = _rows_to_mysql_params(rows, keep_indices)

        sql_insert_query = f"INSERT INTO {cloud_tbl} ({columns}) VALUES ({placeholders})"
        cloud_cursor.executemany(sql_insert_query, filtered_rows)
        cloud_conn.commit()
        print(f"✅ {cloud_cursor.rowcount} records inserted to cloud.")

        local_cursor.execute(f"DELETE FROM {local_tbl}")
        local_conn.commit()
        print(f"✅ All records deleted from local table '{local_tbl}'.")
    except Exception as e:
        print(f"❌ Error during transfer: {e}")
        _safe_rollback(cloud_conn)
    finally:
        _safe_close_cursor(local_cursor)
        _safe_close_connection(local_conn)
        _safe_close_cursor(cloud_cursor)
        _safe_close_connection(cloud_conn)


def insert_pump_trip_alert(msg, level):
    """Insert an alert record into bellona_alerts."""
    mydb, mycursor = None, None
    try:
        mydb = connect_with_retry(**cloud_conn_params)
        mycursor = mydb.cursor()
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        sql = f"INSERT INTO {alerts_table} (dt, type, message, ack) VALUES (%s, %s, %s, %s)"
        val = (timestamp, level, msg, 0)
        mycursor.execute(sql, val)
        mydb.commit()
        alert_id = mycursor.lastrowid
        print(f"✅ Alert record inserted (ID={alert_id})")
        return alert_id
    except Exception as e:
        print(f"❌ Error inserting pump trip alert: {e}")
        return None
    finally:
        _safe_close_cursor(mycursor)
        _safe_close_connection(mydb)


def insert_diesel_fuel_level(fuel_level):
    """Insert diesel pump fuel level into bellona_DieselPump_storage with local fallback."""
    mydb, mycursor = None, None
    try:
        mydb = connect_with_retry(**cloud_conn_params)
        mycursor = mydb.cursor()
        current_time = datetime.now()
        sql = f"INSERT INTO {cloud_diesel_table} (fuelLevel, dt, tm, dttm) VALUES (%s, %s, %s, %s)"
        val = (
            round(float(fuel_level), 2),
            current_time.strftime('%Y-%m-%d'),
            current_time.strftime('%H:%M:%S'),
            current_time.strftime('%Y-%m-%d %H:%M:%S'),
        )
        mycursor.execute(sql, val)
        mydb.commit()
        print(f"✅ Diesel fuel level {fuel_level}% inserted at {current_time}")
    except Exception as e:
        print(f"❌ Error inserting diesel fuel level: {e}")
        local_insert_diesel_fuel_level(fuel_level)
    finally:
        _safe_close_cursor(mycursor)
        _safe_close_connection(mydb)


def local_insert_diesel_fuel_level(fuel_level):
    """Store diesel fuel level locally in local_bellona_DieselPump_storage."""
    if not _is_local_db_enabled():
        return
    mydb, mycursor = None, None
    try:
        mydb = mysql.connector.connect(**local_conn_params)
        mycursor = mydb.cursor()
        current_time = datetime.now()
        sql = f"INSERT INTO {local_diesel_table} (fuelLevel, dt, tm, dttm) VALUES (%s, %s, %s, %s)"
        val = (
            round(float(fuel_level), 2),
            current_time.strftime('%Y-%m-%d'),
            current_time.strftime('%H:%M:%S'),
            current_time.strftime('%Y-%m-%d %H:%M:%S'),
        )
        mycursor.execute(sql, val)
        mydb.commit()
        print(f"✅ Diesel fuel level {fuel_level}% inserted locally")
    except Exception as e:
        print(f"❌ Error inserting diesel fuel level locally: {e}")
    finally:
        _safe_close_cursor(mycursor)
        _safe_close_connection(mydb)


def transfer_diesel_data():
    """Transfer buffered diesel fuel records from local_bellona_DieselPump_storage to cloud."""
    if not _is_local_db_enabled():
        return
    local_conn, cloud_conn = None, None
    local_cursor, cloud_cursor = None, None
    try:
        local_conn = mysql.connector.connect(**local_conn_params)
        local_cursor = local_conn.cursor()

        local_cursor.execute(f"SHOW TABLES LIKE '{local_diesel_table}'")
        if not local_cursor.fetchone():
            print("ℹ️ Local diesel table doesn't exist yet")
            return

        local_cursor.execute(f"SELECT COUNT(*) FROM {local_diesel_table}")
        record_count = int(_extract_first_cell(local_cursor.fetchone(), 0))
        if record_count == 0:
            return

        local_cursor.execute(f"SELECT fuelLevel, dt, tm, dttm FROM {local_diesel_table}")
        rows = local_cursor.fetchall()

        cloud_conn = connect_with_retry(**cloud_conn_params)
        cloud_cursor = cloud_conn.cursor()

        sql_insert = f"INSERT INTO {cloud_diesel_table} (fuelLevel, dt, tm, dttm) VALUES (%s, %s, %s, %s)"
        cloud_cursor.executemany(sql_insert, _rows_to_mysql_params(rows))
        cloud_conn.commit()
        print(f"✅ {cloud_cursor.rowcount} diesel fuel records transferred to cloud")

        local_cursor.execute(f"DELETE FROM {local_diesel_table}")
        local_conn.commit()
    except Exception as e:
        print(f"❌ Error transferring diesel data: {e}")
        _safe_rollback(cloud_conn)
    finally:
        _safe_close_cursor(local_cursor)
        _safe_close_connection(local_conn)
        _safe_close_cursor(cloud_cursor)
        _safe_close_connection(cloud_conn)
