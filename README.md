# ClayPot IoT Demo (Node.js + MQTT + Web Dashboard)

A lightweight end-to-end IoT telemetry demo that streams simulated temperature and humidity readings from a Node.js edge device through a public cloud MQTT broker to a live browser dashboard with zero page reloads.

## Architecture

```text
+---------------------------+        MQTT over TCP         +-----------------------------+
|     Node.js Edge App      |   mqtt://broker.hivemq.com   |     Cloud MQTT Broker       |
|    (edge/publisher.js)    | ---------------------------> |      (broker.hivemq.com)    |
|                           |   Port 1883 (retain: true)   |                             |
|  - Temp: 20.0 - 30.0 °C   |                              |  Stores last retained msg   |
|  - Humidity: 60 - 80 %RH  |                              |  & routes live publishes    |
|  - Interval: every 2s     |                              +--------------+--------------+
+---------------------------+                                             |
                                                                          | MQTT over WebSockets
                                                                          | wss://broker.hivemq.com:8884/mqtt
                                                                          v
                                                           +-----------------------------+
                                                           |        Web Dashboard        |
                                                           |   (dashboard/index.html)    |
                                                           |                             |
                                                           |  - Live DOM updates         |
                                                           |  - Status & last updated    |
                                                           |  - High-temp alert (> 28°C) |
                                                           +-----------------------------+
```

## Project Structure

```text
.
├── edge/
│   ├── package.json       # Node.js dependencies (mqtt)
│   └── publisher.js       # Simulated edge sensor publisher
├── dashboard/
│   └── index.html         # Single-file live web dashboard (HTML + CSS + JS)
└── README.md
```

## Why WebSockets Are Used in the Browser

Browsers run inside a security sandbox and **cannot open raw TCP sockets** (such as standard MQTT over TCP on port `1883`). Instead, browser clients use **MQTT over WebSockets** (`wss://broker.hivemq.com:8884/mqtt`), which upgrades an HTTPS connection into a persistent, bidirectional WebSocket stream carrying standard MQTT packets. This allows `mqtt.js` in `index.html` to receive real-time push updates from the broker without polling or page refreshes.

## Setup & Run Instructions

### 1. Install Edge Dependencies

```bash
cd edge
npm install
```

### 2. Start the Edge Publisher

```bash
node publisher.js
```

You should see output similar to:

```text
[Edge] Connecting to mqtt://broker.hivemq.com as "claypot-edge-a1b2c3d4"...
[Edge] Target topic: claypot-9c42/demo/sensor
[Edge] Connected to MQTT broker.
[Edge] Published -> claypot-9c42/demo/sensor: {"temperature":25.4,"humidity":71.2,"timestamp":"..."}
```

### 3. Open the Web Dashboard

Open `dashboard/index.html` directly in your browser (double-click the file or open it via `file://...`, or serve it with any static server).

- The dashboard connects automatically to `wss://broker.hivemq.com:8884/mqtt`.
- Because `publisher.js` sets `retain: true`, the dashboard displays the most recent sensor reading immediately on load and updates live every 2 seconds.
- If the temperature exceeds **28.0 °C**, the Temperature card smoothly transitions to its high-temperature alert color.

## Configuration

All configurable settings (`brokerUrl`, `topic`, intervals, thresholds) are stored in a single `CONFIG` object at the top of:

- `edge/publisher.js`
- `dashboard/index.html` (top of the `<script>` block)

> **Note:** Because this demo uses a shared public broker (`broker.hivemq.com`), update `CONFIG.topic` in **both** files to your own unique topic (e.g. `yourname/demo/sensor`) before deploying or sharing. Do not send sensitive data over public unauthenticated brokers.
