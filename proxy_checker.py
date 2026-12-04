"""Async proxy connectivity checker for HTTP, SOCKS5, and MTProxy."""

from __future__ import annotations

import asyncio
import base64
import socket
import struct
import time

from mtproxy import build_fake_tls_client_hello, parse_mtproxy_secret

TELEGRAM_TEST_HOST = "149.154.167.51"
TELEGRAM_TEST_PORT = 443

async def _check_socks5(
    host: str,
    port: int,
    username: str,
    password: str,
    timeout: float,
) -> tuple[bool, str, float | None]:
    start = time.perf_counter()
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
    try:
        if username:
            writer.write(b"\x05\x02\x00\x02")
        else:
            writer.write(b"\x05\x01\x00")
        await writer.drain()

        resp = await asyncio.wait_for(reader.readexactly(2), timeout=timeout)
        if resp[0] != 0x05:
            return False, "Сервер не отвечает по протоколу SOCKS5.", None

        method = resp[1]
        if method == 0xFF:
            return False, "SOCKS5 отклонил метод авторизации.", None

        if method == 0x02:
            u_bytes = username.encode("utf-8")
            p_bytes = password.encode("utf-8")
            writer.write(
                b"\x01" + bytes([len(u_bytes)]) + u_bytes + bytes([len(p_bytes)]) + p_bytes
            )
            await writer.drain()
            auth_resp = await asyncio.wait_for(reader.readexactly(2), timeout=timeout)
            if auth_resp[1] != 0x00:
                return False, "Неверный логин или пароль SOCKS5.", None

        ip_bytes = socket.inet_aton(TELEGRAM_TEST_HOST)
        req = b"\x05\x01\x00\x01" + ip_bytes + struct.pack("!H", TELEGRAM_TEST_PORT)
        writer.write(req)
        await writer.drain()

        conn_resp = await asyncio.wait_for(reader.readexactly(4), timeout=timeout)
        if conn_resp[1] != 0x00:
            return False, f"SOCKS5 не смог подключиться к Telegram (код {conn_resp[1]}).", None

        latency_ms = (time.perf_counter() - start) * 1000
        return True, f"SOCKS5 работает (доступ к Telegram OK, {latency_ms:.0f} мс).", latency_ms
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass

async def _check_http(
    host: str,
    port: int,
    username: str,
    password: str,
    timeout: float,
) -> tuple[bool, str, float | None]:
    start = time.perf_counter()
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
    try:
        headers = [
            f"CONNECT {TELEGRAM_TEST_HOST}:{TELEGRAM_TEST_PORT} HTTP/1.1",
            f"Host: {TELEGRAM_TEST_HOST}:{TELEGRAM_TEST_PORT}",
        ]
        if username:
            creds = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
            headers.append(f"Proxy-Authorization: Basic {creds}")
        payload = ("\r\n".join(headers) + "\r\n\r\n").encode("ascii")
        writer.write(payload)
        await writer.drain()

        status_line = await asyncio.wait_for(reader.readline(), timeout=timeout)
        decoded = status_line.decode("ascii", errors="replace").strip()
        if " 200" not in decoded:
            return False, f"HTTP-прокси отклонил CONNECT: {decoded or 'пустой ответ'}", None

        latency_ms = (time.perf_counter() - start) * 1000
        return True, f"HTTP-прокси работает (доступ к Telegram OK, {latency_ms:.0f} мс).", latency_ms
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass

async def _check_mtproxy(
    host: str,
    port: int,
    secret_str: str,
    timeout: float,
) -> tuple[bool, str, float | None]:
    try:
        secret = parse_mtproxy_secret(secret_str)
    except ValueError as exc:
        return False, str(exc), None

    start = time.perf_counter()
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
    try:
        if secret.mode == "ee":
            hello, _ = build_fake_tls_client_hello(secret)
            writer.write(hello)
            await writer.drain()
            header = await asyncio.wait_for(reader.readexactly(5), timeout=timeout)
            if header[0] != 0x16:
                return False, "MTProxy не вернул TLS ServerHello (проверьте секрет).", None
            latency_ms = (time.perf_counter() - start) * 1000
            return (
                True,
                f"MTProxy (fake-TLS) работает ({latency_ms:.0f} мс).",
                latency_ms,
            )

        latency_ms = (time.perf_counter() - start) * 1000
        mode_label = "dd-padding" if secret.mode == "dd" else "standard"
        return (
            True,
            f"MTProxy ({mode_label}) доступен ({latency_ms:.0f} мс).",
            latency_ms,
        )
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass

async def check_proxy(
    scheme: str,
    host: str,
    port: int,
    username: str = "",
    password: str = "",
    secret: str = "",
    timeout: float = 6.0,
) -> tuple[bool, str, float | None]:
    """Verify that a proxy (socks5, http, or mtproto) is reachable and functional."""
    scheme_low = scheme.strip().lower()
    try:
        if scheme_low == "socks5":
            return await _check_socks5(host, port, username, password, timeout)
        if scheme_low == "http":
            return await _check_http(host, port, username, password, timeout)
        if scheme_low == "mtproto":
            return await _check_mtproxy(host, port, secret, timeout)
        return False, f"Неизвестный тип прокси: {scheme}", None
    except asyncio.TimeoutError:
        return False, f"Таймаут подключения к прокси ({timeout:.0f} сек).", None
    except OSError as exc:
        return False, f"Ошибка подключения к прокси: {exc}", None
    except Exception as exc:
        return False, f"Ошибка проверки прокси: {exc}", None
