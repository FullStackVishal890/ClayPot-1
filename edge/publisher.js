const mqtt = require('mqtt');

// Settings in one place (make sure topic matches dashboard/index.html)
const CONFIG = {
  brokerUrl: 'mqtt://broker.hivemq.com',
  topic: 'claypot-9c42/demo/sensor', // change this prefix to your own name if needed
  intervalMs: 2000,                  // send data every 2 seconds
  reconnectMs: 3000,                 // wait 3 seconds before reconnecting
};

// Create a unique client ID so the broker does not kick out another client
const clientId = 'edge-sensor-' + Math.random().toString(16).slice(2, 8);

// Helper to get a random number between min and max with 1 decimal place
function getRandomValue(min, max) {
  const num = min + Math.random() * (max - min);
  return Number(num.toFixed(1));
}

console.log('Connecting to MQTT broker:', CONFIG.brokerUrl);
console.log('Client ID:', clientId);

// Connect to the free public HiveMQ broker
const client = mqtt.connect(CONFIG.brokerUrl, {
  clientId: clientId,
  reconnectPeriod: CONFIG.reconnectMs,
});

let timer = null;

// Build and send one sensor reading
function sendSensorData() {
  if (!client.connected) {
    return;
  }

  const data = {
    temperature: getRandomValue(20, 30), // 20.0 to 30.0 °C
    humidity: getRandomValue(60, 80),    // 60.0 to 80.0 %RH
    timestamp: new Date().toISOString(),
  };

  const jsonMessage = JSON.stringify(data);

  // retain: true saves the last message on the broker so the dashboard sees it on page load
  client.publish(CONFIG.topic, jsonMessage, { retain: true }, (err) => {
    if (err) {
      console.error('Publish error:', err.message);
      return;
    }
    console.log('Published:', jsonMessage);
  });
}

// Start sending data once connected
client.on('connect', () => {
  console.log('Connected to broker! Sending data to topic:', CONFIG.topic);

  if (timer) {
    clearInterval(timer);
  }

  sendSensorData();
  timer = setInterval(sendSensorData, CONFIG.intervalMs);
});

// Log when trying to reconnect
client.on('reconnect', () => {
  console.log('Reconnecting to broker...');
});

// Log if internet or broker connection drops
client.on('offline', () => {
  console.log('Connection lost. Waiting to reconnect...');
});

// Stop the timer if the connection closes
client.on('close', () => {
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
});

// Handle connection errors so the app does not crash
client.on('error', (err) => {
  console.error('MQTT error:', err.message);
});

// Clean up cleanly when user presses Ctrl+C
process.on('SIGINT', () => {
  console.log('\nStopping publisher...');
  if (timer) {
    clearInterval(timer);
  }
  client.end(() => {
    console.log('Disconnected.');
    process.exit(0);
  });
});