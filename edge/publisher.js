const http = require('http');
const mqtt = require('mqtt');

// Settings in one place (make sure topic matches dashboard/index.html)
const CONFIG = {
  brokerUrl: 'mqtt://broker.hivemq.com',
  topic: 'claypot-9c42/demo/sensor', // change this prefix to your own name if needed
  intervalMs: 2000,                  // send data every 2 seconds
  reconnectMs: 3000,                 // wait 3 seconds before reconnecting
  port: process.env.PORT || 3000,    // port used by Render (or 3000 locally)
};

// Create a unique ID so two devices do not share the same ID on the broker
const clientId = 'edge-sensor-' + Math.random().toString(16).slice(2, 8);

// Pick a random number between min and max with 1 decimal place
function getRandomNumber(min, max) {
  const value = min + Math.random() * (max - min);
  return Number(value.toFixed(1));
}

console.log('Connecting to broker:', CONFIG.brokerUrl);
console.log('Client ID:', clientId);

// Connect to the HiveMQ public MQTT broker
const client = mqtt.connect(CONFIG.brokerUrl, {
  clientId: clientId,
  reconnectPeriod: CONFIG.reconnectMs,
});

let timer = null;

// Create sensor values and publish them as JSON
function sendSensorData() {
  if (!client.connected) {
    return;
  }

  const data = {
    temperature: getRandomNumber(20, 30), // 20.0 to 30.0 °C
    humidity: getRandomNumber(60, 80),    // 60.0 to 80.0 %RH
    timestamp: new Date().toISOString(),
  };

  const message = JSON.stringify(data);

  // retain: true saves the last reading on the broker so the dashboard sees it on load
  client.publish(CONFIG.topic, message, { retain: true }, (err) => {
    if (err) {
      console.error('Publish failed:', err.message);
      return;
    }
    console.log('Published:', message);
  });
}

// Start sending data every 2 seconds after connecting
client.on('connect', () => {
  console.log('Connected! Publishing to:', CONFIG.topic);

  if (timer) {
    clearInterval(timer);
  }

  sendSensorData();
  timer = setInterval(sendSensorData, CONFIG.intervalMs);
});

client.on('reconnect', () => {
  console.log('Reconnecting to broker...');
});

client.on('offline', () => {
  console.log('Connection lost. Waiting to reconnect...');
});

client.on('close', () => {
  clearInterval(timer);
  timer = null;
});

client.on('error', (err) => {
  console.error('MQTT error:', err.message);
});

// Simple HTTP server so Render knows the app is alive on an open port
const server = http.createServer((req, res) => {
  res.writeHead(200, { 'Content-Type': 'text/plain' });
  res.end('Edge sensor publisher is running');
});

server.on('error', (err) => {
  console.error('HTTP server error:', err.message);
});

server.listen(CONFIG.port, () => {
  console.log('Health check server running on port', CONFIG.port);
});

// Clean up when pressing Ctrl+C or when Render restarts the service
function stopApp() {
  console.log('\nStopping publisher...');
  clearInterval(timer);
  server.close();
  client.end(() => {
    console.log('Disconnected.');
    process.exit(0);
  });
}

process.on('SIGINT', stopApp);
process.on('SIGTERM', stopApp);
