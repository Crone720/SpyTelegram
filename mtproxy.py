"""MTProxy support for Pyrofork (normal, dd random-padding, and ee fake-TLS)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import struct
import time
from dataclasses import dataclass
from typing import Any, Optional, Tuple
from urllib.parse import parse_qs, urlparse

log = logging.getLogger(__name__)

@dataclass(frozen=True)
class MTProxySecret:
    mode: str
    key: bytes
    domain: bytes = b""
    raw_hex: str = ""

def parse_mtproxy_link(raw: str) -> tuple[str, int, str] | None:
    """Parse tg://proxy?server=...&port=...&secret=... or https://t.me/proxy?... link."""
    text = raw.strip()
    if not (
        text.startswith("tg://proxy")
        or text.startswith("https://t.me/proxy")
        or text.startswith("http://t.me/proxy")
    ):
        return None

    parsed = urlparse(text)
    qs = parse_qs(parsed.query)
    server = (qs.get("server") or [""])[0].strip()
    port_str = (qs.get("port") or [""])[0].strip()
    secret = (qs.get("secret") or [""])[0].strip()

    if not server or not port_str.isdigit() or not secret:
        return None
    return server, int(port_str), secret

def parse_mtproxy_secret(secret_str: str) -> MTProxySecret:
    """Decode an MTProxy secret from hex or base64/base64url into MTProxySecret."""
    cleaned = secret_str.strip()
    if not cleaned:
        raise ValueError("Пустой секрет MTProxy.")

    raw_bytes: bytes | None = None
    try:
        if len(cleaned) % 2 == 0:
            raw_bytes = bytes.fromhex(cleaned)
    except ValueError:
        raw_bytes = None

    if raw_bytes is None:
        padded = cleaned.replace("-", "+").replace("_", "/")
        padded += "=" * (-len(padded) % 4)
        try:
            raw_bytes = base64.b64decode(padded, validate=True)
        except Exception as exc:
            raise ValueError(f"Некорректный формат секрета MTProxy: {exc}") from exc

    if len(raw_bytes) == 16:
        return MTProxySecret(mode="normal", key=raw_bytes, raw_hex=raw_bytes.hex())

    if len(raw_bytes) == 17 and raw_bytes[0] == 0xDD:
        return MTProxySecret(mode="dd", key=raw_bytes[1:17], raw_hex=raw_bytes.hex())

    if len(raw_bytes) >= 18 and raw_bytes[0] == 0xEE:
        return MTProxySecret(
            mode="ee",
            key=raw_bytes[1:17],
            domain=raw_bytes[17:],
            raw_hex=raw_bytes.hex(),
        )

    raise ValueError(
        "Секрет MTProxy должен быть 16 байт (обычный), 17 байт (dd...) или >=18 байт (ee...)."
    )

def build_fake_tls_client_hello(secret: MTProxySecret) -> tuple[bytes, bytes]:
    """Build a Telegram fake-TLS 1.3 ClientHello packet and return (packet, client_random)."""
    domain = secret.domain or b"www.google.com"
    session_id = os.urandom(32)
    key_share = os.urandom(32)

    sni_entry = b"\x00" + struct.pack("!H", len(domain)) + domain
    sni_list = struct.pack("!H", len(sni_entry)) + sni_entry
    ext_sni = b"\x00\x00" + struct.pack("!H", len(sni_list)) + sni_list

    ext_versions = b"\x00\x2b\x00\x05\x04\x03\x04\x03\x03"

    ks_entry = b"\x00\x1d" + struct.pack("!H", len(key_share)) + key_share
    ks_list = struct.pack("!H", len(ks_entry)) + ks_entry
    ext_key_share = b"\x00\x33" + struct.pack("!H", len(ks_list)) + ks_list

    ext_groups = b"\x00\x0a\x00\x04\x00\x02\x00\x1d"
    ext_sig = b"\x00\x0d\x00\x08\x00\x06\x04\x03\x08\x04\x04\x01"
    ext_alpn = b"\x00\x10\x00\x0e\x00\x0c\x02h2\x08http/1.1"

    extensions_body = ext_sni + ext_groups + ext_sig + ext_alpn + ext_versions + ext_key_share
    base_len = 2 + 32 + 1 + len(session_id) + 2 + 6 + 1 + 1 + 2 + len(extensions_body)
    if base_len < 508:
        pad_len = max(0, 508 - base_len - 4)
        extensions_body += b"\x00\x15" + struct.pack("!H", pad_len) + (b"\x00" * pad_len)

    extensions = struct.pack("!H", len(extensions_body)) + extensions_body

    cipher_suites = b"\x00\x06\x13\x01\x13\x02\x13\x03"
    compression = b"\x01\x00"

    zero_random = b"\x00" * 32
    client_hello_body = (
        b"\x03\x03"
        + zero_random
        + bytes([len(session_id)])
        + session_id
        + cipher_suites
        + compression
        + extensions
    )

    handshake = b"\x01" + len(client_hello_body).to_bytes(3, "big") + client_hello_body
    record = b"\x16\x03\x01" + struct.pack("!H", len(handshake)) + handshake

    digest = bytearray(hmac.new(secret.key, record, hashlib.sha256).digest())
    ts = int(time.time())
    ts_bytes = struct.pack("<I", ts)
    for i in range(4):
        digest[28 + i] ^= ts_bytes[i]

    client_random = bytes(digest)
    final_record = record[:11] + client_random + record[11 + 32 :]
    return final_record, client_random

_ACTIVE_MTPROXY: dict[str, Any] | None = None
_ORIG_CONNECTION_INIT: Any = None

def _build_mtproxy_transport_class(
    host: str,
    port: int,
    secret: MTProxySecret,
    dc_id: int,
    test_mode: bool = False,
    media: bool = False,
) -> type:
    """Create a Pyrofork-compatible TCP transport class routed through MTProxy."""
    import pyrogram
    from pyrogram.connection.transport.tcp.tcp import TCP
    from pyrogram.crypto import aes

    class TCPMTProxy(TCP):
        RESERVED = (b"HEAD", b"POST", b"GET ", b"OPTI", b"\xee" * 4)

        def __init__(self, ipv6: bool, proxy: Any) -> None:
            super().__init__(ipv6=False, proxy=None)
            self.encrypt = None
            self.decrypt = None
            self._tls_mode = secret.mode == "ee"
            self._tls_buf = bytearray()

        async def _raw_send(self, data: bytes) -> None:
            if not self._tls_mode:
                await super().send(data)
                return
            offset = 0
            while offset < len(data):
                chunk = data[offset : offset + 16384]
                record = b"\x17\x03\x03" + struct.pack("!H", len(chunk)) + chunk
                await super().send(record)
                offset += len(chunk)

        async def _raw_recv(self, length: int) -> Optional[bytes]:
            if not self._tls_mode:
                return await super().recv(length)

            while len(self._tls_buf) < length:
                header = await super().recv(5)
                if header is None or len(header) < 5:
                    return None
                rec_type = header[0]
                rec_len = struct.unpack("!H", header[3:5])[0]
                payload = await super().recv(rec_len)
                if payload is None:
                    return None
                if rec_type == 0x17:
                    self._tls_buf.extend(payload)

            out = bytes(self._tls_buf[:length])
            del self._tls_buf[:length]
            return out

        async def _fake_tls_handshake(self) -> None:
            hello, _ = build_fake_tls_client_hello(secret)
            await super().send(hello)
            for _ in range(3):
                header = await super().recv(5)
                if header is None or len(header) < 5:
                    raise OSError("MTProxy fake-TLS handshake failed (EOF)")
                rec_len = struct.unpack("!H", header[3:5])[0]
                body = await super().recv(rec_len)
                if body is None:
                    raise OSError("MTProxy fake-TLS handshake truncated")
                if header[0] == 0x17:
                    break
            await super().send(b"\x14\x03\x03\x00\x01\x01")

        async def connect(self, address: Tuple[str, int]) -> None:
            await super().connect((host, port))

            if self._tls_mode:
                await self._fake_tls_handshake()

            use_padded = secret.mode in ("dd", "ee")
            proto_tag = b"\xdd\xdd\xdd\xdd" if use_padded else b"\xef\xef\xef\xef"

            while True:
                nonce = bytearray(os.urandom(64))
                if (
                    bytes([nonce[0]]) != b"\xef"
                    and nonce[:4] not in self.RESERVED
                    and nonce[4:8] != b"\x00" * 4
                ):
                    nonce[56:60] = proto_tag
                    effective_dc = dc_id
                    if test_mode:
                        effective_dc += 10000
                    if media:
                        effective_dc = -effective_dc
                    nonce[60:62] = struct.pack("<h", effective_dc)
                    break

            temp = bytearray(nonce[55:7:-1])

            enc_key = hashlib.sha256(bytes(nonce[8:40]) + secret.key).digest()
            enc_iv = bytearray(nonce[40:56])
            dec_key = hashlib.sha256(bytes(temp[0:32]) + secret.key).digest()
            dec_iv = bytearray(temp[32:48])

            self.encrypt = (enc_key, enc_iv, bytearray(1))
            self.decrypt = (dec_key, dec_iv, bytearray(1))

            nonce[56:64] = aes.ctr256_encrypt(nonce, *self.encrypt)[56:64]
            await self._raw_send(bytes(nonce))

        async def send(self, data: bytes, *args) -> None:
            if secret.mode in ("dd", "ee"):
                pad_len = int.from_bytes(os.urandom(1), "little") % 16
                framed = struct.pack("<I", len(data) + pad_len) + data + os.urandom(pad_len)
            else:
                length = len(data) // 4
                prefix = (
                    bytes([length])
                    if length <= 126
                    else b"\x7f" + length.to_bytes(3, "little")
                )
                framed = prefix + data

            payload = await self.loop.run_in_executor(
                pyrogram.crypto_executor, aes.ctr256_encrypt, framed, *self.encrypt
            )
            await self._raw_send(payload)

        async def recv(self, length: int = 0) -> Optional[bytes]:
            if secret.mode in ("dd", "ee"):
                len_bytes = await self._raw_recv(4)
                if len_bytes is None:
                    return None
                len_bytes = aes.ctr256_decrypt(len_bytes, *self.decrypt)
                pkt_len = struct.unpack("<I", len_bytes)[0]
                raw = await self._raw_recv(pkt_len)
                if raw is None:
                    return None
                decrypted = await self.loop.run_in_executor(
                    pyrogram.crypto_executor, aes.ctr256_decrypt, raw, *self.decrypt
                )
                if len(decrypted) < 20:
                    return decrypted[:4]
                if decrypted[:8] == b"\x00" * 8:
                    msg_len = struct.unpack("<I", decrypted[16:20])[0]
                    return decrypted[: 20 + msg_len]
                pad = (len(decrypted) - 24) % 16
                return decrypted[:-pad] if pad else decrypted

            first = await self._raw_recv(1)
            if first is None:
                return None
            first = aes.ctr256_decrypt(first, *self.decrypt)
            if first == b"\x7f":
                ext_len = await self._raw_recv(3)
                if ext_len is None:
                    return None
                ext_len = aes.ctr256_decrypt(ext_len, *self.decrypt)
                words = int.from_bytes(ext_len, "little")
            else:
                words = int.from_bytes(first, "little")

            data = await self._raw_recv(words * 4)
            if data is None:
                return None
            return await self.loop.run_in_executor(
                pyrogram.crypto_executor, aes.ctr256_decrypt, data, *self.decrypt
            )

    return TCPMTProxy

def configure_mtproxy(host: str | None, port: int | None, secret_str: str | None) -> None:
    """Install or remove the Pyrofork Connection MTProxy hook."""
    global _ACTIVE_MTPROXY, _ORIG_CONNECTION_INIT

    from pyrogram.connection.connection import Connection

    if not host or not port or not secret_str:
        _ACTIVE_MTPROXY = None
        if _ORIG_CONNECTION_INIT is not None:
            Connection.__init__ = _ORIG_CONNECTION_INIT
            _ORIG_CONNECTION_INIT = None
        return

    parsed_secret = parse_mtproxy_secret(secret_str)
    _ACTIVE_MTPROXY = {"host": host, "port": port, "secret": parsed_secret}

    if _ORIG_CONNECTION_INIT is None:
        _ORIG_CONNECTION_INIT = Connection.__init__

        def _patched_init(
            self: Any,
            dc_id: int,
            test_mode: bool,
            ipv6: bool,
            alt_port: bool,
            proxy: dict,
            media: bool = False,
            protocol_factory: Any = None,
        ) -> None:
            cfg = _ACTIVE_MTPROXY
            if cfg is not None:
                mt_factory = _build_mtproxy_transport_class(
                    host=cfg["host"],
                    port=cfg["port"],
                    secret=cfg["secret"],
                    dc_id=dc_id,
                    test_mode=test_mode,
                    media=media,
                )
                _ORIG_CONNECTION_INIT(
                    self,
                    dc_id=dc_id,
                    test_mode=test_mode,
                    ipv6=False,
                    alt_port=alt_port,
                    proxy=None,
                    media=media,
                    protocol_factory=mt_factory,
                )
            else:
                kwargs = {
                    "dc_id": dc_id,
                    "test_mode": test_mode,
                    "ipv6": ipv6,
                    "alt_port": alt_port,
                    "proxy": proxy,
                    "media": media,
                }
                if protocol_factory is not None:
                    kwargs["protocol_factory"] = protocol_factory
                _ORIG_CONNECTION_INIT(self, **kwargs)

        Connection.__init__ = _patched_init
