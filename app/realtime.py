"""Real-time transport: WebSocket fan-out to clinicians (R4, R5) and the MQTT consumer (R2, R11)."""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from dataclasses import dataclass, field

from fastapi import WebSocket

log = logging.getLogger("smartvitals.realtime")


@dataclass(eq=False)
class Connection:
    ws: WebSocket
    clinician_id: str
    patients: set[str] = field(default_factory=set)


class ConnectionManager:
    """Routes every event only to clinicians assigned to that patient. Thread-safe entry point: ``publish``."""

    def __init__(self):
        self.connections: set[Connection] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    async def connect(self, ws: WebSocket, clinician_id: str, patients: set[str]) -> Connection:
        await ws.accept()
        conn = Connection(ws, clinician_id, set(patients))
        with self._lock:
            self.connections.add(conn)
        await ws.send_json({"type": "hello", "clinicianId": clinician_id, "patients": sorted(patients)})
        return conn

    def disconnect(self, conn: Connection) -> None:
        with self._lock:
            self.connections.discard(conn)

    def publish(self, event: dict) -> None:
        """Called from any thread (MQTT callback, HTTP worker)."""
        if self.loop is None or self.loop.is_closed():
            return
        asyncio.run_coroutine_threadsafe(self._broadcast(event), self.loop)

    async def _broadcast(self, event: dict) -> None:
        pid = event.get("patient_id")
        msg = {k: v for k, v in event.items() if k != "patient_id"}
        with self._lock:
            # events not tied to a patient (sign-ins, system notices) are never broadcast to clinicians
            targets = [c for c in self.connections if pid is not None and pid in c.patients]
        for c in targets:
            try:
                await c.ws.send_json(msg)
            except Exception:
                self.disconnect(c)


class MqttConsumer:
    """Subscribes to device topics and feeds the service; also publishes demo fault-injection commands."""

    def __init__(self, settings, service):
        self.settings = settings
        self.service = service
        self.client = None
        self.connected = False

    def start(self) -> None:
        import paho.mqtt.client as mqtt

        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="smartvitals-api", clean_session=False)
        c.reconnect_delay_set(min_delay=1, max_delay=15)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        c.connect_async(self.settings.mqtt_host, self.settings.mqtt_port, keepalive=30)
        c.loop_start()
        self.client = c
        log.info("MQTT consumer connecting to %s:%s", self.settings.mqtt_host, self.settings.mqtt_port)

    def stop(self) -> None:
        if self.client is not None:
            self.client.loop_stop()
            self.client.disconnect()

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = not reason_code.is_failure
        if self.connected:
            client.subscribe(self.settings.mqtt_topic, qos=1)
            log.info("MQTT connected; subscribed to %s", self.settings.mqtt_topic)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = False
        log.warning("MQTT disconnected (%s) — will retry", reason_code)

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload)
        except (ValueError, UnicodeDecodeError):
            self.service.stats["malformed"] += 1
            return
        try:
            self.service.ingest(payload, source="mqtt")
        except Exception:
            log.exception("ingest failed for message on %s", msg.topic)

    def publish_fault(self, patient_id: str, fault: str) -> bool:
        if not (self.client and self.connected):
            return False
        info = self.client.publish(self.settings.control_topic, json.dumps({"patientId": patient_id, "type": fault}), qos=1)
        return info.rc == 0
