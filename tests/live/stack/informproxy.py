"""Add simulated clients to the emulated devices' inform reports.

unifi-emu reports an access point with an empty station table and a switch with
no learned addresses, so a controller adopted that way lists no clients, and an
inventory of clients would test nothing. This proxy sits between the emulator
and the controller's inform port. It decrypts each inform, adds the clients in
clients.json to the reporting device (wireless clients to an access point's
station table, wired clients to a switch port's address table), and encrypts it
again. The controller then sees connected clients the way it sees them from
hardware: in the devices' own reports, with nothing written to its database.

Answers pass back unchanged. The device keys come from the emulator's state
directory (one <mac>.json per device, holding "authkey"), so the proxy needs no
key of its own. A packet it cannot decrypt is forwarded as it came.

Runs on the target next to the emulator, with the system python3 and its
cryptography package.

Usage: informproxy.py LISTEN_PORT UPSTREAM_URL STATE_DIR CLIENTS_JSON
"""

from __future__ import annotations

import json
import os
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DEFAULT_KEY = "ba86f2bbe107c7c57eb5f2690775c712"  # the inform key of an unadopted device
HEADER = struct.Struct(">4sI6sH16sII")  # magic, version, mac, flags, iv, payload version, length
ENCRYPTED, ZLIB, SNAPPY, GCM = 1, 2, 4, 8


def decode(packet: bytes, key: str) -> tuple[dict, int] | None:
    """The JSON payload and flags, or None when key does not open the packet."""
    magic, _version, _mac, flags, iv, _payload_version, length = HEADER.unpack_from(packet)
    if magic != b"TNBU" or flags & SNAPPY or not flags & ENCRYPTED:
        return None
    body = packet[HEADER.size : HEADER.size + length]
    raw = bytes.fromhex(key)
    try:
        if flags & GCM:
            plain = AESGCM(raw).decrypt(iv, body, packet[: HEADER.size])
        else:
            decryptor = Cipher(algorithms.AES(raw), modes.CBC(iv)).decryptor()
            unpadder = padding.PKCS7(128).unpadder()
            plain = unpadder.update(decryptor.update(body) + decryptor.finalize()) + unpadder.finalize()
        if flags & ZLIB:
            plain = zlib.decompress(plain)
        return json.loads(plain), flags
    except Exception:
        return None


def encode(packet: bytes, payload: dict, flags: int, key: str) -> bytes:
    """Packet re-encrypted around a new payload, with the original header fields."""
    magic, version, mac, _flags, _iv, payload_version, _length = HEADER.unpack_from(packet)
    plain = json.dumps(payload).encode()
    if flags & ZLIB:
        plain = zlib.compress(plain)
    iv = os.urandom(16)
    raw = bytes.fromhex(key)
    if flags & GCM:
        header = HEADER.pack(magic, version, mac, flags, iv, payload_version, len(plain) + 16)
        return header + AESGCM(raw).encrypt(iv, plain, header)
    padder = padding.PKCS7(128).padder()
    padded = padder.update(plain) + padder.finalize()
    encryptor = Cipher(algorithms.AES(raw), modes.CBC(iv)).encryptor()
    body = encryptor.update(padded) + encryptor.finalize()
    return HEADER.pack(magic, version, mac, flags, iv, payload_version, len(body)) + body


def device_keys(state_dir: str, mac: bytes) -> list[str]:
    keys = []
    try:
        with open(os.path.join(state_dir, mac.hex() + ".json")) as state:
            keys.append(json.load(state)["authkey"])
    except (OSError, ValueError, KeyError):
        pass
    return [*keys, DEFAULT_KEY]


def add_clients(payload: dict, clients: list[dict], booted: float) -> bool:
    """Add the clients that belong to the reporting device; True if any did."""
    device = payload.get("mac", "").lower()
    now = int(time.time())
    uptime = max(int(now - booted), 60)
    changed = False
    wireless = [client for client in clients if client["device"] == device and "port" not in client]
    vaps = payload.get("vap_table") or []
    if wireless and vaps:
        vap = vaps[0]
        vap["sta_table"] = [
            {
                "mac": client["mac"],
                "ip": client["ip"],
                "hostname": client["hostname"],
                "authorized": True,
                "assoc_time": now - uptime,
                "uptime": uptime,
                "idletime": 0,
                "rssi": 45,
                "signal": -51,
                "noise": -96,
                "tx_rate": 573500,
                "rx_rate": 573500,
                "rx_bytes": 1048576,
                "tx_bytes": 2097152,
                "rx_packets": 1024,
                "tx_packets": 2048,
                "channel": vap.get("channel", 36),
                "radio": vap.get("radio", "na"),
                "essid": vap.get("essid", ""),
                "vlan": 0,
            }
            for client in wireless
        ]
        vap["num_sta"] = len(wireless)
        changed = True
    ports = {port.get("port_idx"): port for port in payload.get("port_table") or []}
    for client in clients:
        port = ports.get(client.get("port"))
        if client["device"] != device or port is None:
            continue
        port.setdefault("mac_table", []).append(
            {
                "mac": client["mac"],
                "ip": client["ip"],
                "hostname": client["hostname"],
                "vlan": client.get("vlan", 1),
                "age": 0,
                "uptime": uptime,
            }
        )
        changed = True
    return changed


def main() -> int:
    listen, upstream, state_dir, clients_path = sys.argv[1:]
    with open(clients_path) as file:
        clients = [{**client, "device": client["device"].lower()} for client in json.load(file)]
    booted = time.time()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            packet = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if len(packet) >= HEADER.size:
                mac = HEADER.unpack_from(packet)[2]
                for key in device_keys(state_dir, mac):
                    decoded = decode(packet, key)
                    if decoded is None:
                        continue
                    payload, flags = decoded
                    if add_clients(payload, clients, booted):
                        packet = encode(packet, payload, flags, key)
                    break
            request = urllib.request.Request(
                upstream, data=packet, method="POST", headers={"Content-Type": "application/x-binary"}
            )
            try:
                response = urllib.request.urlopen(request, timeout=30)
            except urllib.error.HTTPError as error:
                response = error
            except OSError:
                self.send_error(502)
                return
            with response:
                body = response.read()
                self.send_response(response.status)
                for name in ("Content-Type", "Connection"):
                    if response.headers.get(name):
                        self.send_header(name, response.headers[name])
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def log_message(self, *args):
            pass

    ThreadingHTTPServer(("127.0.0.1", int(listen)), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
