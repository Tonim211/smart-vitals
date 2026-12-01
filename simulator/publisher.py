"""Ward IoT gateway: publishes synthetic readings over MQTT, one per patient per simulated minute (R2, R11).

    python -m simulator.publisher --host localhost --interval 2 --backfill 180

* ``--backfill N`` first replays the previous N simulated minutes as fast as the broker accepts them
  (flagged ``backfill``), so the dashboard has history to chart; then it runs live.
* ``--interval S`` real seconds per simulated minute (60 = real time; 2 = demo speed).
* Fault-injection commands arrive on ``medlink/control/faults`` (sent by the API's demo endpoint).
* If the broker is unreachable the edge fallback buffers readings and raises local alerts (see edge.py).

Topic layout: ``medlink/<ward>/<patientId>/vitals`` · QoS 1 (at-least-once — the cloud de-duplicates by msgId).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import paho.mqtt.client as mqtt

from simulator.edge import EdgeFallback
from simulator.ward import HISTORY_MIN, Ward

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("smartvitals.gateway")


class Gateway:
    def __init__(self, host: str, port: int, control_topic: str):
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"smartvitals-gateway-{os.getpid()}")
        self.client.reconnect_delay_set(1, 10)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.control_topic = control_topic
        self.edge = EdgeFallback()
        self.pending_faults: list[dict] = []
        self.client.connect_async(host, port, keepalive=20)
        self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if not reason_code.is_failure:
            client.subscribe(self.control_topic, qos=1)
            log.info("Connected to broker; listening for demo faults on %s", self.control_topic)

    def _on_message(self, client, userdata, msg):
        try:
            self.pending_faults.append(json.loads(msg.payload))
        except ValueError:
            log.warning("Ignored malformed control message")

    def send(self, pkt: dict) -> bool:
        if not self.client.is_connected():
            return False
        topic = f"medlink/{pkt.get('ward', 'ward')}/{pkt['patientId']}/vitals"
        body = {k: v for k, v in pkt.items() if k != "ward"}
        return self.client.publish(topic, json.dumps(body), qos=1).rc == mqtt.MQTT_ERR_SUCCESS

    def publish(self, pkt: dict) -> None:
        if self.client.is_connected():
            if self.edge.buffer:
                self.edge.flush(self.send)
            if self.send(pkt):
                self.edge.observe(pkt)
                return
        self.edge.offline(pkt)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=os.getenv("SV_MQTT_HOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.getenv("SV_MQTT_PORT", "1883")))
    ap.add_argument("--interval", type=float, default=float(os.getenv("SV_SIM_INTERVAL", "2")))
    ap.add_argument("--backfill", type=int, default=int(os.getenv("SV_SIM_BACKFILL", "180")))
    ap.add_argument("--control-topic", default=os.getenv("SV_CONTROL_TOPIC", "medlink/control/faults"))
    ap.add_argument("--minutes", type=int, default=0, help="stop after N live minutes (0 = run forever)")
    a = ap.parse_args()

    gw = Gateway(a.host, a.port, a.control_topic)
    for _ in range(50):                                   # wait up to ~10 s for the broker before backfilling
        if gw.client.is_connected():
            break
        time.sleep(0.2)
    now = datetime.now(timezone.utc).replace(tzinfo=None, second=0, microsecond=0)
    # the 6-hour clinical story ends "now": replay its last `backfill` minutes, then continue live
    ward = Ward(start=now - timedelta(minutes=a.backfill), history_offset=HISTORY_MIN - a.backfill)
    log.info("Backfilling %d simulated minutes for %d patients", a.backfill, len(ward.patients))
    for _ in range(a.backfill):
        _, pkts = ward.step()
        for p in pkts:
            p["backfill"] = True
            gw.publish(p)
        time.sleep(0.01)
    log.info("Live: 1 simulated minute every %.1f s", a.interval)
    n = 0
    while a.minutes == 0 or n < a.minutes:
        for f in gw.pending_faults[:]:
            gw.pending_faults.remove(f)
            wp = ward.patients.get(f.get("patientId"))
            if wp:
                wp.inject(f.get("type"), ward.t + 1)
                log.info("Fault injected: %s → %s", f.get("type"), f.get("patientId"))
        ts, pkts = ward.step()
        for p in pkts:
            gw.publish(p)
        n += 1
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
