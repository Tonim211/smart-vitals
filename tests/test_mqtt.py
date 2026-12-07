"""Phase 3 — R2 continuous IoT ingestion over a real MQTT broker, and the R11 edge fallback."""
from __future__ import annotations

import asyncio
import json
import socket
import threading
import time

import pandas as pd
import pytest

from simulator.edge import EdgeFallback, label, news2_score
from simulator.ward import Ward
from src.labelling import label_from_news2, news2
from tests.conftest import CRITICAL, NORMAL, packet


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def broker():
    """An in-process amqtt broker on a free port (no Docker needed)."""
    amqtt = pytest.importorskip("amqtt.broker")
    port = _free_port()
    loop = asyncio.new_event_loop()
    started = threading.Event()
    cfg = {"listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{port}"}}, "sys_interval": 0,
           "auth": {"allow-anonymous": True}, "topic-check": {"enabled": False}}

    def run():
        asyncio.set_event_loop(loop)
        b = amqtt.Broker(cfg, loop=loop)
        loop.run_until_complete(b.start())
        started.set()
        loop.run_forever()

    threading.Thread(target=run, daemon=True).start()
    assert started.wait(10)
    yield port
    loop.call_soon_threadsafe(loop.stop)


def test_r02_mqtt_readings_flow_into_the_api(broker, tmp_path, monkeypatch):
    import paho.mqtt.client as mqtt
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    for k, v in {"SV_DEMO_PASSWORD": "test-only-password-1", "SV_DEVICE_API_KEY": "k" * 20, "SV_SECRET_KEY": "t" * 48,
                 "SV_MQTT_HOST": "127.0.0.1", "SV_MQTT_PORT": str(broker), "SV_DATABASE_URL": f"sqlite:///{tmp_path / 'm.db'}"}.items():
        monkeypatch.setenv(k, v)
    with TestClient(create_app(Settings(), start_mqtt=True)) as c:
        for _ in range(50):
            if c.get("/api/health").json()["mqtt"]:
                break
            time.sleep(0.2)
        pub = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="test-device")
        pub.connect("127.0.0.1", broker)
        pub.loop_start()
        for m in range(12):
            pkt = packet("P-001", m, NORMAL)
            pub.publish("medlink/ward4/P-001/vitals", json.dumps(pkt), qos=1).wait_for_publish(5)
        pub.publish("medlink/ward4/P-001/vitals", json.dumps(pkt), qos=1).wait_for_publish(5)   # duplicate
        for _ in range(50):
            stats = c.get("/api/health").json()["stats"]
            if stats.get("accepted", 0) >= 12 and stats.get("duplicates", 0) >= 1:
                break
            time.sleep(0.2)
        pub.loop_stop()
        assert stats["accepted"] == 12 and stats["duplicates"] == 1


def test_r11_edge_buffers_and_alerts_locally_when_offline():
    edge = EdgeFallback()
    for m in range(5):
        edge.offline(packet("P-003", m, NORMAL))
    assert edge.local_alerts == []
    for m in range(5, 12):
        edge.offline(packet("P-003", m, CRITICAL))
    assert len(edge.local_alerts) == 1 and edge.local_alerts[0]["patientId"] == "P-003"   # one alert per episode
    sent = []
    assert edge.flush(lambda p: sent.append(p) or True) == 12
    assert [p["msgId"] for p in sent] == sorted(p["msgId"] for p in sent) and not edge.buffer


def test_r11_edge_flush_stops_when_link_drops_again():
    edge = EdgeFallback()
    for m in range(6):
        edge.offline(packet("P-001", m, NORMAL))
    calls = iter([True, True, False])
    assert edge.flush(lambda p: next(calls)) == 2 and len(edge.buffer) == 4


def test_r11_edge_news2_matches_cloud_implementation():
    rows = [packet("P-003", m, CRITICAL if m % 3 else NORMAL, on_oxygen=bool(m % 2)) for m in range(60)]
    df = pd.DataFrame(rows).assign(avpu="A")
    cloud = label_from_news2(news2(df))
    for r, lab in zip(rows, cloud):
        assert label(*news2_score(r["hr_bpm"], r["spo2_pct"], r["resp_bpm"], r["sbp_mmhg"], r["temp_c"], r["on_oxygen"])) == lab


def test_r02_ward_simulator_emits_one_reading_per_patient_per_minute():
    from datetime import datetime
    w = Ward(datetime(2026, 11, 30, 9, 0), history_offset=300)
    stamps = []
    for _ in range(5):
        ts, pkts = w.step()
        assert sorted(p["patientId"] for p in pkts) == sorted(w.patients)
        stamps.append(ts)
    assert all((b - a).total_seconds() == 60 for a, b in zip(stamps, stamps[1:]))


def test_restarted_gateway_never_reuses_message_ids():
    """R6/R9: after a gateway restart the API keeps its stored readings, so new IDs must not collide with old ones."""
    from datetime import datetime
    start = datetime(2026, 12, 7, 9, 0)
    first, second = Ward(start=start, boot="run1"), Ward(start=start, boot="run2")
    ids = lambda w: {p["msgId"] for _ in range(30) for p in w.step()[1]}
    assert ids(first).isdisjoint(ids(second))
