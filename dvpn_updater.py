
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
DVPN SDK -> VMess gRPC -> Ideone + GitHub Gist.

Device Token:
  1. Read from Secret Gist.
  2. Test credentials on up to 5 available servers.
  3. If all control requests fail with 401/403/500, create a new token.
  4. Save the new token to Gist ONLY after successful credentials.
  5. Reuse successful probe credentials during VMess generation.

Karing Ulink is intentionally removed.
"""

import os
import sys
import json
import base64
import time
import requests

from urllib.parse import quote
from datetime import datetime, timezone


# ============================================================
# CONFIGURATION
# ============================================================

API_BASE = "https://swift-cedar-studio-1975.sbs"

APP_TOKEN = os.getenv("DVPN_APP_TOKEN", "").strip()
COUNTRY_FILTER = os.getenv("DVPN_COUNTRY", "all").strip()

GIST_TOKEN = os.getenv("GIST_TOKEN", "").strip()
GIST_ID = os.getenv("GIST_ID", "").strip()

IDEONE_ID = os.getenv("IDEONE_ID", "").strip()
IDEONE_AUTOLOGIN = os.getenv("IDEONE_AUTOLOGIN", "").strip()
IDEONE_USERNAME = os.getenv("IDEONE_USERNAME", "").strip()

TOKEN_FILENAME = "device_token.txt"
OUTPUT_FILENAME = "gistfile1.txt"

PAGE_LIMIT = 10
PROBE_COUNT = 5
REQUEST_TIMEOUT = 30
MAX_RETRIES = 2

GITHUB_API = "https://api.github.com"


# ============================================================
# EXCEPTIONS
# ============================================================

class APIError(Exception):
    pass


class TokenRejected(Exception):
    pass


class TokenProbeError(Exception):
    pass


# ============================================================
# HTTP SESSION
# ============================================================

session = requests.Session()

session.headers.update({
    "User-Agent": "DVPN-Android-SDK/1.0",
    "Accept": "application/json",
})


def log(message):
    print(message, flush=True)


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def request(method, url, **kwargs):
    """
    Retry network errors and HTTP 429/5xx.
    Never prints request headers or secrets.
    """

    kwargs.setdefault("timeout", REQUEST_TIMEOUT)

    last_error = None

    for attempt in range(MAX_RETRIES + 1):
        try:
            response = session.request(method, url, **kwargs)

            if response.status_code == 429 or response.status_code >= 500:
                if attempt < MAX_RETRIES:
                    wait = 2 ** attempt
                    log(
                        f"HTTP {response.status_code}. "
                        f"Повтор через {wait} сек."
                    )
                    time.sleep(wait)
                    continue

            return response

        except requests.RequestException as exc:
            last_error = exc

            if attempt < MAX_RETRIES:
                wait = 2 ** attempt
                log(f"Сетевая ошибка. Повтор через {wait} сек.")
                time.sleep(wait)
                continue

    raise APIError(f"Сетевая ошибка: {last_error}")


def response_json(response):
    try:
        return response.json()
    except Exception:
        raise APIError(
            f"Сервер вернул некорректный JSON. "
            f"HTTP {response.status_code}"
        )


# ============================================================
# GITHUB GIST
# ============================================================

def gist_headers():
    return {
        "Authorization": f"Bearer {GIST_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def get_gist():
    url = f"{GITHUB_API}/gists/{GIST_ID}"

    response = request(
        "GET",
        url,
        headers=gist_headers(),
    )

    if response.status_code != 200:
        raise APIError(
            f"Не удалось прочитать Gist: HTTP {response.status_code}"
        )

    return response_json(response)


def read_gist_file(filename):
    gist = get_gist()
    file_info = gist.get("files", {}).get(filename)

    if not file_info:
        return ""

    content = file_info.get("content", "")

    if content and not file_info.get("truncated", False):
        return content.strip()

    raw_url = file_info.get("raw_url")

    if raw_url:
        response = request(
            "GET",
            raw_url,
            headers={
                "Authorization": f"Bearer {GIST_TOKEN}",
                "User-Agent": "DVPN-Updater",
            },
        )

        if response.status_code == 200:
            return response.text.strip()

    return content.strip()


def update_gist_file(filename, content):
    """
    PATCH updates only the specified file.
    Other Gist files are preserved.
    """

    url = f"{GITHUB_API}/gists/{GIST_ID}"

    payload = {
        "files": {
            filename: {
                "content": content
            }
        }
    }

    response = request(
        "PATCH",
        url,
        headers=gist_headers(),
        json=payload,
    )

    if response.status_code not in (200, 201):
        raise APIError(
            f"Не удалось обновить Gist: HTTP {response.status_code}"
        )

    log(f"Gist обновлён: {filename}")


# ============================================================
# DVPN API
# ============================================================

def api_headers(token=None):
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    if token:
        headers["X-Device-Token"] = token

    return headers


def create_device_token():
    log("Создаём новый Device Token...")

    if not APP_TOKEN:
        raise APIError("Не задан DVPN_APP_TOKEN.")

    response = request(
        "POST",
        f"{API_BASE}/device",
        headers=api_headers(),
        json={
            "app_token": APP_TOKEN
        },
    )

    if response.status_code != 200:
        raise APIError(
            f"Создание Device Token: HTTP {response.status_code}"
        )

    payload = response_json(response)

    token = (
        payload.get("data", {}).get("token")
        if isinstance(payload.get("data"), dict)
        else None
    )

    if not token:
        raise APIError("API не вернул data.token.")

    log("Новый Device Token получен.")
    return str(token).strip()


# ============================================================
# SERVER LIST
# ============================================================

def extract_server_list(payload):
    """
    Supports common response layouts:
      data: [...]
      data: {servers: [...]}
      data: {items: [...]}
    """

    data = payload.get("data")

    if isinstance(data, list):
        return data

    if isinstance(data, dict):
        for key in ("servers", "items", "results"):
            value = data.get(key)
            if isinstance(value, list):
                return value

    for key in ("servers", "items", "results"):
        value = payload.get(key)
        if isinstance(value, list):
            return value

    return []


def get_all_servers(token):
    log("Получаем полный список V2RAY серверов...")

    servers = []
    offset = 0

    while True:
        response = request(
            "GET",
            f"{API_BASE}/server",
            headers=api_headers(token),
            params={
                "filter": "V2RAY",
                "offset": offset,
                "limit": PAGE_LIMIT,
            },
        )

        if response.status_code in (401, 403):
            raise TokenRejected(
                f"Список серверов отклонил токен: HTTP {response.status_code}"
            )

        if response.status_code != 200:
            raise APIError(
                f"Получение серверов: HTTP {response.status_code}"
            )

        payload = response_json(response)
        page = extract_server_list(payload)

        if not page:
            break

        servers.extend(page)

        if len(page) < PAGE_LIMIT:
            break

        offset += PAGE_LIMIT

        if offset > 10000:
            raise APIError("Слишком много страниц серверов.")

    # Remove duplicate IDs.
    unique = []
    seen = set()

    for server in servers:
        if not isinstance(server, dict):
            continue

        server_id = server.get("id")

        if not server_id or server_id in seen:
            continue

        seen.add(server_id)
        unique.append(server)

    log(f"Получено серверов: {len(unique)}")
    return unique


def is_server_available(server):
    value = server.get("is_available")

    if value is None:
        value = server.get("available")

    if value is None:
        return True

    if isinstance(value, str):
        return value.strip().lower() not in (
            "false", "0", "no", "disabled"
        )

    return bool(value)


# ============================================================
# COUNTRY FILTER
# ============================================================

def resolve_country(token, country_value):
    """
    Returns a country ID if DVPN_COUNTRY is not 'all'.
    Accepts an ID, country name or country code.
    """

    if not country_value or country_value.lower() == "all":
        return None

    log("Получаем список стран...")

    response = request(
        "GET",
        f"{API_BASE}/country",
        headers=api_headers(token),
    )

    if response.status_code in (401, 403):
        raise TokenRejected(
            f"Список стран отклонил токен: HTTP {response.status_code}"
        )

    if response.status_code != 200:
        raise APIError(
            f"Получение стран: HTTP {response.status_code}"
        )

    payload = response_json(response)
    data = payload.get("data")

    if isinstance(data, dict):
        countries = data.get("countries", data.get("items", []))
    elif isinstance(data, list):
        countries = data
    else:
        countries = []

    wanted = country_value.strip().lower()

    for country in countries:
        if not isinstance(country, dict):
            continue

        country_id = str(country.get("id", "")).strip()
        name = str(
            country.get("name", country.get("title", ""))
        ).strip().lower()
        code = str(
            country.get("code", country.get("iso_code", ""))
        ).strip().lower()

        if wanted in (country_id.lower(), name, code):
            log(f"Выбрана страна: {country.get('name', country_id)}")
            return country_id

    raise APIError(
        f"Страна '{country_value}' не найдена в API."
    )


def filter_servers_by_country(servers, country_id):
    if not country_id:
        return servers

    result = []

    for server in servers:
        server_country = server.get("country_id")

        if server_country is None:
            country = server.get("country")

            if isinstance(country, dict):
                server_country = country.get("id")
            else:
                server_country = country

        if str(server_country) == str(country_id):
            result.append(server)

    return result


# ============================================================
# CREDENTIALS
# ============================================================

def get_credentials(token, server_id):
    return request(
        "POST",
        f"{API_BASE}/server/{quote(str(server_id), safe='')}/credentials",
        headers=api_headers(token),
    )


def decode_handshake(response):
    """
    Validates credentials response and returns:
      address, uid, metadata
    """

    payload = response_json(response)

    data = payload.get("data")

    if not isinstance(data, dict):
        raise APIError("В credentials отсутствует data.")

    handshake = data.get("connection_handshake")

    if not isinstance(handshake, dict):
        raise APIError("Отсутствует connection_handshake.")

    handshake_response = handshake.get("response")

    if not isinstance(handshake_response, dict):
        raise APIError("Отсутствует connection_handshake.response.")

    addresses = handshake_response.get("addrs")

    if not isinstance(addresses, list) or not addresses:
        raise APIError("В handshake отсутствует addrs.")

    address = str(addresses[0]).strip()

    if not address:
        raise APIError("Пустой адрес сервера.")

    uid = str(data.get("uid", "")).strip()

    if not uid:
        raise APIError("В credentials отсутствует UID.")

    encoded_data = handshake_response.get("data")

    if not encoded_data:
        raise APIError("В handshake отсутствует metadata data.")

    try:
        decoded = base64.b64decode(
            encoded_data,
            validate=False,
        )

        metadata_payload = json.loads(decoded.decode("utf-8"))

    except Exception as exc:
        raise APIError(f"Не удалось декодировать metadata: {exc}")

    if isinstance(metadata_payload, dict):
        metadata = metadata_payload.get("metadata", [])
    elif isinstance(metadata_payload, list):
        metadata = metadata_payload
    else:
        metadata = []

    if not isinstance(metadata, list):
        raise APIError("Некорректный формат metadata.")

    return {
        "address": address,
        "uid": uid,
        "metadata": metadata,
    }


def metadata_dict(metadata):
    result = {}

    for item in metadata:
        if not isinstance(item, dict):
            continue

        key = (
            item.get("key")
            or item.get("name")
            or item.get("type")
        )

        value = item.get("value")

        if key is not None:
            result[str(key).lower()] = value

    return result


def get_grpc_port(metadata):
    values = metadata_dict(metadata)

    possible_keys = (
        "port",
        "server_port",
        "grpc_port",
        "transport_port",
        "remote_port",
    )

    for key in possible_keys:
        value = values.get(key)

        if value is not None:
            try:
                port = int(value)
                if 1 <= port <= 65535:
                    return port
            except (TypeError, ValueError):
                pass

    # Some API responses may contain a nested port field.
    for item in metadata:
        if not isinstance(item, dict):
            continue

        for key in possible_keys:
            value = item.get(key)

            if value is not None:
                try:
                    port = int(value)
                    if 1 <= port <= 65535:
                        return port
                except (TypeError, ValueError):
                    pass

    return None


def is_grpc(metadata):
    values = metadata_dict(metadata)

    for key, value in values.items():
        if key in (
            "transport_protocol",
            "transportprotocol",
        ):
            try:
                return int(value) == 3
            except (TypeError, ValueError):
                return False

    return False


# ============================================================
# TOKEN PROBE
# ============================================================

def probe_token(token, servers):
    """
    Checks credentials on up to 5 available servers.

    Returns:
      (server_id, credentials)

    Raises:
      TokenRejected - all tested servers rejected the token.
      TokenProbeError - insufficient evidence or API/network issue.
    """

    eligible = [
        server for server in servers
        if is_server_available(server)
    ]

    eligible = eligible[:PROBE_COUNT]

    if not eligible:
        raise TokenProbeError(
            "Нет доступных серверов для проверки Device Token."
        )

    log(
        f"Проверяем Device Token через credentials "
        f"на {len(eligible)} серверах..."
    )

    results = []

    for index, server in enumerate(eligible, start=1):
        server_id = server.get("id")
        server_name = server.get("name") or str(server_id)

        log(f"Проверка [{index}/{len(eligible)}]: {server_name}")

        try:
            response = get_credentials(token, server_id)

        except APIError as exc:
            raise TokenProbeError(
                f"Сетевая/API ошибка при проверке [{index}]: {exc}"
            )

        status = response.status_code

        if status == 200:
            try:
                credentials = decode_handshake(response)

                if not is_grpc(credentials["metadata"]):
                    log("HTTP 200, но сервер не вернул gRPC metadata.")
                    results.append(("invalid_handshake", status))
                    continue

                log("Credentials успешно получены. Токен рабочий.")

                return server_id, credentials

            except APIError as exc:
                log(f"HTTP 200, но handshake некорректен: {exc}")
                results.append(("invalid_handshake", status))
                continue

        log(f"Credentials не получены: HTTP {status}")
        results.append(("http", status))

        # 429 is never a reason to rotate a token.
        if status == 429:
            raise TokenProbeError(
                "API вернул HTTP 429. Токен не меняем."
            )

        # A network/server outage is not proof of an invalid token.
        if status >= 500 and status != 500:
            raise TokenProbeError(
                f"API вернул HTTP {status}. Токен не меняем."
            )

        if status not in (401, 403, 500):
            raise TokenProbeError(
                f"Неожиданный HTTP {status}. Токен не меняем."
            )

    # Rotation is allowed only if every control server returned
    # one of these token-rejection responses.
    statuses = [
        status
        for kind, status in results
        if kind == "http"
    ]

    all_token_failures = (
        len(results) == len(eligible)
        and len(statuses) == len(eligible)
        and all(status in (401, 403, 500) for status in statuses)
    )

    if all_token_failures:
        raise TokenRejected(
            f"Все {len(eligible)} контрольных серверов "
            "отклонили credentials."
        )

    raise TokenProbeError(
        "Не удалось подтвердить работоспособность токена. "
        "Автоматическая замена отменена."
    )


# ============================================================
# TOKEN SELECTION / ROTATION
# ============================================================

def get_working_token():
    """
    Reads saved token, tests it, and rotates only when necessary.
    """

    old_token = ""

    try:
        log("Читаем Device Token из Gist...")
        old_token = read_gist_file(TOKEN_FILENAME)

        if old_token:
            log("Device Token прочитан.")
        else:
            log("В Gist пока нет Device Token.")

    except APIError as exc:
        raise APIError(f"Ошибка чтения Device Token из Gist: {exc}")

    if old_token:
        log("Получаем список серверов для проверки сохранённого токена...")

        try:
            old_servers = get_all_servers(old_token)

        except TokenRejected:
            log(
                "Сохранённый токен отклонён при получении списка серверов."
            )
            old_servers = None

        if old_servers is not None:
            try:
                probe_server_id, probe_credentials = probe_token(
                    old_token,
                    old_servers,
                )

                return (
                    old_token,
                    old_servers,
                    probe_server_id,
                    probe_credentials,
                )

            except TokenRejected as exc:
                log(f"Сохранённый токен не работает: {exc}")

            except TokenProbeError as exc:
                raise APIError(
                    f"Проверка старого токена прервана: {exc}"
                )

    else:
        log("Сохранённого токена нет. Создаём новый.")

    # A new token is created only after the old one was rejected
    # or there was no saved token.
    new_token = create_device_token()

    log("Получаем список серверов с новым токеном...")
    new_servers = get_all_servers(new_token)

    try:
        probe_server_id, probe_credentials = probe_token(
            new_token,
            new_servers,
        )

    except Exception:
        log(
            "Новый токен не прошёл проверку. "
            "Сохранённый токен в Gist не изменён."
        )
        raise

    # Save only after successful credentials.
    log("Новый токен прошёл проверку. Сохраняем его в Gist...")

    update_gist_file(
        TOKEN_FILENAME,
        new_token + "\n",
    )

    log("Новый Device Token сохранён.")

    return (
        new_token,
        new_servers,
        probe_server_id,
        probe_credentials,
    )


# ============================================================
# VMESS GENERATION
# ============================================================

def build_vmess(server, credentials):
    address = credentials["address"]
    uid = credentials["uid"]
    metadata = credentials["metadata"]

    port = get_grpc_port(metadata)

    if not port:
        raise APIError(
            f"Не удалось определить gRPC port для "
            f"{server.get('name', server.get('id'))}."
        )

    if not is_grpc(metadata):
        raise APIError("Сервер не поддерживает gRPC transport.")

    config = {
        "v": "2",
        "ps": str(server.get("name") or "DVPN"),
        "add": address,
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
        "fp": "",
    }

    raw = json.dumps(
        config,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")

    encoded = base64.b64encode(raw).decode("ascii")

    return "vmess://" + encoded


def generate_vmess(token, servers, probe_server_id, probe_credentials):
    available = [
        server for server in servers
        if is_server_available(server)
    ]

    country_id = resolve_country(token, COUNTRY_FILTER)

    selected = filter_servers_by_country(
        available,
        country_id,
    )

    log(f"Доступных серверов после фильтра: {len(selected)}")

    if not selected:
        raise APIError("Нет серверов для генерации VMess.")

    links = []
    seen = set()

    success_count = 0
    failed_count = 0

    for index, server in enumerate(selected, start=1):
        server_id = server.get("id")
        server_name = server.get("name") or str(server_id)

        log(f"[{index}/{len(selected)}] {server_name}")

        try:
            # Reuse the exact successful probe credentials.
            if str(server_id) == str(probe_server_id):
                credentials = probe_credentials
                log("Используем ранее полученные контрольные credentials.")

            else:
                response = get_credentials(token, server_id)

                if response.status_code != 200:
                    log(
                        f"Пропуск: credentials HTTP "
                        f"{response.status_code}"
                    )
                    failed_count += 1
                    continue

                credentials = decode_handshake(response)

            link = build_vmess(server, credentials)

            if link not in seen:
                seen.add(link)
                links.append(link)
                success_count += 1

        except APIError as exc:
            log(f"Ошибка сервера: {exc}")
            failed_count += 1

        except Exception as exc:
            log(f"Неожиданная ошибка: {exc}")
            failed_count += 1

    if not links:
        raise APIError("Не удалось создать ни одной VMess gRPC ссылки.")

    log("")
    log(f"Успешно: {success_count}")
    log(f"Пропущено: {failed_count}")
    log(f"Уникальных VMess: {len(links)}")

    return "\n".join(links) + "\n"


# ============================================================
# IDEONE
# ============================================================

def update_ideone(content):
    if not (
        IDEONE_ID
        and IDEONE_AUTOLOGIN
        and IDEONE_USERNAME
    ):
        log("Ideone пропущен: не заданы необходимые Secrets.")
        return

    log("Обновляем Ideone...")

    url = "https://ideone.com/"

    cookies = {
        "autologin": IDEONE_AUTOLOGIN,
        "autologin_u": IDEONE_USERNAME,
    }

    data = {
        "input": "",
        "source": content,
        "link": IDEONE_ID,
        "only_save": "true",
    }

    response = request(
        "POST",
        url,
        cookies=cookies,
        data=data,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": f"https://ideone.com/{IDEONE_ID}",
        },
    )

    if response.status_code not in (200, 302):
        raise APIError(
            f"Ideone update failed: HTTP {response.status_code}"
        )

    log("Ideone обновлён.")


# ============================================================
# MAIN
# ============================================================

def validate_environment():
    required = {
        "DVPN_APP_TOKEN": APP_TOKEN,
        "GIST_TOKEN": GIST_TOKEN,
        "GIST_ID": GIST_ID,
    }

    missing = [
        name for name, value in required.items()
        if not value
    ]

    if missing:
        raise APIError(
            "Не заданы обязательные GitHub Secrets: "
            + ", ".join(missing)
        )


def main():
    log("=" * 60)
    log("DVPN VMess gRPC updater started")
    log(utc_now())
    log("=" * 60)

    validate_environment()

    # 1. Get a token that has passed real credentials validation.
    (
        token,
        servers,
        probe_server_id,
        probe_credentials,
    ) = get_working_token()

    # 2. Generate VMess gRPC only.
    content = generate_vmess(
        token,
        servers,
        probe_server_id,
        probe_credentials,
    )

    # 3. Update Ideone.
    update_ideone(content)

    # 4. Update only gistfile1.txt.
    update_gist_file(
        OUTPUT_FILENAME,
        content,
    )

    log("")
    log("=" * 60)
    log("DVPN UPDATE COMPLETED")
    log(f"VMess links: {len(content.strip().splitlines())}")
    log(f"Updated: {OUTPUT_FILENAME}")
    log(utc_now())
    log("=" * 60)


if __name__ == "__main__":
    try:
        main()

    except KeyboardInterrupt:
        log("Остановлено пользователем.")
        sys.exit(130)

    except Exception as exc:
        log("")
        log("=" * 60)
        log(f"FATAL: {exc}")
        log("=" * 60)
        sys.exit(1)
