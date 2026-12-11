
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
DVPN SDK → VMess + Karing Ulink → Ideone + GitHub Gist

Python 3.12
Requirements:
    requests
    urllib3
    tzdata

All credentials are loaded from GitHub Secrets.
"""

import os
import sys
import json
import base64
import requests

from urllib.parse import urlencode, quote
from datetime import datetime


# ============================================================
# CONFIGURATION / GITHUB SECRETS
# ============================================================

APP_TOKEN = os.getenv("DVPN_APP_TOKEN", "")

COUNTRY = os.getenv(
    "DVPN_COUNTRY",
    "01a1892d-2d49-78f7-84b2-c5008a136a44"
)

IDEONE_ID = os.getenv("IDEONE_ID", "")
IDEONE_AUTOLOGIN = os.getenv("IDEONE_AUTOLOGIN", "")
IDEONE_USERNAME = os.getenv("IDEONE_USERNAME", "")

GIST_TOKEN = os.getenv("GIST_TOKEN", "")
GIST_ID = os.getenv("GIST_ID", "")

GIST_FILENAME = "gistfile1.txt"

API = "https://api.dvpnsdk.com"

IDEONE_URL = "https://ideone.com/submitedit"


# ============================================================
# HTTP SESSION
# ============================================================

session = requests.Session()

session.headers.update({
    "User-Agent": "DVPN-SDK-Updater"
})


# ============================================================
# LOG
# ============================================================

def log(message):

    print(
        f"[{datetime.now().strftime('%H:%M:%S')}] {message}",
        flush=True
    )


# ============================================================
# CHECK SECRETS
# ============================================================

def check_secrets():

    required = {
        "DVPN_APP_TOKEN": APP_TOKEN,
        "DVPN_COUNTRY": COUNTRY,
        "IDEONE_ID": IDEONE_ID,
        "IDEONE_AUTOLOGIN": IDEONE_AUTOLOGIN,
        "IDEONE_USERNAME": IDEONE_USERNAME,
        "GIST_TOKEN": GIST_TOKEN,
        "GIST_ID": GIST_ID
    }

    missing = [
        name
        for name, value in required.items()
        if not value.strip()
    ]

    if missing:

        log("ERROR: Missing GitHub Secrets:")

        for name in missing:
            log(f"  - {name}")

        return False

    return True


# ============================================================
# HTTP GET
# ============================================================

def http_get(url, headers=None, timeout=60):

    try:

        response = session.get(
            url,
            headers=headers or {},
            timeout=(20, timeout)
        )

        return {
            "code": response.status_code,
            "body": response.text,
            "error": ""
        }

    except requests.RequestException as e:

        return {
            "code": 0,
            "body": "",
            "error": str(e)
        }


# ============================================================
# HTTP POST
# ============================================================

def http_post(
    url,
    headers=None,
    timeout=60,
    payload=None
):

    try:

        response = session.post(
            url,
            headers=headers or {},
            timeout=(20, timeout),
            data=payload
        )

        return {
            "code": response.status_code,
            "body": response.text,
            "error": ""
        }

    except requests.RequestException as e:

        return {
            "code": 0,
            "body": "",
            "error": str(e)
        }


# ============================================================
# JSON DECODER
# ============================================================

def decode_json(body):

    try:
        return json.loads(body)

    except (ValueError, TypeError):
        return None


# ============================================================
# REGISTER DEVICE → DEVICE TOKEN
# ============================================================

def register_device():

    print("=" * 45)
    print("DEVICE REGISTRATION")
    print("=" * 45)

    payload = {
        "app_token": APP_TOKEN,
        "platform": "ANDROID"
    }

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json"
    }

    log("POST /device")
    log("Platform: ANDROID")

    try:

        response = session.post(
            API + "/device",
            headers=headers,
            json=payload,
            timeout=(20, 60)
        )

    except requests.RequestException as e:

        raise RuntimeError(
            f"Registration error: {e}"
        )

    log(f"HTTP: {response.status_code}")

    if response.status_code not in (200, 201):

        raise RuntimeError(
            f"Registration HTTP {response.status_code}: "
            f"{response.text[:500]}"
        )

    data = decode_json(response.text)

    if not isinstance(data, dict):

        raise RuntimeError(
            "Registration returned invalid JSON"
        )

    device_data = data.get("data")

    if not isinstance(device_data, dict):

        raise RuntimeError(
            "Registration data missing"
        )

    token = device_data.get("token")

    if not token:

        raise RuntimeError(
            "Device token not found"
        )

    log("[OK] Device registered")

    if device_data.get("wallet_address"):

        log(
            "Wallet: " +
            str(device_data["wallet_address"])
        )

    return token


# ============================================================
# GET SERVERS
# ============================================================

def get_servers(device_token, country):

    servers = []

    headers = {
        "X-Device-Token": device_token,
        "User-Agent": "okhttp/4.12.0",
        "Accept": "application/json"
    }

    print()
    print("=" * 45)
    print("DVPN SDK → VMESS + ULINK")
    print("=" * 45)

    for offset in range(0, 1000, 100):

        log(f"GET /server offset={offset}")

        params = {
            "filter": "V2RAY",
            "offset": offset,
            "limit": 100
        }

        url = API + "/server?" + urlencode(params)

        r = http_get(
            url,
            headers,
            timeout=60
        )

        if r["error"]:

            log(f"ERROR: {r['error']}")
            continue

        log(f"HTTP: {r['code']}")

        if not 200 <= r["code"] < 300:

            log(
                f"HTTP error: {r['code']} "
                f"{r['body'][:300]}"
            )

            continue

        data = decode_json(r["body"])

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

            if not isinstance(server, dict):
                continue

            if server.get("country_id") == country:

                servers.append(server)

    # ========================================================
    # REMOVE DUPLICATES BY SERVER ID
    # ========================================================

    unique = {}

    for server in servers:

        server_id = server.get("id")

        if server_id:
            unique[server_id] = server

    servers = list(unique.values())

    log(f"Unique servers: {len(servers)}")

    return servers


# ============================================================
# GET CREDENTIALS
# ============================================================

def get_credentials(server_id, device_token):

    url = (
        API +
        "/server/" +
        quote(str(server_id), safe="") +
        "/credentials"
    )

    headers = {
        "X-Device-Token": device_token,
        "User-Agent": "okhttp/4.12.0",
        "Accept": "application/json"
    }

    return http_post(
        url,
        headers,
        timeout=60
    )


# ============================================================
# BUILD VMESS
# ============================================================

def build_vmess(server, credentials):

    data = credentials.get("data")

    if not isinstance(data, dict):

        raise ValueError(
            "Credentials data missing"
        )

    handshake = data.get("connection_handshake")

    if not isinstance(handshake, dict):

        raise ValueError(
            "Connection handshake missing"
        )

    hs = handshake.get("response")

    if not isinstance(hs, dict):

        raise ValueError(
            "Handshake response missing"
        )

    # ========================================================
    # IP
    # ========================================================

    addrs = hs.get("addrs")

    if not isinstance(addrs, list) or not addrs:

        raise ValueError(
            "No addresses"
        )

    ip = addrs[0]

    if not isinstance(ip, str) or not ip:

        raise ValueError(
            "Invalid IP address"
        )

    # ========================================================
    # HANDSHAKE DATA
    # ========================================================

    encoded = hs.get("data")

    if not encoded:

        raise ValueError(
            "No handshake data"
        )

    try:

        decoded = base64.b64decode(
            encoded,
            validate=True
        )

    except Exception as e:

        raise ValueError(
            f"Base64 decode failed: {e}"
        )

    meta = decode_json(
        decoded.decode("utf-8")
    )

    if not isinstance(meta, dict):

        raise ValueError(
            "Invalid metadata JSON"
        )

    metadata = meta.get("metadata")

    if not isinstance(metadata, list):

        raise ValueError(
            "Invalid metadata"
        )

    # ========================================================
    # FIND gRPC PORT
    # ========================================================

    port = None

    for item in metadata:

        if not isinstance(item, dict):
            continue

        if (
            item.get("transport_protocol") is not None
            and int(item["transport_protocol"]) == 3
            and item.get("port") is not None
        ):

            port = item["port"]
            break

    # ========================================================
    # FALLBACK
    # ========================================================

    if port is None and metadata:

        first = metadata[0]

        if isinstance(first, dict):
            port = first.get("port")

    if port is None:

        raise ValueError(
            "No gRPC port"
        )

    # ========================================================
    # UUID
    # ========================================================

    uid = data.get("uid")

    if not uid:

        raise ValueError(
            "No UID"
        )

    # ========================================================
    # NAME
    # ========================================================

    name = server.get("name") or "DVPN"

    # ========================================================
    # VMESS JSON
    # ========================================================

    vmess = {
        "v": "2",
        "ps": name,
        "add": ip,
        "port": str(port),
        "id": uid,
        "aid": "0",
        "scy": "auto",
        "net": "grpc",
        "type": "gun",
        "host": "",
        "path": "",
        "tls": "",
        "sni": "",
        "alpn": "",
        "fp": ""
    }

    json_text = json.dumps(
        vmess,
        ensure_ascii=False,
        separators=(",", ":")
    )

    encoded_vmess = base64.b64encode(
        json_text.encode("utf-8")
    ).decode("ascii")

    link = "vmess://" + encoded_vmess

    return {
        "link": link,
        "ip": ip,
        "port": port,
        "uid": uid,
        "name": name,
        "json": json_text,
        "base64": encoded_vmess
    }


# ============================================================
# BUILD ULINK SERVER
# ============================================================

def build_ulink_server(vmess):

    return {
        "server": vmess["ip"],
        "server_port": int(vmess["port"]),
        "tag": vmess["name"],
        "type": "vmess",
        "uuid": vmess["uid"],
        "security": "auto",
        "transport": {
            "type": "grpc",
            "service_name": ""
        }
    }


# ============================================================
# BUILD ULINK
# ============================================================

def build_ulink(ulink_servers):

    if not ulink_servers:

        raise ValueError(
            "No servers for Ulink"
        )

    json_text = json.dumps(
        ulink_servers,
        ensure_ascii=False,
        separators=(",", ":")
    )

    encoded = base64.b64encode(
        json_text.encode("utf-8")
    ).decode("ascii")

    return (
        "ulink://install/?content=" +
        encoded
    )


# ============================================================
# IDEONE UPDATE
# ============================================================

def ideone_update(content):

    print()
    print("=" * 45)
    print("UPDATING IDEONE")
    print("=" * 45)

    cookies = {
        "autologin": IDEONE_AUTOLOGIN,
        "autologin_u": IDEONE_USERNAME
    }

    # PHP CURLOPT_POSTFIELDS array
    # is multipart/form-data.

    files = {
        "input": (None, ""),
        "source": (None, content),
        "link": (None, IDEONE_ID),
        "only_save": (None, "true")
    }

    try:

        response = session.post(
            IDEONE_URL,
            cookies=cookies,
            files=files,
            timeout=(15, 30)
        )

        log(f"Ideone HTTP: {response.status_code}")

        if 200 <= response.status_code < 400:

            log("Ideone updated OK")
            log(f"Ideone ID: {IDEONE_ID}")

            return True

        log("Ideone update FAILED")
        log(response.text[:1000])

        return False

    except requests.RequestException as e:

        log(f"Ideone error: {e}")

        return False


# ============================================================
# GITHUB GIST UPDATE
# ============================================================

def gist_update(content):

    print()
    print("=" * 45)
    print("UPDATING GITHUB GIST")
    print("=" * 45)

    url = (
        "https://api.github.com/gists/" +
        GIST_ID
    )

    headers = {
        "Authorization": f"Bearer {GIST_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DVPN-SDK-Updater"
    }

    payload = {
        "files": {
            GIST_FILENAME: {
                "content": content
            }
        }
    }

    try:

        response = session.patch(
            url,
            headers=headers,
            json=payload,
            timeout=(15, 45)
        )

        log(f"Gist HTTP: {response.status_code}")

        if response.status_code == 200:

            log("Gist updated OK")
            log(f"Gist ID: {GIST_ID}")
            log(f"File: {GIST_FILENAME}")

            return True

        log("Gist update FAILED")
        log(response.text[:1000])

        return False

    except requests.RequestException as e:

        log(f"Gist error: {e}")

        return False


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 45)
    print("DVPN SDK → VMESS + ULINK")
    print("IDEONE + GITHUB GIST")
    print("=" * 45)

    # ========================================================
    # CHECK SECRETS
    # ========================================================

    if not check_secrets():

        sys.exit(1)

    # ========================================================
    # REGISTER DEVICE
    # ========================================================

    device_token = register_device()

    # ========================================================
    # GET SERVERS
    # ========================================================

    servers = get_servers(
        device_token,
        COUNTRY
    )

    if not servers:

        raise RuntimeError(
            "No servers found for selected country"
        )

    # ========================================================
    # GENERATE VMESS + ULINK
    # ========================================================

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

            r = get_credentials(
                server_id,
                device_token
            )

            log(f"HTTP: {r['code']}")

            if r["error"]:

                log(f"Credential error: {r['error']}")
                continue

            if r["code"] != 200:

                log(
                    f"Credential HTTP error: "
                    f"{r['code']} {r['body'][:300]}"
                )

                continue

            credentials = decode_json(r["body"])

            if not isinstance(credentials, dict):

                log("Invalid credentials JSON")
                continue

            # BUILD VMESS

            v = build_vmess(
                server,
                credentials
            )

            vmess_links.append(v["link"])

            # BUILD ULINK SERVER

            ulink_servers.append(
                build_ulink_server(v)
            )

            log(f"IP: {v['ip']}")
            log(f"Port: {v['port']}")
            log(f"Name: {v['name']}")
            log("VMess generated OK")

        except Exception as e:

            log(
                f"ERROR: {name} — {e}"
            )

            continue

    # ========================================================
    # CHECK GENERATED
    # ========================================================

    print()
    print("=" * 45)

    log(f"Generated VMess: {len(vmess_links)}")
    log(f"Generated Ulink servers: {len(ulink_servers)}")

    print("=" * 45)

    if not vmess_links or not ulink_servers:

        raise RuntimeError(
            "No valid VMess/Ulink configurations generated. "
            "Existing Ideone and Gist will not be overwritten."
        )

    # ========================================================
    # BUILD ULINK
    # ========================================================

    ulink = build_ulink(
        ulink_servers
    )

    log("Ulink generated OK")

    # ========================================================
    # FINAL CONTENT
    # ========================================================

    content = (
        ulink +
        "\n" +
        "\n".join(vmess_links) +
        "\n"
    )

    # ========================================================
    # SAVE LOCAL FILES
    # ========================================================

    with open(
        "configs.txt",
        "w",
        encoding="utf-8"
    ) as f:

        f.write(content)

    with open(
        "ulink.txt",
        "w",
        encoding="utf-8"
    ) as f:

        f.write(ulink)

    with open(
        "vmess.txt",
        "w",
        encoding="utf-8"
    ) as f:

        f.write("\n".join(vmess_links) + "\n")

    log("configs.txt saved")
    log("ulink.txt saved")
    log("vmess.txt saved")

    # ========================================================
    # FINAL STATISTICS
    # ========================================================

    print()
    print("=" * 45)

    log(f"VMess: {len(vmess_links)}")
    log(f"Ulink servers: {len(ulink_servers)}")
    log(f"Total lines: {len(vmess_links) + 1}")
    log(f"Size: {len(content.encode('utf-8'))} bytes")

    print("=" * 45)

    # ========================================================
    # UPDATE IDEONE
    # ========================================================

    ideone_ok = ideone_update(content)

    # ========================================================
    # UPDATE GIST
    # ========================================================

    gist_ok = gist_update(content)

    # ========================================================
    # FINAL RESULT
    # ========================================================

    print()
    print("=" * 45)

    log(
        "Ideone: " +
        ("SUCCESS" if ideone_ok else "FAILED")
    )

    log(
        "Gist: " +
        ("SUCCESS" if gist_ok else "FAILED")
    )

    print("=" * 45)

    session.close()

    if not ideone_ok or not gist_ok:

        sys.exit(1)

    log("ALL UPDATES COMPLETED SUCCESSFULLY")


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":

    try:

        main()

    except KeyboardInterrupt:

        log("Interrupted by user")
        sys.exit(1)

    except Exception as e:

        log(f"FATAL ERROR: {e}")
        sys.exit(1)
