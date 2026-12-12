-- Local MySQL schema for testing on laptop / local offline buffering
CREATE DATABASE IF NOT EXISTS local_bellona_db;
USE local_bellona_db;

CREATE TABLE IF NOT EXISTS local_bellona_water_pumps (
    id INT AUTO_INCREMENT PRIMARY KEY,
    pump_id VARCHAR(100) NOT NULL,
    pump_name VARCHAR(255) NOT NULL,
    run_status BOOLEAN NOT NULL DEFAULT FALSE,
    trip_status BOOLEAN NOT NULL DEFAULT FALSE,
    dt DATETIME NOT NULL,
    DP_status BOOLEAN NOT NULL DEFAULT FALSE,
    actual_status BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS local_bellona_DieselPump_storage (
    id INT AUTO_INCREMENT PRIMARY KEY,
    fuelLevel DECIMAL(10, 2) NOT NULL,
    dt DATE NOT NULL,
    tm TIME NOT NULL,
    dttm DATETIME NOT NULL
);

-- Cloud MySQL schema for Bellona deployment (bellona_db)
CREATE DATABASE IF NOT EXISTS bellona_db;
USE bellona_db;

CREATE TABLE IF NOT EXISTS bellona_water_pumps (
    id INT AUTO_INCREMENT PRIMARY KEY,
    pump_id VARCHAR(100) NOT NULL,
    pump_name VARCHAR(255) NOT NULL,
    run_status BOOLEAN NOT NULL DEFAULT FALSE,
    trip_status BOOLEAN NOT NULL DEFAULT FALSE,
    dt DATETIME NOT NULL,
    DP_status BOOLEAN NOT NULL DEFAULT FALSE,
    actual_status BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS bellona_DieselPump_storage (
    id INT AUTO_INCREMENT PRIMARY KEY,
    fuelLevel DECIMAL(10, 2) NOT NULL,
    dt DATE NOT NULL,
    tm TIME NOT NULL,
    dttm DATETIME NOT NULL
);

CREATE TABLE IF NOT EXISTS bellona_alerts (
    id INT AUTO_INCREMENT PRIMARY KEY,
    dt DATETIME NOT NULL,
    type INT NOT NULL,
    message TEXT NOT NULL,
    ack TINYINT(1) NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS bellona_blu_app_ticket_record (
    id INT AUTO_INCREMENT PRIMARY KEY,
    alert_id INT,
    blu_id VARCHAR(100),
    resolved TINYINT(1) NOT NULL DEFAULT 0
);
