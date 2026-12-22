
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import json
import time
import base64
from datetime import datetime, timezone
from urllib.parse import quote

import requests


# ===================== SETTINGS =====================

API = os.getenv(
    "DVPN_API",
    "https://swift-cedar-studio-1975.sbs"
).rstrip("/")

COUNTRY = os.getenv("DVPN_COUNTRY", "all").strip()

APP_TOKEN = os.getenv("DVPN_APP_TOKEN", "").strip()

TOKEN_FILE = os.getenv("DEVICE_TOKEN_FILE", "device_token.txt")

TOKEN_REPO = os.getenv(
    "DEVICE_TOKEN_REPO",
    "miro-tech/independent"
)

TOKEN_BRANCH = os.getenv("DEVICE_TOKEN_BRANCH", "main")
TOKEN_PATH = os.getenv("DEVICE_TOKEN_PATH", "device_token.txt")

REPO_TOKEN = os.getenv("INDEPENDENT_REPO_TOKEN", "").strip()

IDEONE_ID = os.getenv("IDEONE_ID", "").strip()
IDEONE_AUTOLOGIN = os.getenv("IDEONE_AUTOLOGIN", "").strip()
IDEONE_USERNAME = os.getenv("IDEONE_USERNAME", "").strip()

GIST_TOKEN = os.getenv("GIST_TOKEN", "").strip()
GIST_ID = os.getenv("GIST_ID", "").strip()

PAGE_SIZE = 10
PAGE_DELAY = 2
SERVER_DELAY = 4
REQUEST_TIMEOUT = 30

session = requests.Session()
session.headers.update({
    "User-Agent": "DVPN-Updater/2.0",
    "Accept": "application/json"
})

device_token = ""
auth_refresh_attempted = False


# ===================== LOGGING =====================

def log(message):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"[{now}] {message}", flush=True)


class UpdaterError(Exception):
    pass


# ===================== TOKEN FILE =====================

def read_token_file():
    try:
        with open(TOKEN_FILE, "r", encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def write_token_file(token):
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        f.write(token.strip() + "\n")


def github_headers():
    return {
        "Authorization": f"Bearer {REPO_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DVPN-Updater"
    }


def publish_token(token):
    if not REPO_TOKEN:
        raise UpdaterError(
            "Новый Device Token создан, но отсутствует "
            "INDEPENDENT_REPO_TOKEN в GitHub Secrets."
        )

    url = (
        f"https://api.github.com/repos/{TOKEN_REPO}"
        f"/contents/{quote(TOKEN_PATH, safe='/')}"
    )

    headers = github_headers()

    response = session.get(
        url,
        headers=headers,
        params={"ref": TOKEN_BRANCH},
        timeout=REQUEST_TIMEOUT
    )

    if response.status_code == 200:
        sha = response.json().get("sha")
    elif response.status_code == 404:
        sha = None
    else:
        raise UpdaterError(
            f"GitHub: не удалось прочитать файл: "
            f"HTTP {response.status_code}: {response.text[:300]}"
        )

    payload = {
        "message": "Update DVPN device token",
        "content": base64.b64encode(
            (token.strip() + "\n").encode()
        ).decode(),
        "branch": TOKEN_BRANCH
    }

    if sha:
        payload["sha"] = sha

    response = session.put(
        url,
        headers=headers,
        json=payload,
        timeout=REQUEST_TIMEOUT
    )

    if response.status_code not in (200, 201):
        raise UpdaterError(
            f"GitHub: не удалось сохранить Device Token: "
            f"HTTP {response.status_code}: {response.text[:500]}"
        )

    log("Device Token обновлён в GitHub.")


# ===================== API =====================

def api_request(method, path, auth=True, **kwargs):
    headers = dict(kwargs.pop("headers", {}))

    if auth and device_token:
        headers["X-Device-Token"] = device_token

    headers.setdefault("Accept", "application/json")

    url = path if path.startswith("http") else API + path

    return session.request(
        method,
        url,
        headers=headers,
        timeout=REQUEST_TIMEOUT,
        **kwargs
    )


def validate_token(token):
    global device_token

    device_token = token.strip()

    if not device_token:
        return False

    try:
        response = api_request("GET", "/device")
    except requests.RequestException as exc:
        raise UpdaterError(f"Ошибка проверки Device Token: {exc}")

    if response.status_code == 200:
        try:
            body = response.json()
            data = body.get("data", body)

            if isinstance(data, dict):
                if data.get("is_banned") is True:
                    log("Device Token заблокирован.")
                    return False

                if data.get("is_activated") is False:
                    log("Device Token не активирован.")
                    return False

        except ValueError:
            pass

        log("Device Token действителен.")
        return True

    if response.status_code in (401, 403):
        log(f"Device Token отклонён: HTTP {response.status_code}")
        return False

    raise UpdaterError(
        f"Проверка Device Token: HTTP {response.status_code}: "
        f"{response.text[:300]}"
    )


def create_device_token():
    global device_token

    if not APP_TOKEN:
        raise UpdaterError("Отсутствует DVPN_APP_TOKEN в GitHub Secrets.")

    log("Создаём новый Device Token через POST /device.")

    response = api_request(
        "POST",
        "/device",
        auth=False,
        json={"app_token": APP_TOKEN}
    )

    if response.status_code not in (200, 201):
        raise UpdaterError(
            f"POST /device: HTTP {response.status_code}: "
            f"{response.text[:500]}"
        )

    try:
        body = response.json()
        data = body.get("data", {})
        token = data.get("token") or body.get("token")
    except (ValueError, AttributeError):
        token = None

    if not isinstance(token, str) or not token.strip():
        raise UpdaterError("POST /device не вернул data.token.")

    token = token.strip()

    if not validate_token(token):
        raise UpdaterError("Новый Device Token не прошёл проверку.")

    write_token_file(token)
    publish_token(token)

    log("Новый Device Token сохранён.")
    return token


def load_device_token():
    token = read_token_file()

    if token and validate_token(token):
        return token

    log("Локальный Device Token отсутствует или недействителен.")
    return create_device_token()


def authorized_request(method, path, **kwargs):
    global auth_refresh_attempted

    response = api_request(method, path, **kwargs)

    if response.status_code in (401, 403):
        if auth_refresh_attempted:
            raise UpdaterError(
                f"Повторная ошибка авторизации: HTTP {response.status_code}"
            )

        auth_refresh_attempted = True

        log(f"HTTP {response.status_code}: обновляем Device Token.")

        create_device_token()

        response = api_request(method, path, **kwargs)

    return response


def get_json_data(response, label):
    if response.status_code != 200:
        raise UpdaterError(
            f"{label}: HTTP {response.status_code}: "
            f"{response.text[:400]}"
        )

    try:
        body = response.json()
    except ValueError:
        raise UpdaterError(f"{label}: ответ не является JSON.")

    return body.get("data", body)


# ===================== COUNTRIES =====================

def get_countries():
    response = authorized_request("GET", "/country")
    data = get_json_data(response, "GET /country")

    if isinstance(data, dict):
        data = data.get("items") or data.get("countries") or []

    return data if isinstance(data, list) else []


def resolve_country_ids():
    if COUNTRY.lower() in ("all", "*", "any", ""):
        return None

    countries = get_countries()
    wanted = COUNTRY.casefold()

    matches = [
        item for item in countries
        if (
            str(item.get("id", "")).casefold() == wanted
            or str(item.get("name", "")).casefold() == wanted
            or str(item.get("code", "")).casefold() == wanted
        )
    ]

    if not matches:
        available = ", ".join(
            f"{c.get('name')} ({c.get('code')})"
            for c in countries
            if isinstance(c, dict)
        )

        raise UpdaterError(
            f"Страна '{COUNTRY}' не найдена. Доступны: {available}"
        )

    return {str(item["id"]) for item in matches}


# ===================== SERVERS =====================

def get_servers(country_ids=None):
    servers = []
    offset = 0

    while True:
        params = {
            "filter": "V2RAY",
            "offset": offset,
            "limit": PAGE_SIZE
        }

        response = authorized_request(
            "GET",
            "/server",
            params=params
        )

        data = get_json_data(
            response,
            f"GET /server offset={offset}"
        )

        if isinstance(data, dict):
            items = (
                data.get("items")
                or data.get("servers")
                or data.get("data")
                or []
            )
        else:
            items = data

        if not isinstance(items, list):
            raise UpdaterError("Неожиданный формат списка серверов.")

        if not items:
            break

        for server in items:
            if not isinstance(server, dict):
                continue

            if server.get("is_available") is False:
                continue

            if (
                country_ids is not None
                and str(server.get("country_id")) not in country_ids
            ):
                continue

            servers.append(server)

        log(
            f"Страница offset={offset}: получено {len(items)}, "
            f"отобрано {len(servers)}"
        )

        if len(items) < PAGE_SIZE:
            break

        offset += PAGE_SIZE
        time.sleep(PAGE_DELAY)

    unique = {}

    for server in servers:
        sid = server.get("id")
        if sid:
            unique[str(sid)] = server

    return list(unique.values())


# ===================== CREDENTIALS =====================

def get_credentials(server_id):
    path = (
        f"/server/{quote(str(server_id), safe='')}"
        f"/credentials"
    )

    response = authorized_request("POST", path)

    if response.status_code == 429:
        log(f"HTTP 429 для {server_id}. Ожидание 30 секунд.")
        time.sleep(30)
        response = authorized_request("POST", path)

    return get_json_data(response, f"Credentials {server_id}")


def decode_handshake(credential):
    handshake = (
        credential
        .get("connection_handshake", {})
        .get("response", {})
    )

    addrs = handshake.get("addrs") or []
    ip = str(addrs[0]).strip() if addrs else ""

    encoded = handshake.get("data", "")

    try:
        decoded = base64.b64decode(
            encoded + "=" * (-len(encoded) % 4)
        )

        obj = json.loads(decoded.decode("utf-8"))

    except Exception as exc:
        raise UpdaterError(f"Ошибка декодирования metadata: {exc}")

    if isinstance(obj, dict):
        metadata = obj.get("metadata") or []
    elif isinstance(obj, list):
        metadata = obj
    else:
        metadata = []

    return ip, metadata


# ===================== VMESS / ULINK =====================

def build_vmess(ip, port, uid, name):
    config = {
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

    raw = json.dumps(
        config,
        separators=(",", ":"),
        ensure_ascii=False
    ).encode()

    return "vmess://" + base64.b64encode(raw).decode()


def build_ulink(ip, port, uid, name):
    return {
        "server": ip,
        "server_port": int(port),
        "tag": name,
        "type": "vmess",
        "uuid": uid,
        "security": "auto",
        "transport": {
            "type": "grpc",
            "service_name": ""
        }
    }


def process_servers(servers):
    vmess_links = []
    ulink_items = []
    records = []

    for index, server in enumerate(servers, 1):
        sid = server.get("id")
        name = str(server.get("name") or f"DVPN-{index}")

        if not sid:
            continue

        log(f"[{index}/{len(servers)}] Получаем credentials: {name}")

        try:
            credential = get_credentials(sid)

            ip, metadata = decode_handshake(credential)
            uid = credential.get("uid")

            if not ip or not uid:
                log(f"Пропуск {name}: отсутствует IP или UID.")
                continue

            grpc_variants = [
                item for item in metadata
                if (
                    isinstance(item, dict)
                    and str(item.get("transport_protocol")) == "3"
                )
            ]

            if not grpc_variants:
                log(f"Пропуск {name}: gRPC не найден.")
                continue

            generated = 0

            for variant_index, variant in enumerate(grpc_variants, 1):
                port = variant.get("port")

                if not port:
                    continue

                tag = (
                    name
                    if len(grpc_variants) == 1
                    else f"{name}-grpc{variant_index}"
                )

                vmess_links.append(
                    build_vmess(ip, port, uid, tag)
                )

                ulink_items.append(
                    build_ulink(ip, port, uid, tag)
                )

                records.append({
                    "server_id": sid,
                    "name": name,
                    "ip": ip,
                    "port": int(port),
                    "uid": uid,
                    "transport_protocol": variant.get(
                        "transport_protocol"
                    ),
                    "transport_security": variant.get(
                        "transport_security"
                    )
                })

                generated += 1

            log(f"  Создано gRPC конфигураций: {generated}")

        except Exception as exc:
            log(f"  ERROR {name}: {exc}")

        if index < len(servers):
            time.sleep(SERVER_DELAY)

    return vmess_links, ulink_items, records


# ===================== IDEONE =====================

def update_ideone(content):
    if not (
        IDEONE_ID
        and IDEONE_AUTOLOGIN
        and IDEONE_USERNAME
    ):
        log("Ideone не настроен. Пропускаем.")
        return

    response = session.post(
        "https://ideone.com/submitedit",
        cookies={
            "autologin": IDEONE_AUTOLOGIN,
            "autologin_u": IDEONE_USERNAME
        },
        data={
            "input": "",
            "source": content,
            "link": IDEONE_ID,
            "only_save": "true"
        },
        timeout=REQUEST_TIMEOUT
    )

    if response.status_code != 200:
        raise UpdaterError(
            f"Ideone update: HTTP {response.status_code}"
        )

    log("Ideone обновлён.")


# ===================== GIST =====================

def update_gist(content):
    if not (GIST_TOKEN and GIST_ID):
        log("Gist не настроен. Пропускаем.")
        return

    response = session.patch(
        f"https://api.github.com/gists/{GIST_ID}",
        headers={
            "Authorization": f"Bearer {GIST_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"
        },
        json={
            "files": {
                "gistfile1.txt": {
                    "content": content
                }
            }
        },
        timeout=REQUEST_TIMEOUT
    )

    if response.status_code != 200:
        raise UpdaterError(
            f"Gist update: HTTP {response.status_code}: "
            f"{response.text[:300]}"
        )

    log("GitHub Gist обновлён.")


# ===================== MAIN =====================

def main():
    log("DVPN updater started.")

    load_device_token()

    country_ids = resolve_country_ids()

    log(
        f"Фильтр страны: {COUNTRY}"
        if country_ids
        else "Фильтр страны: ALL"
    )

    servers = get_servers(country_ids)

    log(f"Доступных серверов: {len(servers)}")

    if not servers:
        raise UpdaterError("Серверы не найдены.")

    vmess_links, ulink_items, records = process_servers(servers)

    if not vmess_links:
        raise UpdaterError(
            "Не удалось создать gRPC VMess. "
            "Ideone и Gist не обновлялись."
        )

    vmess_content = "\n".join(vmess_links) + "\n"

    ulink_content = (
        "ulink://install/?content="
        + base64.b64encode(
            json.dumps(
                ulink_items,
                separators=(",", ":"),
                ensure_ascii=False
            ).encode()
        ).decode()
    )

    with open("vmess.txt", "w", encoding="utf-8") as f:
        f.write(vmess_content)

    with open("ulink.txt", "w", encoding="utf-8") as f:
        f.write(ulink_content + "\n")

    with open("configs.txt", "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)

    log(f"VMess: {len(vmess_links)}")
    log(f"Ulink: {len(ulink_items)}")

    update_ideone(vmess_content)
    update_gist(vmess_content)

    log("Работа завершена успешно.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Прервано пользователем.")
        sys.exit(130)
    except Exception as exc:
        log(f"FATAL: {exc}")
        sys.exit(1)
