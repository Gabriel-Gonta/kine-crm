#!/usr/bin/env python3
"""Boîtier passerelle de la porte (Raspberry Pi près du digicode Sewosy).

Câblage prévu :
  - clavier Wiegand 26/34 bits (ou clavier USB) → GPIO D0/D1 (ou /dev/input) ;
  - relais sec câblé EN PARALLÈLE du contact de la gâche actuelle : le Sewosy continue de marcher seul.

Fonctionnement :
  - chaque code tapé est vérifié par le serveur (POST /gate/verify) ;
  - toutes les 60 s, le boîtier récupère les codes valides des 3 prochaines heures, sous forme d'empreintes salées
    (il ne connaît jamais les codes en clair) : si Internet tombe, il continue d'ouvrir et garde le journal ;
  - toutes les 3 s, il demande s'il y a une ouverture à distance à faire.

Variables d'environnement :
  BK_SERVER=https://admin.belkhaan-kine.fr/admin/api/v2   BK_GATE_KEY=…   BK_RELAY_PIN=17   BK_INPUT=stdin|wiegand
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

SERVER = os.environ.get("BK_SERVER", "https://admin.belkhaan-kine.fr/admin/api/v2").rstrip("/")
KEY = os.environ["BK_GATE_KEY"]
RELAY_PIN = int(os.environ.get("BK_RELAY_PIN", "17"))
INPUT = os.environ.get("BK_INPUT", "stdin")
STATE = Path(os.environ.get("BK_STATE", "/var/lib/belkhaan-gate"))
HEADERS = {"X-Gate-Key": KEY}

cache: dict = {"salt": "", "codes": []}
used_offline: set[str] = set()
pending_events: list[dict] = []
lock = threading.Lock()


def relay_open(seconds: float = 5) -> None:
    try:
        import RPi.GPIO as GPIO  # type: ignore
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(RELAY_PIN, GPIO.OUT, initial=GPIO.LOW)
        GPIO.output(RELAY_PIN, GPIO.HIGH)
        time.sleep(seconds)
        GPIO.output(RELAY_PIN, GPIO.LOW)
    except ImportError:
        print(f"[simulation] gâche ouverte {seconds}s")


def offline_check(code: str) -> bool:
    now = datetime.now(timezone.utc)
    with lock:
        h = hashlib.sha256((cache["salt"] + code).encode()).hexdigest()
        for e in cache["codes"]:
            if e["h"] != h or h in used_offline:
                continue
            if not (datetime.fromisoformat(e["from"]) <= now <= datetime.fromisoformat(e["to"])):
                continue
            if e["single"]:
                used_offline.add(h)
            return True
    return False


def handle_code(code: str) -> None:
    try:
        r = httpx.post(f"{SERVER}/gate/verify", json={"code": code}, headers=HEADERS, timeout=4)
        r.raise_for_status()
        res = r.json()
        if res.get("open"):
            relay_open(res.get("duration_s", 5))
        return
    except httpx.HTTPError:
        pass
    ok = offline_check(code)
    pending_events.append({"at": datetime.now(timezone.utc).isoformat(), "result": "ouvert" if ok else "refuse", "detail": ""})
    if ok:
        relay_open()


def sync_loop() -> None:
    while True:
        try:
            r = httpx.get(f"{SERVER}/gate/sync", headers=HEADERS, timeout=10)
            r.raise_for_status()
            with lock:
                cache.update(r.json())
                used_offline.clear()
            STATE.mkdir(parents=True, exist_ok=True)
            (STATE / "cache.json").write_text(json.dumps(cache))
            if pending_events:
                httpx.post(f"{SERVER}/gate/events", json={"events": pending_events[:500]}, headers=HEADERS, timeout=10).raise_for_status()
                del pending_events[:500]
        except (httpx.HTTPError, OSError):
            pass
        time.sleep(60)


def command_loop() -> None:
    while True:
        try:
            for cmd in httpx.get(f"{SERVER}/gate/commands", headers=HEADERS, timeout=5).json().get("items", []):
                relay_open()
                httpx.post(f"{SERVER}/gate/commands/{cmd['id']}/done", headers=HEADERS, timeout=5)
        except httpx.HTTPError:
            pass
        time.sleep(3)


def read_codes(q: "queue.Queue[str]") -> None:
    if INPUT == "wiegand":
        # Clavier Wiegand en mode « 4 bits par touche » : # valide, * efface.
        import pigpio  # type: ignore
        pi = pigpio.pi()
        buf: list[str] = []

        def on_key(bits: int, value: int) -> None:
            if bits != 4:
                return
            if value == 11:
                q.put("".join(buf))
                buf.clear()
            elif value == 10:
                buf.clear()
            elif value <= 9:
                buf.append(str(value))

        from wiegand import decoder  # type: ignore  # exemple pigpio "wiegand.py"
        decoder(pi, int(os.environ.get("BK_D0", "14")), int(os.environ.get("BK_D1", "15")), on_key)
        while True:
            time.sleep(1)
    else:
        while True:
            q.put(input("code> ").strip())


def main() -> None:
    cached = STATE / "cache.json"
    if cached.exists():
        cache.update(json.loads(cached.read_text()))
    threading.Thread(target=sync_loop, daemon=True).start()
    threading.Thread(target=command_loop, daemon=True).start()
    q: "queue.Queue[str]" = queue.Queue()
    threading.Thread(target=read_codes, args=(q,), daemon=True).start()
    while True:
        code = q.get()
        if code.isdigit() and 4 <= len(code) <= 10:
            handle_code(code)


if __name__ == "__main__":
    main()
