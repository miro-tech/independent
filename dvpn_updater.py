
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import json
import base64
import time
import requests

from urllib.parse import quote
from datetime import datetime, timezone


# ============================================================
# CONFIG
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
MAX_RETRIES = 3

GITHUB_API = "https://api.github.com"

session = requests.Session()
session.headers.update({
    "User-Agent": "DVPN-Android-SDK/1.0",
    "Accept": "application/json",
})


# ============================================================
# EXCEPTIONS / LOGGING
# ============================================================

class APIError(Exception):
    pass


class TokenRejected(Exception):
    pass


class TokenProbeError(Exception):
    pass


def log(message):
    print(message, flush=True)


def utc_now():
    return datetime.now(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )


def request(method, url, retries=None, **kwargs):
    kwargs.setdefault("timeout", REQUEST_TIMEOUT)

    if retries is None:
        retries = MAX_RETRIES

    last_error = None

    for attempt in range(retries + 1):
        try:
            response = session.request(
                method,
                url,
                **kwargs
            )

            if (
                response.status_code == 429
                or response.status_code >= 500
            ):
                if attempt < retries:
                    wait = min(2 ** attempt, 10)

                    log(
                        f"HTTP {response.status_code}. "
                        f"Повтор через {wait} сек. "
                        f"({attempt + 1}/{retries})"
                    )

                    time.sleep(wait)
                    continue

            return response

        except requests.RequestException as exc:
            last_error = exc

            if attempt < retries:
                wait = min(2 ** attempt, 10)

                log(
                    f"Сетевая ошибка. Повтор через "
                    f"{wait} сек. ({attempt + 1}/{retries})"
                )

                time.sleep(wait)

    raise APIError(
        f"Сетевая ошибка после повторных попыток: {last_error}"
    )


def response_json(response):
    try:
        return response.json()
    except Exception:
        raise APIError(
            f"Некорректный JSON. HTTP {response.status_code}"
        )


# ============================================================
# DEBUG METADATA
# ============================================================

def redact_debug(value, parent_key=""):
    sensitive_words = (
        "token",
        "password",
        "secret",
        "authorization",
        "private",
        "uid",
        "uuid",
        "address",
        "ip_address",
        "wallet",
    )

    key_lower = str(parent_key).lower()

    if any(word in key_lower for word in sensitive_words):
        return "<REDACTED>"

    if isinstance(value, dict):
        result = {}

        for key, item in value.items():
            result[key] = redact_debug(item, key)

        return result

    if isinstance(value, list):
        return [
            redact_debug(item, parent_key)
            for item in value
        ]

    return value


def debug_metadata(metadata_payload, reason=""):
    log("")
    log("=" * 60)
    log("DEBUG: METADATA STRUCTURE")

    if reason:
        log(f"Причина: {reason}")

    log("-" * 60)

    safe_data = redact_debug(metadata_payload)

    try:
        print(
            json.dumps(
                safe_data,
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )
    except Exception as exc:
        log(f"Не удалось вывести metadata: {exc}")
        log(repr(safe_data))

    log("=" * 60)
    log("END DEBUG METADATA")
    log("=" * 60)
    log("")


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
    response = request(
        "GET",
        f"{GITHUB_API}/gists/{GIST_ID}",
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
    payload = {
        "files": {
            filename: {
                "content": content
            }
        }
    }

    response = request(
        "PATCH",
        f"{GITHUB_API}/gists/{GIST_ID}",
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
        json={"app_token": APP_TOKEN},
    )

    if response.status_code != 200:
        raise APIError(
            f"Создание Device Token: HTTP {response.status_code}"
        )

    payload = response_json(response)
    data = payload.get("data")

    token = data.get("token") if isinstance(data, dict) else None

    if not token:
        raise APIError("API не вернул data.token.")

    log("Новый Device Token получен.")
    return str(token).strip()


# ============================================================
# SERVER LIST
# ============================================================

def extract_server_list(payload):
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

        page = extract_server_list(response_json(response))

        if not page:
            break

        servers.extend(page)

        if len(page) < PAGE_LIMIT:
            break

        offset += PAGE_LIMIT

        if offset > 10000:
            raise APIError("Слишком много страниц серверов.")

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
# COUNTRY
# ============================================================

def resolve_country(token, country_value):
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
        countries = data.get(
            "countries",
            data.get("items", []),
        )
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
            log(
                f"Выбрана страна: "
                f"{country.get('name', country_id)}"
            )

            return country_id

    raise APIError(f"Страна '{country_value}' не найдена.")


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
    """
    Credentials request.
    Network errors and HTTP 5xx/429 are retried
    by the common request() function.
    """

    return request(
        "POST",
        f"{API_BASE}/server/{quote(str(server_id), safe='')}/credentials",
        headers=api_headers(token),
        retries=MAX_RETRIES,
    )


def decode_handshake(response):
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

        metadata_payload = json.loads(
            decoded.decode("utf-8")
        )

    except Exception as exc:
        raise APIError(
            f"Не удалось декодировать metadata: {exc}"
        )

    return {
        "address": address,
        "uid": uid,
        "metadata": metadata_payload,
        "metadata_raw": metadata_payload,
    }


# ============================================================
# UNIVERSAL METADATA PARSER
# ============================================================

def normalize_key(key):
    return str(key).strip().lower().replace("-", "_")


def get_record_value(record, possible_keys):
    """
    Gets a field from one metadata record.
    Also supports {"key": "...", "value": ...} fields.
    """

    if not isinstance(record, dict):
        return None

    normalized = {
        normalize_key(key): value
        for key, value in record.items()
    }

    for key in possible_keys:
        key = normalize_key(key)

        if key in normalized:
            return normalized[key]

    # Support metadata represented as key/value pairs.
    pair_key = record.get("key", record.get("name"))

    if pair_key is not None:
        pair_key = normalize_key(pair_key)

        if pair_key in possible_keys:
            return record.get("value")

    return None


def scalar_value(value):
    """
    Extracts numeric/string value from wrapped metadata fields.
    """

    if isinstance(value, dict):
        for key in ("value", "id", "code", "port"):
            if key in value:
                return scalar_value(value[key])

    return value


def protocol_number(value):
    value = scalar_value(value)

    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def collect_metadata_records(value, records=None):
    """
    Recursively collects metadata records from arbitrary
    dictionaries and lists.

    Supported examples:

      {"metadata": [{"port": "3876",
                     "transport_protocol": 3,
                     "proxy_protocol": 2}]}

      {"data": {"metadata": [...] }}

      [{"key": "transport_protocol", "value": 3},
       {"key": "proxy_protocol", "value": 2},
       {"key": "port", "value": "3876"}]

    """

    if records is None:
        records = []

    if isinstance(value, dict):

        transport = get_record_value(
            value,
            ("transport_protocol", "transportprotocol"),
        )

        proxy = get_record_value(
            value,
            ("proxy_protocol", "proxyprotocol"),
        )

        if transport is not None or proxy is not None:
            records.append(value)

        for child in value.values():
            if isinstance(child, (dict, list)):
                collect_metadata_records(child, records)

    elif isinstance(value, list):

        # First, try to interpret this list as a group
        # of key/value metadata entries.
        combined = {}

        for item in value:
            if not isinstance(item, dict):
                continue

            key = item.get("key", item.get("name"))

            if key is not None and "value" in item:
                combined[normalize_key(key)] = item["value"]

        if (
            "transport_protocol" in combined
            or "transportprotocol" in combined
        ):
            records.append(combined)

        # Then inspect individual list elements.
        for item in value:
            if isinstance(item, (dict, list)):
                collect_metadata_records(item, records)

    return records


def grpc_metadata_records(metadata):
    """
    Returns only records that describe the required gRPC
    transport combination.

    transport_protocol = 3
    proxy_protocol = 2

    Both values must belong to the same metadata record.
    """

    records = collect_metadata_records(metadata)
    result = []

    for record in records:
        transport = get_record_value(
            record,
            ("transport_protocol", "transportprotocol"),
        )

        proxy = get_record_value(
            record,
            ("proxy_protocol", "proxyprotocol"),
        )

        transport = protocol_number(transport)
        proxy = protocol_number(proxy)

        if transport == 3 and proxy == 2:
            result.append(record)

    return result


def is_grpc(metadata):
    return bool(grpc_metadata_records(metadata))


def get_grpc_port(metadata):
    """
    Gets the port from the SAME record that contains:
      transport_protocol = 3
      proxy_protocol = 2

    Never takes a port from another transport.
    """

    records = grpc_metadata_records(metadata)

    for record in records:
        value = get_record_value(
            record,
            (
                "port",
                "server_port",
                "grpc_port",
                "transport_port",
                "remote_port",
            ),
        )

        value = scalar_value(value)

        if value is None:
            continue

        try:
            port = int(value)

            if 1 <= port <= 65535:
                return port

        except (TypeError, ValueError):
            continue

    return None


# ============================================================
# TOKEN PROBE
# ============================================================

def probe_token(token, servers):
    eligible = [
        server for server in servers
        if is_server_available(server)
    ][:PROBE_COUNT]

    if not eligible:
        raise TokenProbeError(
            "Нет доступных серверов для проверки токена."
        )

    log(
        f"Проверяем Device Token через credentials "
        f"на {len(eligible)} серверах..."
    )

    results = []

    for index, server in enumerate(eligible, start=1):
        server_id = server.get("id")
        server_name = server.get("name") or str(server_id)

        log(
            f"Проверка [{index}/{len(eligible)}]: "
            f"{server_name}"
        )

        try:
            response = get_credentials(token, server_id)

        except APIError as exc:
            log(f"Сетевая ошибка проверки: {exc}")
            raise TokenProbeError(
                "Сетевая ошибка при проверке токена. "
                "Автоматическая замена отменена."
            )

        status = response.status_code

        if status == 200:
            try:
                credentials = decode_handshake(response)
                metadata = credentials["metadata"]

                if not is_grpc(metadata):
                    log(
                        "HTTP 200, но подходящая gRPC metadata "
                        "не найдена."
                    )

                    debug_metadata(
                        credentials["metadata_raw"],
                        reason=(
                            "Не найдена запись с "
                            "transport_protocol=3 и proxy_protocol=2"
                        ),
                    )

                    results.append(("invalid_metadata", 200))
                    continue

                port = get_grpc_port(metadata)

                if not port:
                    log("gRPC найден, но порт не распознан.")

                    debug_metadata(
                        metadata,
                        reason="Не найден порт в gRPC metadata",
                    )

                    results.append(("invalid_metadata", 200))
                    continue

                log(
                    f"Credentials успешно получены. "
                    f"gRPC port: {port}. Токен рабочий."
                )

                return server_id, credentials

            except APIError as exc:
                log(f"HTTP 200, ошибка разбора handshake: {exc}")

                try:
                    raw = response_json(response)

                    debug_metadata(
                        raw,
                        reason="Ошибка разбора handshake",
                    )

                except Exception:
                    pass

                results.append(("invalid_handshake", 200))
                continue

        log(f"Credentials не получены: HTTP {status}")
        results.append(("http", status))

        if status == 429:
            raise TokenProbeError(
                "API вернул HTTP 429. Токен не меняем."
            )

        if status >= 500 and status != 500:
            raise TokenProbeError(
                f"API вернул HTTP {status}. Токен не меняем."
            )

        if status not in (401, 403, 500):
            raise TokenProbeError(
                f"Неожиданный HTTP {status}. Токен не меняем."
            )

    statuses = [
        status
        for kind, status in results
        if kind == "http"
    ]

    all_token_failures = (
        len(results) == len(eligible)
        and len(statuses) == len(eligible)
        and all(
            status in (401, 403, 500)
            for status in statuses
        )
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
# TOKEN MANAGEMENT
# ============================================================

def get_working_token():
    log("Читаем Device Token из Gist...")
    old_token = read_gist_file(TOKEN_FILENAME)

    if old_token:
        log("Device Token прочитан.")

        log(
            "Получаем список серверов для проверки "
            "сохранённого токена..."
        )

        try:
            old_servers = get_all_servers(old_token)

        except TokenRejected:
            log(
                "Сохранённый токен отклонён "
                "при получении списка серверов."
            )

            old_servers = None

        if old_servers is not None:
            try:
                probe_id, probe_credentials = probe_token(
                    old_token,
                    old_servers,
                )

                return (
                    old_token,
                    old_servers,
                    probe_id,
                    probe_credentials,
                )

            except TokenRejected as exc:
                log(f"Сохранённый токен не работает: {exc}")

            except TokenProbeError as exc:
                raise APIError(
                    f"Проверка старого токена прервана: {exc}"
                )

    else:
        log("Сохранённого токена нет.")

    new_token = create_device_token()

    log("Получаем список серверов с новым токеном...")
    new_servers = get_all_servers(new_token)

    try:
        probe_id, probe_credentials = probe_token(
            new_token,
            new_servers,
        )

    except Exception:
        log(
            "Новый токен не прошёл проверку. "
            "Сохранённый токен в Gist не изменён."
        )
        raise

    log("Новый токен прошёл проверку. Сохраняем в Gist...")

    update_gist_file(
        TOKEN_FILENAME,
        new_token + "\n",
    )

    log("Новый Device Token сохранён.")

    return (
        new_token,
        new_servers,
        probe_id,
        probe_credentials,
    )


# ============================================================
# VMESS
# ============================================================

def build_vmess(server, credentials):
    metadata = credentials["metadata"]

    if not is_grpc(metadata):
        debug_metadata(
            metadata,
            reason="Не найдена подходящая gRPC metadata",
        )

        raise APIError(
            "Сервер не поддерживает подходящую комбинацию gRPC."
        )

    port = get_grpc_port(metadata)

    if not port:
        debug_metadata(
            metadata,
            reason="Не найден gRPC port",
        )

        raise APIError(
            f"Не удалось определить gRPC port: "
            f"{server.get('name', server.get('id'))}"
        )

    config = {
        "v": "2",
        "ps": str(server.get("name") or "DVPN"),
        "add": credentials["address"],
        "port": str(port),
        "id": credentials["uid"],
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


def generate_vmess(
    token,
    servers,
    probe_server_id,
    probe_credentials,
):
    available = [
        server for server in servers
        if is_server_available(server)
    ]

    country_id = resolve_country(
        token,
        COUNTRY_FILTER,
    )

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
            if str(server_id) == str(probe_server_id):
                credentials = probe_credentials

                log("Используем контрольные credentials.")

            else:
                response = get_credentials(token, server_id)

                if response.status_code != 200:
                    log(
                        f"Credentials HTTP "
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

                log("VMess gRPC создан.")

        except APIError as exc:
            log(f"Ошибка сервера: {exc}")
            failed_count += 1

        except Exception as exc:
            log(f"Неожиданная ошибка: {exc}")
            failed_count += 1

    if not links:
        raise APIError(
            "Не удалось создать ни одной VMess gRPC ссылки."
        )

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
        log("Ideone пропущен: Secrets не заданы.")
        return False

    log("Обновляем Ideone...")

    url = "https://ideone.com/submitedit"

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

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": f"https://ideone.com/{IDEONE_ID}",
    }

    try:
        response = requests.post(
            url,
            cookies=cookies,
            data=data,
            headers=headers,
            timeout=60,
            allow_redirects=True,
        )

        log(f"Ideone HTTP: {response.status_code}")
        log(f"Ideone final URL: {response.url}")
        log(f"Ideone redirects: {len(response.history)}")

        if response.status_code < 200 or response.status_code >= 400:
            log("Ideone update FAILED")
            log(response.text[:1000])
            return False

        log("Ideone POST accepted.")

        # Проверяем, что сохранённый исходник совпадает с отправленным.
        verify = requests.get(
            f"https://ideone.com/{IDEONE_ID}",
            cookies=cookies,
            headers=headers,
            timeout=60,
        )

        if verify.status_code != 200:
            log(
                f"Ideone verification failed: "
                f"HTTP {verify.status_code}"
            )
            return False

        if content.strip() in verify.text:
            log("Ideone updated and verified.")
            return True

        log(
            "Ideone POST completed, but source verification "
            "was inconclusive."
        )
        log("Не подтверждаем обновление без проверки содержимого.")
        return False

    except requests.RequestException as e:
        log(f"Ideone request error: {e}")
        return False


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
        key for key, value in required.items()
        if not value
    ]

    if missing:
        raise APIError(
            "Не заданы GitHub Secrets: "
            + ", ".join(missing)
        )


def main():
    log("DVPN VMess gRPC updater started")
    log(utc_now())
    log("=" * 60)

    validate_environment()

    (
        token,
        servers,
        probe_server_id,
        probe_credentials,
    ) = get_working_token()

    content = generate_vmess(
        token,
        servers,
        probe_server_id,
        probe_credentials,
    )

    update_ideone(content)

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
