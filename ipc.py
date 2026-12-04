"""Localhost JSON IPC between the persistent Tray Daemon and the interactive cmd UI."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
from pathlib import Path
from typing import Any, Awaitable, Callable

STATE_FILENAME = "spy_telegram.daemon.json"

def read_daemon_state(base_dir: Path) -> dict[str, Any] | None:
    path = base_dir / STATE_FILENAME
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None

def write_daemon_state(base_dir: Path, port: int, token: str) -> None:
    path = base_dir / STATE_FILENAME
    payload = {"port": port, "token": token, "pid": os.getpid()}
    path.write_text(json.dumps(payload), encoding="utf-8")

def clear_daemon_state(base_dir: Path) -> None:
    path = base_dir / STATE_FILENAME
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("pid") == os.getpid():
                path.unlink(missing_ok=True)
    except Exception:
        pass

class DaemonIPCServer:
    """Line-delimited JSON TCP server bound strictly to 127.0.0.1."""

    def __init__(
        self,
        base_dir: Path,
        handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    ) -> None:
        self.base_dir = base_dir
        self.handler = handler
        self.token = secrets.token_hex(16)
        self.server: asyncio.AbstractServer | None = None
        self.port: int = 0

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._handle_client, "127.0.0.1", 0)
        sock = self.server.sockets[0]
        self.port = int(sock.getsockname()[1])
        write_daemon_state(self.base_dir, self.port, self.token)
        return self.port

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            try:
                await self.server.wait_closed()
            except Exception:
                pass
            self.server = None
        clear_daemon_state(self.base_dir)

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            raw_line = await asyncio.wait_for(reader.readline(), timeout=30.0)
            if not raw_line:
                return
            req = json.loads(raw_line.decode("utf-8"))
            if req.get("token") != self.token:
                resp = {"ok": False, "error": "Unauthorized"}
            else:
                try:
                    resp = await self.handler(req)
                except Exception as exc:
                    resp = {"ok": False, "error": str(exc)}
            writer.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

class DaemonIPCClient:
    """Client used by the cmd UI to talk to the running Tray Daemon."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir

    async def call(
        self,
        cmd: str,
        timeout: float = 25.0,
        **kwargs: Any,
    ) -> dict[str, Any] | None:
        state = read_daemon_state(self.base_dir)
        if not state:
            return None
        port = state.get("port")
        token = state.get("token")
        if not port or not token:
            return None

        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", int(port)),
                timeout=3.0,
            )
            try:
                payload = {"token": token, "cmd": cmd, **kwargs}
                writer.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
                await writer.drain()
                raw_resp = await asyncio.wait_for(reader.readline(), timeout=timeout)
                if not raw_resp:
                    return None
                return json.loads(raw_resp.decode("utf-8"))
            finally:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
        except Exception:
            return None

    async def is_alive(self) -> bool:
        for _ in range(2):
            resp = await self.call("ping", timeout=3.0)
            if resp and resp.get("ok"):
                return True
            await asyncio.sleep(0.15)
        return False
