#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DVPN SDK -> VMess + Karing Ulink -> Ideone + GitHub Gist."""

import os
import sys
import json
import base64
import requests
from urllib.parse import urlencode, quote
from datetime import datetime

# Device Token указан напрямую, APP_TOKEN больше не используется.
DEVICE_TOKEN = "rmaf40ud10hbdcrtffrfueo2r6kdx4ugqq2mqs1hg4udpunhknxufpvqsetqv07s6o7u0p34cckbb4zhvwt33g8ahep9kfay"

COUNTRY = os.getenv("DVPN_COUNTRY", "secret")
IDEONE_ID = os.getenv("IDEONE_ID", "")
IDEONE_AUTOLOGIN = os.getenv("IDEONE_AUTOLOGIN", "")
IDEONE_USERNAME = os.getenv("IDEONE_USERNAME", "")
GIST_TOKEN = os.getenv("GIST_TOKEN", "")
GIST_ID = os.getenv("GIST_ID", "")
GIST_FILENAME = "gistfile1.txt"

API = "https://swift-cedar-studio-1975.sbs"
IDEONE_URL = "https://ideone.com/submitedit"

session = requests.Session()
session.headers.update({"User-Agent": "okhttp/4.12.0", "Accept": "application/json"})


def log(message):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {message}", flush=True)


def check_secrets():
    required = {
        "DEVICE_TOKEN": DEVICE_TOKEN,
        "DVPN_COUNTRY": COUNTRY,
        "IDEONE_ID": IDEONE_ID,
        "IDEONE_AUTOLOGIN": IDEONE_AUTOLOGIN,
        "IDEONE_USERNAME": IDEONE_USERNAME,
        "GIST_TOKEN": GIST_TOKEN,
        "GIST_ID": GIST_ID,
    }
    missing = [k for k, v in required.items() if not str(v).strip()]
    if missing:
        log("ERROR: Missing configuration: " + ", ".join(missing))
        return False
    return True


def device_headers():
    return {
        "X-Device-Token": DEVICE_TOKEN,
        "User-Agent": "okhttp/4.12.0",
        "Accept": "application/json",
    }


def http_get(url, headers=None, timeout=60):
    try:
        r = session.get(url, headers=headers or {}, timeout=(20, timeout))
        return {"code": r.status_code, "body": r.text, "error": ""}
    except requests.RequestException as e:
        return {"code": 0, "body": "", "error": str(e)}


def http_post(url, headers=None, timeout=60, payload=None):
    try:
        r = session.post(url, headers=headers or {}, timeout=(20, timeout), data=payload)
        return {"code": r.status_code, "body": r.text, "error": ""}
    except requests.RequestException as e:
        return {"code": 0, "body": "", "error": str(e)}


def decode_json(body):
    try:
        return json.loads(body)
    except (ValueError, TypeError):
        return None


def get_servers(country):
    servers = []
    print("\\n" + "=" * 45)
    print("DVPN SDK -> VMESS + ULINK")
    print("=" * 45)

    for offset in range(0, 1000, 100):
        log(f"GET /server offset={offset}")
        params = {"filter": "V2RAY", "offset": offset, "limit": 100}
        result = http_get(API + "/server?" + urlencode(params), device_headers())

        if result["error"]:
            log("ERROR: " + result["error"])
            continue
        log(f"HTTP: {result['code']}")

        if not 200 <= result["code"] < 300:
            log(f"HTTP error: {result['code']} {result['body'][:300]}")
            continue

        data = decode_json(result["body"])
        if not isinstance(data, dict):
            log("Invalid JSON")
            continue

        items = data.get("data", [])
        if not isinstance(items, list):
            log("Invalid server data")
            continue

        log(f"Received: {len(items)}")
        if not items:
            break

        for server in items:
            if isinstance(server, dict) and server.get("country_id") == country:
                servers.append(server)

    unique = {s["id"]: s for s in servers if s.get("id")}
    servers = list(unique.values())
    log(f"Unique servers: {len(servers)}")
    return servers


def get_credentials(server_id):
    url = API + "/server/" + quote(str(server_id), safe="") + "/credentials"
    return http_post(url, device_headers(), timeout=60)


def build_vmess(server, credentials):
    data = credentials.get("data")
    if not isinstance(data, dict):
        raise ValueError("Credentials data missing")

    handshake = data.get("connection_handshake")
    if not isinstance(handshake, dict):
        raise ValueError("Connection handshake missing")

    hs = handshake.get("response")
    if not isinstance(hs, dict):
        raise ValueError("Handshake response missing")

    addrs = hs.get("addrs")
    if not isinstance(addrs, list) or not addrs:
        raise ValueError("No addresses")
    ip = addrs[0]
    if not isinstance(ip, str) or not ip:
        raise ValueError("Invalid IP address")

    encoded = hs.get("data")
    if not encoded:
        raise ValueError("No handshake data")
    try:
        decoded = base64.b64decode(encoded, validate=True)
    except Exception as e:
        raise ValueError(f"Base64 decode failed: {e}")

    meta = decode_json(decoded.decode("utf-8"))
    if not isinstance(meta, dict):
        raise ValueError("Invalid metadata JSON")
    metadata = meta.get("metadata")
    if not isinstance(metadata, list):
        raise ValueError("Invalid metadata")

    port = None
    for item in metadata:
        if not isinstance(item, dict):
            continue
        try:
            grpc = item.get("transport_protocol") is not None and int(item["transport_protocol"]) == 3
        except (TypeError, ValueError):
            grpc = False
        if grpc and item.get("port") is not None:
            port = item["port"]
            break

    if port is None and metadata and isinstance(metadata[0], dict):
        port = metadata[0].get("port")
    if port is None:
        raise ValueError("No gRPC port")

    uid = data.get("uid")
    if not uid:
        raise ValueError("No UID")

    name = server.get("name") or "DVPN"
    vmess = {
        "v": "2", "ps": name, "add": ip, "port": str(port),
        "id": uid, "aid": "0", "scy": "auto", "net": "grpc",
        "type": "gun", "host": "", "path": "", "tls": "",
        "sni": "", "alpn": "", "fp": "",
    }
    json_text = json.dumps(vmess, ensure_ascii=False, separators=(",", ":"))
    encoded_vmess = base64.b64encode(json_text.encode("utf-8")).decode("ascii")

    return {
        "link": "vmess://" + encoded_vmess,
        "ip": ip, "port": port, "uid": uid, "name": name,
    }


def build_ulink_server(v):
    return {
        "server": v["ip"],
        "server_port": int(v["port"]),
        "tag": v["name"],
        "type": "vmess",
        "uuid": v["uid"],
        "security": "auto",
        "transport": {"type": "grpc", "service_name": ""},
    }


def build_ulink(servers):
    if not servers:
        raise ValueError("No servers for Ulink")
    raw = json.dumps(servers, ensure_ascii=False, separators=(",", ":"))
    encoded = base64.b64encode(raw.encode("utf-8")).decode("ascii")
    return "ulink://install/?content=" + encoded


def ideone_update(content):
    print("\\n" + "=" * 45)
    print("UPDATING IDEONE")
    print("=" * 45)
    cookies = {"autologin": IDEONE_AUTOLOGIN, "autologin_u": IDEONE_USERNAME}
    files = {
        "input": (None, ""),
        "source": (None, content),
        "link": (None, IDEONE_ID),
        "only_save": (None, "true"),
    }
    try:
        r = session.post(IDEONE_URL, cookies=cookies, files=files, timeout=(15, 30))
        log(f"Ideone HTTP: {r.status_code}")
        if 200 <= r.status_code < 400:
            log("Ideone updated OK")
            log(f"Ideone ID: {IDEONE_ID}")
            return True
        log("Ideone update FAILED")
        log(r.text[:1000])
        return False
    except requests.RequestException as e:
        log(f"Ideone error: {e}")
        return False


def gist_update(content):
    print("\\n" + "=" * 45)
    print("UPDATING GITHUB GIST")
    print("=" * 45)
    url = "https://api.github.com/gists/" + GIST_ID
    headers = {
        "Authorization": f"Bearer {GIST_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DVPN-SDK-Updater",
    }
    payload = {"files": {GIST_FILENAME: {"content": content}}}
    try:
        r = session.patch(url, headers=headers, json=payload, timeout=(15, 45))
        log(f"Gist HTTP: {r.status_code}")
        if r.status_code == 200:
            log("Gist updated OK")
            log(f"Gist ID: {GIST_ID}")
            log(f"File: {GIST_FILENAME}")
            return True
        log("Gist update FAILED")
        log(r.text[:1000])
        return False
    except requests.RequestException as e:
        log(f"Gist error: {e}")
        return False


def main():
    print("=" * 45)
    print("DVPN SDK -> VMESS + ULINK")
    print("IDEONE + GITHUB GIST")
    print("=" * 45)

    if not check_secrets():
        sys.exit(1)

    log("Using configured Device Token")
    servers = get_servers(COUNTRY)
    if not servers:
        raise RuntimeError("No servers found for selected country")

    vmess_links = []
    ulink_servers = []

    for server in servers:
        name = server.get("name") or "Unknown"
        server_id = server.get("id")
        if not server_id:
            log(f"Skipping {name}: no server ID")
            continue

        log(f"GET CREDENTIALS: {name}")
        try:
            result = get_credentials(server_id)
            log(f"HTTP: {result['code']}")
            if result["error"]:
                log("Credential error: " + result["error"])
                continue
            if result["code"] != 200:
                log(f"Credential HTTP error: {result['code']} {result['body'][:300]}")
                continue

            credentials = decode_json(result["body"])
            if not isinstance(credentials, dict):
                log("Invalid credentials JSON")
                continue

            v = build_vmess(server, credentials)
            vmess_links.append(v["link"])
            ulink_servers.append(build_ulink_server(v))
            log(f"IP: {v['ip']}")
            log(f"Port: {v['port']}")
            log(f"Name: {v['name']}")
            log("VMess generated OK")
        except Exception as e:
            log(f"ERROR: {name} - {e}")
            continue

    print("\\n" + "=" * 45)
    log(f"Generated VMess: {len(vmess_links)}")
    log(f"Generated Ulink servers: {len(ulink_servers)}")
    print("=" * 45)

    if not vmess_links or not ulink_servers:
        raise RuntimeError(
            "No valid VMess/Ulink configurations generated. "
            "Existing Ideone and Gist will not be overwritten."
        )

    ulink = build_ulink(ulink_servers)
    content = ulink + "\\n" + "\\n".join(vmess_links) + "\\n"

    with open("configs.txt", "w", encoding="utf-8") as f:
        f.write(content)
    with open("ulink.txt", "w", encoding="utf-8") as f:
        f.write(ulink)
    with open("vmess.txt", "w", encoding="utf-8") as f:
        f.write("\\n".join(vmess_links) + "\\n")

    log("configs.txt saved")
    log("ulink.txt saved")
    log("vmess.txt saved")
    log(f"VMess: {len(vmess_links)}")
    log(f"Ulink servers: {len(ulink_servers)}")
    log(f"Total lines: {len(vmess_links) + 1}")
    log(f"Size: {len(content.encode('utf-8'))} bytes")

    ideone_ok = ideone_update(content)
    gist_ok = gist_update(content)

    print("\\n" + "=" * 45)
    log("Ideone: " + ("SUCCESS" if ideone_ok else "FAILED"))
    log("Gist: " + ("SUCCESS" if gist_ok else "FAILED"))
    print("=" * 45)

    session.close()
    if not ideone_ok or not gist_ok:
        sys.exit(1)
    log("ALL UPDATES COMPLETED SUCCESSFULLY")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Interrupted by user")
        sys.exit(1)
    except Exception as e:
        log(f"FATAL ERROR: {e}")
        sys.exit(1)
