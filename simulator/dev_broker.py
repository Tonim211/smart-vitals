"""Docker-free local MQTT broker for development and tests (pure Python, amqtt).

    python -m simulator.dev_broker            # listens on 127.0.0.1:1883

Demo only: anonymous access on localhost. The Docker stack uses Eclipse Mosquitto instead.
"""
import argparse
import asyncio
import logging

from amqtt.broker import Broker

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=1883)
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)
    cfg = {"listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{a.port}"}}, "sys_interval": 0,
           "auth": {"allow-anonymous": True}, "topic-check": {"enabled": False}}

    async def main():
        await Broker(cfg).start()
        print(f"Dev MQTT broker listening on 127.0.0.1:{a.port}")
        await asyncio.Event().wait()

    asyncio.run(main())
