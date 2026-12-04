"""Async SQLite database layer for SpyTelegram."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import aiosqlite

DEFAULT_SETTINGS: dict[str, str] = {
    "api_id": "",
    "api_hash": "",
    "log_limit": "15",
    "notifications_enabled": "0",
    "notification_sound": "1",
    "proxy_enabled": "0",
    "proxy_scheme": "socks5",
    "proxy_host": "",
    "proxy_port": "",
    "proxy_username": "",
    "proxy_password": "",
    "proxy_secret": "",
    "check_interval": "30",
    "event_online": "1",
    "event_new_gifts": "1",
    "event_hidden_gifts": "1",
    "event_new_story": "1",
    "event_avatar_change": "1",
    "event_bio_change": "1",
}

ONLINE_STATUS_CODES = (
    "online",
    "offline",
    "recently",
    "last_week",
    "last_month",
    "long_ago",
    "unknown",
)

class Database:
    """Manages SQLite persistence via aiosqlite."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    async def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path, timeout=15.0) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=15000")
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS targets (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    display_name TEXT,
                    active INTEGER NOT NULL DEFAULT 1,
                    is_permanent INTEGER NOT NULL DEFAULT 0,
                    added_at TEXT NOT NULL,
                    last_used_at TEXT NOT NULL
                )
                """
            )
            async with db.execute("PRAGMA table_info(targets)") as cursor:
                cols = {row[1] async for row in cursor}
            if "is_permanent" not in cols:
                await db.execute(
                    "ALTER TABLE targets ADD COLUMN is_permanent INTEGER NOT NULL DEFAULT 0"
                )
            if "last_used_at" not in cols:
                await db.execute(
                    "ALTER TABLE targets ADD COLUMN last_used_at TEXT NOT NULL DEFAULT ''"
                )
                await db.execute(
                    "UPDATE targets SET last_used_at = added_at WHERE last_used_at = ''"
                )

            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS status_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    display_name TEXT,
                    status_code TEXT NOT NULL,
                    status_text TEXT NOT NULL,
                    is_online INTEGER NOT NULL,
                    check_date TEXT NOT NULL,
                    check_time TEXT NOT NULL,
                    last_online_ts TEXT
                )
                """
            )
            await db.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_status_logs_user_id
                ON status_logs (user_id, id DESC)
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS target_snapshots (
                    user_id INTEGER PRIMARY KEY,
                    bio TEXT,
                    photo_id TEXT,
                    story_ids_json TEXT NOT NULL DEFAULT '[]',
                    visible_gift_ids_json TEXT NOT NULL DEFAULT '[]',
                    updated_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS saved_proxies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL DEFAULT '',
                    scheme TEXT NOT NULL,
                    host TEXT NOT NULL,
                    port INTEGER NOT NULL,
                    username TEXT NOT NULL DEFAULT '',
                    password TEXT NOT NULL DEFAULT '',
                    secret TEXT NOT NULL DEFAULT '',
                    added_at TEXT NOT NULL,
                    UNIQUE(scheme, host, port, secret, username)
                )
                """
            )
            for key, value in DEFAULT_SETTINGS.items():
                await db.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (key, value),
                )
            async with db.execute("SELECT COUNT(*) FROM saved_proxies") as cur:
                count_row = await cur.fetchone()
                proxy_count = count_row[0] if count_row else 0
            if proxy_count == 0:
                cfg: dict[str, str] = {}
                async with db.execute(
                    "SELECT key, value FROM settings WHERE key LIKE 'proxy_%'"
                ) as cur:
                    async for k, v in cur:
                        cfg[k] = v
                if cfg.get("proxy_host", "").strip() and cfg.get("proxy_port", "").strip().isdigit():
                    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    await db.execute(
                        """
                        INSERT OR IGNORE INTO saved_proxies (
                            name, scheme, host, port, username, password, secret, added_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "",
                            cfg.get("proxy_scheme", "socks5").strip().lower(),
                            cfg["proxy_host"].strip(),
                            int(cfg["proxy_port"].strip()),
                            cfg.get("proxy_username", "").strip(),
                            cfg.get("proxy_password", "").strip(),
                            cfg.get("proxy_secret", "").strip(),
                            now_iso,
                        ),
                    )
            await db.commit()

    async def get_setting(self, key: str, default: str = "") -> str:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ) as cursor:
                row = await cursor.fetchone()
                return row[0] if row is not None else default

    async def set_setting(self, key: str, value: Any) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, str(value)),
            )
            await db.commit()

    async def get_all_settings(self) -> dict[str, str]:
        result = dict(DEFAULT_SETTINGS)
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("SELECT key, value FROM settings") as cursor:
                async for key, value in cursor:
                    result[key] = value
        return result

    async def upsert_target(
        self,
        user_id: int,
        username: str | None,
        display_name: str,
        active: bool = True,
        is_permanent: bool | None = None,
    ) -> None:
        now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        async with aiosqlite.connect(self.db_path) as db:
            if is_permanent is None:
                await db.execute(
                    """
                    INSERT INTO targets (
                        user_id, username, display_name, active, is_permanent, added_at, last_used_at
                    )
                    VALUES (?, ?, ?, ?, 0, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        username = excluded.username,
                        display_name = excluded.display_name,
                        active = excluded.active,
                        last_used_at = excluded.last_used_at
                    """,
                    (user_id, username or "", display_name, int(active), now_iso, now_iso),
                )
            else:
                await db.execute(
                    """
                    INSERT INTO targets (
                        user_id, username, display_name, active, is_permanent, added_at, last_used_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        username = excluded.username,
                        display_name = excluded.display_name,
                        active = excluded.active,
                        is_permanent = excluded.is_permanent,
                        last_used_at = excluded.last_used_at
                    """,
                    (
                        user_id,
                        username or "",
                        display_name,
                        int(active),
                        int(is_permanent),
                        now_iso,
                        now_iso,
                    ),
                )
            await db.commit()

    async def set_target_permanent(self, user_id: int, is_permanent: bool) -> None:
        now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE targets SET is_permanent = ?, last_used_at = ? WHERE user_id = ?",
                (int(is_permanent), now_iso, user_id),
            )
            await db.commit()

    async def get_target(self, user_id: int) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM targets WHERE user_id = ?", (user_id,)
            ) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def get_targets(self, only_active: bool = False) -> list[dict[str, Any]]:
        query = (
            "SELECT user_id, username, display_name, active, is_permanent, added_at, last_used_at "
            "FROM targets"
        )
        if only_active:
            query += " WHERE active = 1"
        query += " ORDER BY last_used_at DESC, added_at DESC"

        rows: list[dict[str, Any]] = []
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(query) as cursor:
                async for row in cursor:
                    rows.append(dict(row))
        return rows

    async def get_permanent_targets(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT user_id, username, display_name, active, is_permanent, added_at, last_used_at
                FROM targets
                WHERE is_permanent = 1
                ORDER BY last_used_at DESC, added_at DESC
                """
            ) as cursor:
                async for row in cursor:
                    rows.append(dict(row))
        return rows

    async def get_recent_targets(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT user_id, username, display_name, active, is_permanent, added_at, last_used_at
                FROM targets
                ORDER BY last_used_at DESC, added_at DESC
                """
            ) as cursor:
                async for row in cursor:
                    rows.append(dict(row))
        return rows

    async def add_log(
        self,
        user_id: int,
        username: str | None,
        display_name: str,
        status_code: str,
        status_text: str,
        is_online: bool,
        check_dt: datetime | None = None,
        last_online_ts: str | None = None,
    ) -> dict[str, Any]:
        now = check_dt or datetime.now()
        check_date = now.strftime("%Y-%m-%d")
        check_time = now.strftime("%H:%M:%S")

        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """
                INSERT INTO status_logs (
                    user_id, username, display_name,
                    status_code, status_text, is_online,
                    check_date, check_time, last_online_ts
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    username or "",
                    display_name,
                    status_code,
                    status_text,
                    int(is_online),
                    check_date,
                    check_time,
                    last_online_ts,
                ),
            )
            log_id = cursor.lastrowid
            await db.commit()

        return {
            "id": log_id,
            "user_id": user_id,
            "username": username or "",
            "display_name": display_name,
            "status_code": status_code,
            "status_text": status_text,
            "is_online": int(is_online),
            "check_date": check_date,
            "check_time": check_time,
            "last_online_ts": last_online_ts,
        }

    async def get_last_log(self, user_id: int) -> dict[str, Any] | None:
        """Return the latest online-status log for deduplicating online notifications."""
        placeholders = ",".join("?" for _ in ONLINE_STATUS_CODES)
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""
                SELECT * FROM status_logs
                WHERE user_id = ? AND status_code IN ({placeholders})
                ORDER BY id DESC
                LIMIT 1
                """,
                (user_id, *ONLINE_STATUS_CODES),
            ) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def get_logs(
        self,
        limit: int | None = 15,
        user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            use_limit = limit is not None and limit > 0
            if user_id is not None and use_limit:
                query = """
                    SELECT * FROM status_logs
                    WHERE user_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                """
                params: tuple[Any, ...] = (user_id, limit)
            elif user_id is not None:
                query = """
                    SELECT * FROM status_logs
                    WHERE user_id = ?
                    ORDER BY id DESC
                """
                params = (user_id,)
            elif use_limit:
                query = """
                    SELECT * FROM status_logs
                    ORDER BY id DESC
                    LIMIT ?
                """
                params = (limit,)
            else:
                query = """
                    SELECT * FROM status_logs
                    ORDER BY id DESC
                """
                params = ()

            rows: list[dict[str, Any]] = []
            async with db.execute(query, params) as cursor:
                async for row in cursor:
                    rows.append(dict(row))
        return rows

    async def get_snapshot(self, user_id: int) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM target_snapshots WHERE user_id = ?", (user_id,)
            ) as cursor:
                row = await cursor.fetchone()
                if not row:
                    return None
                data = dict(row)
                data["story_ids"] = json.loads(data.get("story_ids_json") or "[]")
                data["visible_gift_ids"] = json.loads(
                    data.get("visible_gift_ids_json") or "[]"
                )
                return data

    async def save_snapshot(
        self,
        user_id: int,
        bio: str | None,
        photo_id: str | None,
        story_ids: list[int],
        visible_gift_ids: list[str],
    ) -> None:
        now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO target_snapshots (
                    user_id, bio, photo_id, story_ids_json, visible_gift_ids_json, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    bio = excluded.bio,
                    photo_id = excluded.photo_id,
                    story_ids_json = excluded.story_ids_json,
                    visible_gift_ids_json = excluded.visible_gift_ids_json,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    bio,
                    photo_id,
                    json.dumps(sorted(set(story_ids))),
                    json.dumps(sorted(set(visible_gift_ids))),
                    now_iso,
                ),
            )
            await db.commit()

    async def save_proxy(
        self,
        scheme: str,
        host: str,
        port: int,
        username: str = "",
        password: str = "",
        secret: str = "",
        name: str = "",
    ) -> int:
        now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        scheme_low = scheme.strip().lower()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO saved_proxies (
                    name, scheme, host, port, username, password, secret, added_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(scheme, host, port, secret, username) DO UPDATE SET
                    name = CASE WHEN excluded.name != '' THEN excluded.name ELSE saved_proxies.name END,
                    password = excluded.password
                """,
                (
                    name.strip(),
                    scheme_low,
                    host.strip(),
                    int(port),
                    username.strip(),
                    password.strip(),
                    secret.strip(),
                    now_iso,
                ),
            )
            await db.commit()
            async with db.execute(
                """
                SELECT id FROM saved_proxies
                WHERE scheme = ? AND host = ? AND port = ? AND secret = ? AND username = ?
                """,
                (scheme_low, host.strip(), int(port), secret.strip(), username.strip()),
            ) as cur:
                row = await cur.fetchone()
                return int(row[0]) if row else 0

    async def get_saved_proxies(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM saved_proxies ORDER BY id DESC"
            ) as cursor:
                async for row in cursor:
                    rows.append(dict(row))
        return rows

    async def delete_saved_proxy(self, proxy_id: int) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM saved_proxies WHERE id = ?", (proxy_id,))
            await db.commit()

    async def activate_saved_proxy(self, proxy_id: int) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM saved_proxies WHERE id = ?", (proxy_id,)
            ) as cur:
                row = await cur.fetchone()
                if not row:
                    return None
                proxy = dict(row)

            updates = {
                "proxy_scheme": proxy["scheme"],
                "proxy_host": proxy["host"],
                "proxy_port": str(proxy["port"]),
                "proxy_username": proxy["username"],
                "proxy_password": proxy["password"],
                "proxy_secret": proxy["secret"],
                "proxy_enabled": "1",
            }
            for k, v in updates.items():
                await db.execute(
                    """
                    INSERT INTO settings (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (k, v),
                )
            await db.commit()
            return proxy
