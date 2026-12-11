import mysql.connector
from datetime import datetime
import time
import gvl
import logging
from mysql.connector import pooling

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

print("database connected")

# Create connection pools
cloud_pool = None
local_pool = None

def init_connection_pools():
    global cloud_pool, local_pool
    
    try:
        # Cloud database connection pool
        cloud_pool = mysql.connector.pooling.MySQLConnectionPool(
            pool_name="cloud_pool",
            pool_size=5,
            pool_reset_session=True,
            host="claypot-db-instance.ci3ywfy1btrn.ap-south-1.rds.amazonaws.com",
            user="claypot_db_user",
            password="Claypot#2202$",
            database="centaurus_db",
            autocommit=False
        )
        logger.info("Cloud connection pool initialized for tank")
    except Exception as e:
        logger.error(f"Error initializing cloud connection pool: {e}")
        cloud_pool = None
    
    try:
        # Local database connection pool
        local_pool = mysql.connector.pooling.MySQLConnectionPool(
            pool_name="local_pool",
            pool_size=3,
            pool_reset_session=True,
            host="localhost",
            user="root",
            password="root",
            database="local_centaurus_db",
            autocommit=False
        )
        logger.info("Local connection pool initialized for tank")
    except Exception as e:
        logger.error(f"Error initializing local connection pool: {e}")
        local_pool = None

# Initialize pools on module import
init_connection_pools()

def get_cloud_connection():
    """Get a connection from cloud pool with retry logic"""
    if not cloud_pool:
        return None
    
    max_retries = 3
    for attempt in range(max_retries):
        try:
            connection = cloud_pool.get_connection()
            if connection.is_connected():
                return connection
        except Exception as e:
            logger.warning(f"Attempt {attempt + 1} to get cloud connection failed: {e}")
            if attempt < max_retries - 1:
                time.sleep(1)
    return None

def get_local_connection():
    """Get a connection from local pool with retry logic"""
    if not local_pool:
        return None
    
    max_retries = 3
    for attempt in range(max_retries):
        try:
            connection = local_pool.get_connection()
            if connection.is_connected():
                return connection
        except Exception as e:
            logger.warning(f"Attempt {attempt + 1} to get local connection failed: {e}")
            if attempt < max_retries - 1:
                time.sleep(1)
    return None

def safe_close(cursor, connection):
    """Safely close cursor and connection"""
    try:
        if cursor:
            cursor.close()
    except Exception:
        pass
    
    try:
        if connection and connection.is_connected():
            connection.close()
    except Exception:
        pass

# ===========================================
# Batch Insertion Functions for Tank Records
# ===========================================

def insert_tank_records_batch(data_list):
    """Insert multiple tank records in a batch with single connection"""
    logger.info(f"Inserting {len(data_list)} tank records to database")
    
    # Try cloud first
    cloud_success = insert_tank_batch_to_cloud(data_list)
    
    if not cloud_success:
        logger.warning("Cloud insert failed, inserting to local database")
        insert_tank_batch_to_local(data_list)

def insert_tank_batch_to_cloud(data_list):
    """Insert batch of tank records to cloud database with single connection"""
    connection = None
    cursor = None
    
    try:
        connection = get_cloud_connection()
        if not connection:
            logger.error("Failed to connect to cloud database")
            return False
        
        cursor = connection.cursor()
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        
        sql = """
            INSERT INTO centaurus_water_tanks
            (tank_id, tank_name, tank_level_percentage, tank_level_litres, dt)
            VALUES (%s, %s, %s, %s, %s)
        """
        
        # Prepare all values
        all_values = []
        for data in data_list:
            val = (
                data.get("id", ""),
                data.get("name", ""),
                data.get("tank_level_percentage", 0),
                data.get("tank_level_litres", 0),
                timestamp
            )
            all_values.append(val)
        
        # Execute batch insert
        cursor.executemany(sql, all_values)
        connection.commit()
        
        logger.info(f"Successfully inserted {len(data_list)} tank records to cloud database")
        return True
        
    except mysql.connector.Error as err:
        logger.error(f"Cloud database error: {err}")
        # Handle Too-many-connections (error 1040)
        if getattr(err, "errno", None) == 1040:
            logger.warning("MySQL overloaded, falling back to local database")
        return False
    except Exception as e:
        logger.error(f"Unexpected error in cloud batch insert: {e}")
        return False
    finally:
        safe_close(cursor, connection)

def insert_tank_batch_to_local(data_list):
    """Insert batch of tank records to local database with single connection"""
    connection = None
    cursor = None
    
    try:
        connection = get_local_connection()
        if not connection:
            logger.error("Failed to connect to local database")
            return False
        
        cursor = connection.cursor()
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        
        sql = """
            INSERT INTO local_centaurus_water_tanks
            (tank_id, tank_name, tank_level_percentage, tank_level_litres, dt)
            VALUES (%s, %s, %s, %s, %s)
        """
        
        # Prepare all values
        all_values = []
        for data in data_list:
            val = (
                data.get("id", ""),
                data.get("name", ""),
                data.get("tank_level_percentage", 0),
                data.get("tank_level_litres", 0),
                timestamp
            )
            all_values.append(val)
        
        # Execute batch insert
        cursor.executemany(sql, all_values)
        connection.commit()
        
        logger.info(f"Successfully inserted {len(data_list)} tank records to local database")
        return True
        
    except mysql.connector.Error as err:
        logger.error(f"Local database error: {err}")
        return False
    except Exception as e:
        logger.error(f"Unexpected error in local batch insert: {e}")
        return False
    finally:
        safe_close(cursor, connection)

# ===========================================
# Original Functions (Kept for backward compatibility)
# ===========================================

def insert_tank_record(data):
    """Single tank record insert (for backward compatibility)"""
    insert_tank_records_batch([data])

def local_insert_tank_record(data):
    """Single local tank record insert (for backward compatibility)"""
    insert_tank_batch_to_local([data])

def insert_alert(data):
    """Insert alert record"""
    msg = f"{data.get('pump_name', 'Unknown')} - Status: {'ON' if data.get('run_status') == 2 else 'OFF'}"
    
    connection = None
    cursor = None
    
    try:
        connection = get_cloud_connection()
        if not connection:
            logger.error("Cloud connection unavailable for alert")
            return False
            
        cursor = connection.cursor()
        now = datetime.now()
        dt, tm = now.strftime('%Y-%m-%d'), now.strftime('%H:%M:%S')
        dttm = now.strftime('%Y-%m-%d %H:%M:%S')
        
        sql = "INSERT INTO centaurus_alerts (dt,tm,dttm,type,message,ack) VALUES (%s,%s,%s,%s,%s,%s)"
        val = (dt, tm, dttm, 3, msg, 0)
        
        cursor.execute(sql, val)
        connection.commit()
        
        logger.info(f"{cursor.rowcount} alert record inserted.")
        return True
        
    except mysql.connector.Error as err:
        logger.error(f"MySQL Error while inserting alert: {err}")
        return False
    except Exception as e:
        logger.error(f"General Error while inserting alert: {e}")
        return False
    finally:
        safe_close(cursor, connection)

# ===========================================
# Data Sync Functions
# ===========================================

# Connection parameters for data sync
local_conn_params = {
    'host': 'localhost',
    'user': 'root',
    'password': 'root',
    'database': 'local_centaurus_db'
}

cloud_conn_params = {
    'host': 'claypot-db-instance.ci3ywfy1btrn.ap-south-1.rds.amazonaws.com',
    'user': 'claypot_db_user',
    'password': 'Claypot#2202$',
    'database': 'centaurus_db'
}

# Table names
local_table = 'local_centaurus_water_tanks'
cloud_table = 'centaurus_water_tanks'

def transfer_and_delete_data(local_conn_params, cloud_conn_params, local_table, cloud_table):
    """Transfer data from local to cloud and delete from local"""
    local_conn = None
    cloud_conn = None
    local_cursor = None
    cloud_cursor = None
    
    try:
        logger.info("Starting tank data transfer from local to cloud...")
        
        # Connect to local database
        local_conn = mysql.connector.connect(**local_conn_params)
        local_cursor = local_conn.cursor()
        
        # Check if data exists
        local_cursor.execute(f"SELECT COUNT(*) FROM {local_table}")
        record_count = local_cursor.fetchone()[0]
        logger.info(f"Tank records in local table: {record_count}")
        
        if record_count == 0:
            logger.info("No tank data to transfer.")
            return
        
        # Retrieve data
        local_cursor.execute(f"SELECT * FROM {local_table}")
        rows = local_cursor.fetchall()
        
        # Connect to cloud database
        cloud_conn = mysql.connector.connect(**cloud_conn_params)
        cloud_cursor = cloud_conn.cursor()
        
        # Get column names
        column_names = [i[0] for i in local_cursor.description if i[0] != 'id']
        columns = ', '.join(column_names)
        placeholders = ', '.join(['%s'] * len(column_names))
        
        # Insert data to cloud using batch insert
        sql_insert_query = f"INSERT INTO {cloud_table} ({columns}) VALUES ({placeholders})"
        filtered_rows = [
            tuple(row[i] for i in range(len(row)) if local_cursor.description[i][0] != 'id')
            for row in rows
        ]
        
        cloud_cursor.executemany(sql_insert_query, filtered_rows)
        cloud_conn.commit()
        
        logger.info(f"{cloud_cursor.rowcount} tank records transferred to cloud.")
        
        # Delete from local
        local_cursor.execute(f"DELETE FROM {local_table}")
        local_conn.commit()
        
        logger.info(f"Tank records deleted from local table '{local_table}'.")
        
    except mysql.connector.Error as error:
        logger.error(f"Error during tank data transfer: {error}")
    except Exception as e:
        logger.error(f"Unexpected error during tank data transfer: {e}")
    finally:
        if local_cursor:
            local_cursor.close()
        if local_conn and local_conn.is_connected():
            local_conn.close()
        if cloud_cursor:
            cloud_cursor.close()
        if cloud_conn and cloud_conn.is_connected():
            cloud_conn.close()


# import mysql.connector
# from datetime import datetime
# import time
# import gvl

# print("database connected")


# def insert_alert(data):
#     mydb = None
#     mycursor = None
#     msg = f"{data['pump_name']} - Status: {'ON' if data['run_status'] == 2 else 'OFF'}"
#     try:
#         mydb = mysql.connector.connect(
#             host="claypot-db-instance.ci3ywfy1btrn.ap-south-1.rds.amazonaws.com",
#             user="claypot_db_user",
#             password="Claypot#2202$",
#             database="centaurus_db"
#         )
#         mycursor = mydb.cursor()
#         now = datetime.now()
#         dt, tm = now.strftime('%Y-%m-%d'), now.strftime('%H:%M:%S')
#         dttm = now.strftime('%Y-%m-%d %H:%M:%S')
#         sql = "INSERT INTO centaurus_alerts (dt,tm,dttm,type,message,ack) VALUES (%s,%s,%s,%s,%s,%s)"
#         val = (dt, tm, dttm, 3, msg, 0)
#         mycursor.execute(sql, val)
#         mydb.commit()
#         print(mycursor.rowcount, "alert record inserted.")
#         return True
#     except mysql.connector.Error as err:
#         print("MySQL Error while inserting data into alert table:", err)
#     except Exception as e:
#         print("General Error while inserting data into alert table:", e)
#     finally:
#         if mycursor:
#             try:
#                 mycursor.close()
#             except Exception as e:
#                 print("Error closing cursor:", e)
#         if mydb and mydb.is_connected():
#             try:
#                 mydb.close()
#             except Exception as e:
#                 print("Error closing connection:", e)


# # ----------------------------------------------------------------
# # Self‑healing tank insertion
# # ----------------------------------------------------------------
# def insert_tank_record(data):
#     print(data)
#     mydb = None
#     mycursor = None
#     retry_delay = 5
#     max_delay = 60

#     while True:
#         try:
#             mydb = mysql.connector.connect(
#                 host="claypot-db-instance.ci3ywfy1btrn.ap-south-1.rds.amazonaws.com",
#                 user="claypot_db_user",
#                 password="Claypot#2202$",
#                 database="centaurus_db"
#             )
#             mycursor = mydb.cursor()
#             timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
#             sql = """
#             INSERT INTO centaurus_water_tanks
#             (tank_id, tank_name, tank_level_percentage, tank_level_litres, dt)
#             VALUES (%s, %s, %s, %s, %s)
#             """
#             val = (
#                 data["id"],
#                 data["name"],
#                 data["tank_level_percentage"],
#                 data["tank_level_litres"],
#                 timestamp
#             )
#             mycursor.execute(sql, val)
#             mydb.commit()
#             print(mycursor.rowcount, "tank record inserted.")
#             return True

#         except mysql.connector.Error as err:
#             print("MySQL Error while inserting data into centaurus_water_tanks:", err)
#             # Handle Too‑many‑connections (error 1040)
#             if getattr(err, "errno", None) == 1040:
#                 print(f"MySQL overloaded, saving locally and retrying in {retry_delay}s...")
#                 local_insert_tank_record(data)
#                 time.sleep(retry_delay)
#                 retry_delay = min(retry_delay * 2, max_delay)
#                 continue  # retry again
#             else:
#                 local_insert_tank_record(data)
#                 return False

#         except Exception as e:
#             print("General Error while inserting data into centaurus_water_tanks:", e)
#             local_insert_tank_record(data)
#             return False

#         finally:
#             if mycursor:
#                 try:
#                     mycursor.close()
#                 except Exception as e:
#                     print("Error closing cursor:", e)
#             if mydb and mydb.is_connected():
#                 try:
#                     mydb.close()
#                 except Exception as e:
#                     print("Error closing DB connection:", e)
#         break  # safety break


# # -----------------------------------------------------------
# # Local insert (unchanged)
# # -----------------------------------------------------------
# def local_insert_tank_record(data):
#     print(data)
#     mydb = None
#     mycursor = None
#     try:
#         mydb = mysql.connector.connect(
#             host="localhost",
#             user="root",
#             password="root",
#             database="local_centaurus_db"
#         )
#         mycursor = mydb.cursor()
#         timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
#         sql = """
#         INSERT INTO local_centaurus_water_tanks
#         (tank_id, tank_name, tank_level_percentage, tank_level_litres, dt)
#         VALUES (%s, %s, %s, %s, %s)
#         """
#         val = (
#             data["id"],
#             data["name"],
#             data["tank_level_percentage"],
#             data["tank_level_litres"],
#             timestamp
#         )
#         mycursor.execute(sql, val)
#         mydb.commit()
#         print(mycursor.rowcount, "tank record inserted at local DB.")
#         return True
#     except mysql.connector.Error as err:
#         print("MySQL error while inserting data to local DB:", err)
#     except Exception as e:
#         print("General error while inserting data to local DB:", e)
#     finally:
#         if mycursor:
#             try:
#                 mycursor.close()
#             except Exception as e:
#                 print("Error closing cursor:", e)
#         if mydb and mydb.is_connected():
#             try:
#                 mydb.close()
#             except Exception as e:
#                 print("Error closing DB connection:", e)


# # -----------------------------------------------------------
# # Sync: local → cloud
# # -----------------------------------------------------------
# local_conn_params = {
#     'host': 'localhost',
#     'user': 'root',
#     'password': 'root',
#     'database': 'local_centaurus_db'
# }

# cloud_conn_params = {
#     'host': 'claypot-db-instance.ci3ywfy1btrn.ap-south-1.rds.amazonaws.com',
#     'user': 'claypot_db_user',
#     'password': 'Claypot#2202$',
#     'database': 'centaurus_db'
# }

# local_table = 'local_centaurus_water_tanks'
# cloud_table = 'centaurus_water_tanks'


# def transfer_and_delete_data(local_conn_params, cloud_conn_params, local_table, cloud_table):
#     local_conn = None
#     cloud_conn = None
#     try:
#         print("inside the transfer(((())))")
#         local_conn = mysql.connector.connect(**local_conn_params)
#         local_cursor = local_conn.cursor()
#         local_cursor.execute(f"SELECT COUNT(*) FROM {local_table}")
#         record_count = local_cursor.fetchone()[0]
#         print("record,===>", record_count)
#         if record_count == 0:
#             print("No data to transfer=====.")
#             return

#         local_cursor.execute(f"SELECT * FROM {local_table}")
#         rows = local_cursor.fetchall()

#         cloud_conn = mysql.connector.connect(**cloud_conn_params)
#         print("cloud_conn", cloud_conn)
#         cloud_cursor = cloud_conn.cursor()

#         column_names = [i[0] for i in local_cursor.description if i[0] != 'id']
#         columns = ', '.join(column_names)
#         placeholders = ', '.join(['%s'] * len(column_names))
#         sql_insert_query = f"INSERT INTO {cloud_table} ({columns}) VALUES ({placeholders})"
#         filtered_rows = [
#             tuple(row[i] for i in range(len(row)) if local_cursor.description[i][0] != 'id')
#             for row in rows
#         ]
#         cloud_cursor.executemany(sql_insert_query, filtered_rows)
#         cloud_conn.commit()
#         print(f"{cloud_cursor.rowcount} records inserted into cloud database.")

#         local_cursor.execute(f"DELETE FROM {local_table}")
#         local_conn.commit()
#         print(f"All records deleted from local table '{local_table}'.")
#     except mysql.connector.Error as error:
#         print("Error:", error)
#     finally:
#         if local_conn and local_conn.is_connected():
#             local_cursor.close()
#             local_conn.close()
#         if cloud_conn and cloud_conn.is_connected():
#             cloud_cursor.close()
#             cloud_conn.close()