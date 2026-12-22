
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
    "User-Agent": "DVPN-Updater/4.0"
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
# HTTP HELPERS
# ============================================================

def request_with_retry(method, url, **kwargs):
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


def api_request(method, url, token=None, **kwargs):
    headers = dict(kwargs.pop("headers", {}) or {})

    if token:
        headers["X-Device-Token"] = token

    headers.setdefault("Accept", "application/json")
    headers.setdefault("User-Agent", "DVPN-Updater/4.0")

    return request_with_retry(
        method,
        url,
        headers=headers,
        **kwargs
    )


def api_json(method, url, token=None, **kwargs):
    response = api_request(
        method,
        url,
        token=token,
        **kwargs
    )

    if not response.ok:
        raise RuntimeError(
            f"HTTP {response.status_code}: "
            f"{response.text[:1000]}"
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
        "User-Agent": "DVPN-Updater/4.0"
    }


def get_gist():
    response = requests.get(
        f"{GITHUB_API}/gists/{GIST_ID}",
        headers=gist_headers(),
        timeout=TIMEOUT
    )

    if not response.ok:
        fail(
            f"Не удалось прочитать Gist: "
            f"HTTP {response.status_code}: "
            f"{response.text[:500]}"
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
    PATCH обновляет только указанные файлы.
    Остальные файлы Gist не удаляются.
    """

    payload = {
        "files": {
            filename: {
                "content": content
            }
            for filename, content in files.items()
        }
    }

    response = requests.patch(
        f"{GITHUB_API}/gists/{GIST_ID}",
        headers=gist_headers(),
        json=payload,
        timeout=TIMEOUT
    )

    if not response.ok:
        raise RuntimeError(
            f"Gist PATCH HTTP {response.status_code}: "
            f"{response.text[:1000]}"
        )

    log("Gist обновлён: " + ", ".join(files.keys()))


# ============================================================
# DEVICE TOKEN
# ============================================================

def create_device_token():
    if not APP_TOKEN:
        fail("DVPN_APP_TOKEN отсутствует в GitHub Secrets")

    log("Создаём новый Device Token...")

    response = request_with_retry(
        "POST",
        f"{API}/device",
        json={"app_token": APP_TOKEN},
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "DVPN-Updater/4.0"
        },
        timeout=TIMEOUT
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"POST /device HTTP {response.status_code}: "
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
# SERVER LIST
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


def get_all_servers(token):
    log("Получаем полный список V2RAY серверов...")

    result = []
    offset = 0

    while True:
        url = (
            f"{API}/server"
            f"?filter=V2RAY&offset={offset}&limit={PAGE_SIZE}"
        )

        payload = api_json(
            "GET",
            url,
            token=token
        )

        page = extract_list(payload)

        if not page:
            break

        result.extend(page)

        log(
            f"Страница offset={offset}: "
            f"получено {len(page)}"
        )

        if len(page) < PAGE_SIZE:
            break

        offset += PAGE_SIZE
        time.sleep(PAGE_DELAY)

    unique = {}

    for server in result:
        if not isinstance(server, dict):
            continue

        server_id = server.get("id")

        if server_id:
            unique[server_id] = server

    result = list(unique.values())

    log(f"Всего серверов V2RAY: {len(result)}")

    if not result:
        fail("API не вернул ни одного V2RAY сервера")

    return result


# ============================================================
# CREDENTIALS
# ============================================================

def credentials_request(token, server_id):
    return api_request(
        "POST",
        f"{API}/server/{server_id}/credentials",
        token=token
    )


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

        decoded = json.loads(
            base64.b64decode(encoded)
        )

        if not isinstance(decoded.get("metadata"), list):
            return None

        return data

    except Exception:
        return None


def probe_token(token, servers):
    """
    Проверяет реальную возможность создания credentials.

    HTTP 500/401/403 для всех контрольных серверов
    означает, что токен не прошёл проверку.

    Сетевые ошибки и 429 не считаются доказательством
    неработоспособности токена.
    """

    log("Проверяем Device Token через credentials...")

    statuses = []

    for index, server in enumerate(
        servers[:PROBE_LIMIT],
        1
    ):
        server_id = server["id"]
        name = server.get("name", server_id)

        log(
            f"Проверка [{index}/{min(len(servers), PROBE_LIMIT)}]: "
            f"{name}"
        )

        try:
            response = credentials_request(
                token,
                server_id
            )

        except requests.RequestException as error:
            raise RuntimeError(
                f"Сетевая ошибка при проверке credentials: {error}"
            )

        status = response.status_code
        statuses.append(status)

        credentials = parse_credentials(response)

        if credentials:
            log(f"Токен рабочий: {name}")
            return server_id, credentials

        log(
            f"Credentials не получены: "
            f"HTTP {status}"
        )

        if status == 429:
            raise RuntimeError(
                "API ограничил частоту запросов (429). "
                "Токен не заменяем."
            )

        if status >= 500:
            time.sleep(CREDENTIAL_DELAY)

        else:
            time.sleep(CREDENTIAL_DELAY)

    # Временные ошибки сервера не доказывают
    # неработоспособность Device Token.
    if any(status >= 500 for status in statuses):
        raise RuntimeError(
            "Контрольные credentials получили HTTP 5xx. "
            "Это может быть сбой API. Токен не заменяем."
        )

    if not statuses:
        raise RuntimeError(
            "Не удалось выполнить проверку credentials."
        )

    return None, None


def get_working_token(old_token, servers):
    if old_token:
        log("Проверяем сохранённый токен из Gist...")

        try:
            server_id, credentials = probe_token(
                old_token,
                servers
            )

        except RuntimeError as error:
            fail(str(error))

        if credentials:
            return old_token, server_id, credentials

        log("Сохранённый токен не прошёл проверку credentials.")

    log("Создаём новый Device Token...")

    try:
        new_token = create_device_token()
    except Exception as error:
        fail(str(error))

    try:
        server_id, credentials = probe_token(
            new_token,
            servers
        )

    except RuntimeError as error:
        fail(
            "Не удалось проверить новый токен: " + str(error)
        )

    if not credentials:
        fail(
            "Новый токен не смог создать credentials. "
            "Старый токен в Gist не изменён."
        )

    # Записываем только после успешного credentials.
    update_gist({
        TOKEN_FILENAME: new_token + "\n"
    })

    log("Новый рабочий Device Token сохранён в Gist.")

    return new_token, server_id, credentials


# ============================================================
# COUNTRY FILTER
# ============================================================

def resolve_country(token):
    if not COUNTRY_FILTER or COUNTRY_FILTER.lower() == "all":
        log("Фильтр страны: ALL")
        return None

    log("Получаем список стран...")

    payload = api_json(
        "GET",
        f"{API}/country",
        token=token
    )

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

        if any(
            value.lower() == wanted
            for value in values
            if value
        ):
            country_id = country.get("id")

            if country_id:
                log(
                    "Выбрана страна: "
                    + str(country.get("name", country_id))
                )

                return str(country_id)

    fail(
        f"Страна '{COUNTRY_FILTER}' не найдена в /country"
    )


def filter_servers(servers, country_id):
    result = []

    for server in servers:
        if not server.get("is_available", False):
            continue

        if country_id:
            if str(server.get("country_id", "")) != country_id:
                continue

        result.append(server)

    log(f"Доступных серверов после фильтра: {len(result)}")

    if not result:
        fail("Нет доступных серверов после фильтрации")

    return result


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

    decoded = json.loads(
        base64.b64decode(encoded)
    )

    metadata_list = decoded.get("metadata", [])

    result = []

    for metadata in metadata_list:
        if str(metadata.get("transport_protocol")) != "3":
            continue

        port = str(metadata.get("port", ""))

        if not port:
            continue

        config = {
            "v": "2",
            "ps": server.get("name", "DVPN"),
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

        result.append(
            "vmess://" + encoded_config
        )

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

    # 1. Получаем серверы для проверки credentials.
    # /server обязательно вызывается с токеном.
    old_token = read_device_token()

    if not old_token:
        log("В Gist нет сохранённого Device Token.")

        # Для получения контрольных серверов нужен токен.
        # Создаём временный новый токен, проверяем его,
        # и сохраняем только после успешных credentials.
        token = create_device_token()

        try:
            all_servers = get_all_servers(token)
        except Exception as error:
            fail(
                "Не удалось получить контрольные серверы: "
                + str(error)
            )

        try:
            server_id, credentials = probe_token(
                token,
                all_servers
            )
        except RuntimeError as error:
            fail(str(error))

        if not credentials:
            fail(
                "Новый токен не прошёл проверку credentials."
            )

        update_gist({
            TOKEN_FILENAME: token + "\n"
        })

        log("Новый Device Token сохранён в Gist.")

    else:
        # Важно: серверы получаем с токеном.
        try:
            all_servers = get_all_servers(old_token)
        except Exception as error:
            fail(
                "Не удалось получить серверы со старым токеном: "
                + str(error)
            )

        token, server_id, credentials = get_working_token(
            old_token,
            all_servers
        )

    # 2. Получаем страны с уже проверенным токеном.
    country_id = resolve_country(token)

    # 3. Применяем фильтр к списку серверов.
    servers = filter_servers(
        all_servers,
        country_id
    )

    # 4. Проверочный сервер мог не попасть в фильтр.
    # Если он попал — используем его credentials повторно.
    vmess_links = []
    successful = 0
    failed = 0

    log("Начинаем генерацию VMess gRPC...")

    for index, server in enumerate(servers, 1):
        server_id = server["id"]
        name = server.get("name", server_id)

        log(f"[{index}/{len(servers)}] {name}")

        try:
            if server_id == server_id and server_id == server.get("id"):
                # Используем контрольные credentials только
                # для того сервера, на котором они получены.
                pass

            # Не используем контрольные credentials для другого
            # сервера: получаем актуальные credentials.
            if server_id == server.get("id"):
                response = credentials_request(
                    token,
                    server_id
                )

                current_credentials = parse_credentials(
                    response
                )

            if not current_credentials:
                log(
                    "Credentials не получены: "
                    f"HTTP {response.status_code}"
                )
                failed += 1
                time.sleep(CREDENTIAL_DELAY)
                continue

            links = generate_vmess(
                server,
                current_credentials
            )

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

    vmess_links = list(dict.fromkeys(vmess_links))

    if not vmess_links:
        fail("Не удалось создать ни одной VMess gRPC ссылки.")

    output = "\n".join(vmess_links) + "\n"

    log("--------------------------------")
    log(f"Серверов успешно обработано: {successful}")
    log(f"Ошибок серверов: {failed}")
    log(f"VMess gRPC ссылок: {len(vmess_links)}")
    log("--------------------------------")

    # 5. Публикуем результат.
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
