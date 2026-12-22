
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import json
import time
import base64
import requests

from datetime import datetime, timezone


# ============================================================
# CONFIGURATION
# ============================================================

API = "https://swift-cedar-studio-1975.sbs"
GITHUB_API = "https://api.github.com"
IDEONE_URL = "https://ideone.com/submitedit"

GIST_ID = os.getenv("GIST_ID", "").strip()
GIST_TOKEN = os.getenv("GIST_TOKEN", "").strip()

APP_TOKEN = os.getenv("DVPN_APP_TOKEN", "").strip()
COUNTRY_FILTER = os.getenv("DVPN_COUNTRY", "all").strip()

IDEONE_ID = os.getenv("IDEONE_ID", "").strip()
IDEONE_AUTOLOGIN = os.getenv("IDEONE_AUTOLOGIN", "").strip()
IDEONE_USERNAME = os.getenv("IDEONE_USERNAME", "").strip()

TOKEN_FILENAME = "device_token.txt"
OUTPUT_FILENAME = "gistfile1.txt"

PAGE_SIZE = 10
PAGE_DELAY = 2
CREDENTIAL_DELAY = 4
PROBE_LIMIT = 5

TIMEOUT = 30

session = requests.Session()

session.headers.update({
    "Accept": "application/json",
    "User-Agent": "DVPN-Updater/3.0"
})


# ============================================================
# LOGGING
# ============================================================

def log(message):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"[{now}] {message}", flush=True)


def fail(message):
    log("FATAL: " + message)
    sys.exit(1)


# ============================================================
# HTTP
# ============================================================

def api_request(method, url, **kwargs):
    kwargs.setdefault("timeout", TIMEOUT)

    response = session.request(method, url, **kwargs)

    if response.status_code == 429:
        retry_after = response.headers.get("Retry-After", "30")

        try:
            delay = max(1, min(int(retry_after), 180))
        except ValueError:
            delay = 30

        log(f"HTTP 429. Ожидание {delay} секунд.")
        time.sleep(delay)

        response = session.request(method, url, **kwargs)

    return response


def api_json(method, url, **kwargs):
    response = api_request(method, url, **kwargs)

    if not response.ok:
        raise RuntimeError(
            f"HTTP {response.status_code}: {response.text[:1000]}"
        )

    try:
        return response.json()
    except Exception:
        raise RuntimeError("API вернул некорректный JSON")


# ============================================================
# GITHUB GIST
# ============================================================

def gist_headers():
    if not GIST_TOKEN or not GIST_ID:
        fail("Не заданы GIST_TOKEN или GIST_ID")

    return {
        "Authorization": f"Bearer {GIST_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DVPN-Updater/3.0"
    }


def get_gist():
    url = f"{GITHUB_API}/gists/{GIST_ID}"

    response = requests.get(
        url,
        headers=gist_headers(),
        timeout=TIMEOUT
    )

    if not response.ok:
        fail(
            f"Не удалось прочитать Gist: "
            f"HTTP {response.status_code} {response.text[:500]}"
        )

    return response.json()


def read_device_token():
    log("Читаем Device Token из Gist...")

    gist = get_gist()
    file_info = gist.get("files", {}).get(TOKEN_FILENAME)

    if not file_info:
        log("device_token.txt отсутствует в Gist.")
        return ""

    content = file_info.get("content", "").strip()

    if not content and file_info.get("raw_url"):
        response = requests.get(
            file_info["raw_url"],
            timeout=TIMEOUT
        )

        if response.ok:
            content = response.text.strip()

    if not content:
        log("Файл Device Token пустой.")
        return ""

    log("Device Token прочитан.")
    return content


def update_gist(files):
    """
    Обновляет только переданные файлы.
    Остальные файлы Gist сохраняются.
    """

    url = f"{GITHUB_API}/gists/{GIST_ID}"

    payload = {
        "files": {
            filename: {
                "content": content
            }
            for filename, content in files.items()
        }
    }

    response = requests.patch(
        url,
        headers=gist_headers(),
        json=payload,
        timeout=TIMEOUT
    )

    if not response.ok:
        raise RuntimeError(
            f"Gist PATCH HTTP {response.status_code}: "
            f"{response.text[:1000]}"
        )

    log("Gist успешно обновлён: " + ", ".join(files.keys()))


# ============================================================
# DEVICE TOKEN
# ============================================================

def create_device_token():
    if not APP_TOKEN:
        fail("DVPN_APP_TOKEN отсутствует в GitHub Secrets")

    log("Создаём новый Device Token через POST /device...")

    response = api_request(
        "POST",
        f"{API}/device",
        json={
            "app_token": APP_TOKEN
        },
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json"
        }
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"Создание Device Token: HTTP {response.status_code}: "
            f"{response.text[:1000]}"
        )

    try:
        token = response.json().get("data", {}).get("token", "")
    except Exception:
        token = ""

    if not token:
        raise RuntimeError("POST /device не вернул data.token")

    log("Новый Device Token создан.")
    return token


# ============================================================
# COUNTRY
# ============================================================

def extract_list(payload):
    if isinstance(payload, list):
        return payload

    if not isinstance(payload, dict):
        return []

    data = payload.get("data")

    if isinstance(data, list):
        return data

    if isinstance(data, dict):
        for key in ("items", "results", "countries", "servers"):
            if isinstance(data.get(key), list):
                return data[key]

    for key in ("items", "results", "countries", "servers"):
        if isinstance(payload.get(key), list):
            return payload[key]

    return []


def resolve_country():
    if not COUNTRY_FILTER or COUNTRY_FILTER.lower() == "all":
        log("Фильтр страны: ALL")
        return None

    log("Получаем список стран...")

    payload = api_json("GET", f"{API}/country")
    countries = extract_list(payload)

    wanted = COUNTRY_FILTER.strip().lower()

    for country in countries:
        if not isinstance(country, dict):
            continue

        values = [
            str(country.get("id", "")),
            str(country.get("name", "")),
            str(country.get("code", "")),
            str(country.get("iso_code", ""))
        ]

        if any(value.lower() == wanted for value in values if value):
            country_id = country.get("id")

            if not country_id:
                break

            log(f"Выбрана страна: {country.get('name', country_id)}")
            return str(country_id)

    fail(f"Страна '{COUNTRY_FILTER}' не найдена в /country")


# ============================================================
# SERVER LIST
# ============================================================

def get_servers(country_id=None):
    log("Получаем список V2RAY серверов...")

    result = []
    offset = 0

    while True:
        url = (
            f"{API}/server"
            f"?filter=V2RAY&offset={offset}&limit={PAGE_SIZE}"
        )

        payload = api_json("GET", url)
        page = extract_list(payload)

        if not page:
            break

        selected = []

        for server in page:
            if not isinstance(server, dict):
                continue

            if not server.get("is_available", False):
                continue

            if country_id:
                if str(server.get("country_id", "")) != country_id:
                    continue

            selected.append(server)

        result.extend(selected)

        log(
            f"Страница offset={offset}: "
            f"получено {len(page)}, отобрано {len(selected)}"
        )

        if len(page) < PAGE_SIZE:
            break

        offset += PAGE_SIZE
        time.sleep(PAGE_DELAY)

    # Убираем повторяющиеся ID
    unique = {}
    for server in result:
        server_id = server.get("id")
        if server_id:
            unique[server_id] = server

    result = list(unique.values())

    log(f"Доступных серверов: {len(result)}")

    if not result:
        fail("Нет доступных серверов для выбранного фильтра")

    return result


# ============================================================
# CREDENTIALS
# ============================================================

def credentials_request(token, server_id):
    headers = {
        "X-Device-Token": token,
        "Accept": "application/json",
        "User-Agent": "DVPN-Updater/3.0"
    }

    response = api_request(
        "POST",
        f"{API}/server/{server_id}/credentials",
        headers=headers
    )

    return response


def parse_credentials(response):
    if response.status_code != 200:
        return None

    try:
        payload = response.json()
        data = payload["data"]

        handshake = data["connection_handshake"]["response"]
        addresses = handshake.get("addrs", [])
        encoded = handshake.get("data", "")

        if not data.get("uid") or not addresses or not encoded:
            return None

        decoded = base64.b64decode(encoded)
        metadata = json.loads(decoded)

        if not isinstance(metadata.get("metadata"), list):
            return None

        return data

    except Exception:
        return None


def probe_token(token, servers):
    """
    Проверяет возможность создания credentials.
    Не использует GET /device как критерий работоспособности.
    """

    log("Проверяем Device Token через создание credentials...")

    statuses = []

    for index, server in enumerate(servers[:PROBE_LIMIT], 1):
        server_id = server["id"]
        name = server.get("name", server_id)

        log(f"Проверка [{index}/{min(len(servers), PROBE_LIMIT)}]: {name}")

        try:
            response = credentials_request(token, server_id)
            statuses.append(response.status_code)

            credentials = parse_credentials(response)

            if credentials:
                log(f"Device Token рабочий. Credentials получены: {name}")
                return server_id, credentials

            log(
                f"Credentials не получены: "
                f"HTTP {response.status_code}"
            )

        except requests.RequestException as error:
            log(f"Сетевая ошибка при проверке: {error}")
            raise RuntimeError(
                "Сетевая ошибка проверки токена. "
                "Новый токен создавать не будем."
            )

        time.sleep(CREDENTIAL_DELAY)

    if statuses and all(status == 429 for status in statuses):
        raise RuntimeError(
            "Все проверочные запросы получили HTTP 429. "
            "Токен не заменяем."
        )

    return None, None


def get_working_token(old_token, servers):
    if old_token:
        try:
            server_id, credentials = probe_token(old_token, servers)

            if credentials:
                return old_token, server_id, credentials

            log(
                "Старый токен не смог создать credentials "
                "на проверенных серверах."
            )

        except RuntimeError as error:
            fail(str(error))

    log("Требуется новый Device Token.")

    new_token = create_device_token()

    try:
        server_id, credentials = probe_token(new_token, servers)
    except RuntimeError as error:
        fail("Ошибка проверки нового токена: " + str(error))

    if not credentials:
        fail(
            "Новый Device Token тоже не смог создать credentials. "
            "Gist не изменён."
        )

    # Сохраняем токен только после успешного credentials.
    update_gist({
        TOKEN_FILENAME: new_token + "\n"
    })

    log("Новый рабочий Device Token сохранён в Gist.")

    return new_token, server_id, credentials


# ============================================================
# VMESS gRPC
# ============================================================

def generate_vmess(server, credentials):
    handshake = credentials["connection_handshake"]["response"]

    addresses = handshake.get("addrs", [])
    if not addresses:
        return []

    address = addresses[0]
    uid = credentials.get("uid")

    if not uid:
        return []

    encoded = handshake.get("data", "")
    decoded = json.loads(base64.b64decode(encoded))

    metadata_list = decoded.get("metadata", [])

    result = []

    for metadata in metadata_list:
        if str(metadata.get("transport_protocol")) != "3":
            continue

        port = str(metadata.get("port", ""))

        if not port:
            continue

        name = server.get("name", "DVPN")

        config = {
            "v": "2",
            "ps": name,
            "add": address,
            "port": port,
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

        encoded_config = base64.b64encode(
            json.dumps(
                config,
                ensure_ascii=False,
                separators=(",", ":")
            ).encode()
        ).decode()

        result.append("vmess://" + encoded_config)

    return result


# ============================================================
# IDEONE
# ============================================================

def update_ideone(content):
    required = (
        IDEONE_ID,
        IDEONE_AUTOLOGIN,
        IDEONE_USERNAME
    )

    if not all(required):
        fail(
            "Не заданы IDEONE_ID, IDEONE_AUTOLOGIN "
            "или IDEONE_USERNAME"
        )

    cookies = {
        "autologin": IDEONE_AUTOLOGIN,
        "autologin_u": IDEONE_USERNAME
    }

    data = {
        "input": "",
        "source": content,
        "link": IDEONE_ID,
        "only_save": "true"
    }

    log("Обновляем Ideone...")

    response = requests.post(
        IDEONE_URL,
        cookies=cookies,
        data=data,
        timeout=TIMEOUT,
        allow_redirects=True
    )

    if not response.ok:
        raise RuntimeError(
            f"Ideone HTTP {response.status_code}: "
            f"{response.text[:500]}"
        )

    log("Ideone: запрос отправлен успешно.")


# ============================================================
# MAIN
# ============================================================

def main():
    log("DVPN VMess gRPC updater started.")

    if not GIST_ID or not GIST_TOKEN:
        fail("Не заданы GIST_ID / GIST_TOKEN")

    if not APP_TOKEN:
        fail("Не задан DVPN_APP_TOKEN")

    # 1. Список серверов
    country_id = resolve_country()
    servers = get_servers(country_id)

    # 2. Старый токен из Gist
    old_token = read_device_token()

    # 3. Проверка реальных credentials
    token, probe_server_id, probe_credentials = get_working_token(
        old_token,
        servers
    )

    # 4. Получение credentials и генерация VMess
    vmess_links = []
    successful = 0
    failed = 0

    log("Начинаем генерацию VMess gRPC...")

    for index, server in enumerate(servers, 1):
        server_id = server["id"]
        name = server.get("name", server_id)

        log(f"[{index}/{len(servers)}] {name}")

        try:
            if server_id == probe_server_id:
                credentials = probe_credentials
                log("Используем уже полученные проверочные credentials.")
            else:
                response = credentials_request(token, server_id)

                credentials = parse_credentials(response)

                if not credentials:
                    log(
                        f"Credentials ошибка: "
                        f"HTTP {response.status_code}"
                    )
                    failed += 1
                    time.sleep(CREDENTIAL_DELAY)
                    continue

            links = generate_vmess(server, credentials)

            if links:
                vmess_links.extend(links)
                successful += 1

                log(f"Добавлено VMess gRPC: {len(links)}")
            else:
                log("gRPC metadata отсутствует.")
                failed += 1

        except Exception as error:
            log(f"Ошибка сервера {name}: {error}")
            failed += 1

        time.sleep(CREDENTIAL_DELAY)

    # Удаляем дубликаты ссылок, сохраняя порядок
    vmess_links = list(dict.fromkeys(vmess_links))

    if not vmess_links:
        fail("Не удалось создать ни одной VMess gRPC ссылки.")

    output = "\n".join(vmess_links) + "\n"

    log("--------------------------------")
    log(f"Серверов успешно обработано: {successful}")
    log(f"Ошибок серверов: {failed}")
    log(f"VMess gRPC ссылок: {len(vmess_links)}")
    log("--------------------------------")

    # 5. Публикация
    update_ideone(output)

    update_gist({
        OUTPUT_FILENAME: output
    })

    log("DVPN VMess gRPC updater completed successfully.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        fail("Остановлено пользователем.")
    except Exception as error:
        fail(str(error))
