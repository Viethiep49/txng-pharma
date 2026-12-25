"""Tiến trình cầu nối MQTT: subscribe topic thiết bị, gọi DeviceBridge để kiểm chữ ký
và đẩy sự kiện EPCIS vào lõi."""
from __future__ import annotations

import threading
import time

import paho.mqtt.client as mqtt

from core.bridge import DeviceBridge


def start_mqtt_bridge(core, chain=None, host="127.0.0.1", port=1884, topic="thuocthat/devices/+/events"):
    bridge = DeviceBridge(core, chain)
    results = []
    lock = threading.Lock()
    ready = threading.Event()
    stop = threading.Event()

    def on_connect(client, userdata, flags, reason_code, properties=None):
        client.subscribe(topic, qos=1)
        ready.set()

    def on_message(client, userdata, msg):
        res = bridge.handle_packet(msg.topic, msg.payload)
        with lock:
            results.append(res)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="thuocthat-bridge-m1")
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(host, port, keepalive=60)
    client.loop_start()
    if not ready.wait(timeout=10):
        client.loop_stop()
        raise RuntimeError("Không kết nối được MQTT broker")

    def wait_for(count: int, timeout: float = 15.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with lock:
                if len(results) >= count:
                    return list(results)
            time.sleep(0.05)
        with lock:
            return list(results)

    def close():
        stop.set()
        client.loop_stop()
        client.disconnect()

    return {"client": client, "bridge": bridge, "results": results, "lock": lock,
            "wait_for": wait_for, "close": close}


def make_mqtt_client(client_id="thuocthat-device-sim"):
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    client.connect("127.0.0.1", 1884, keepalive=60)
    client.loop_start()
    return client
