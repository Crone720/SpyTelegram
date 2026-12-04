"""Pyrogram client management, event diffing, and background/foreground tracking."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

from rich.console import Console

from database import Database
from mtproxy import configure_mtproxy
from notifier import send_windows_notification
from status_formatter import format_user_status, should_notify_online

def _ensure_event_loop() -> None:
    """Ensure a current event loop exists (needed by Pyrogram on Python 3.12+)."""
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())

def parse_target_input(raw: str) -> int | str:
    """Normalize @username, t.me link, or numeric user ID."""
    value = raw.strip()
    if value.startswith("https://t.me/"):
        value = value.removeprefix("https://t.me/").strip("/")
    elif value.startswith("http://t.me/"):
        value = value.removeprefix("http://t.me/").strip("/")
    elif value.startswith("t.me/"):
        value = value.removeprefix("t.me/").strip("/")

    if value.startswith("@"):
        return value[1:]

    if value.lstrip("-").isdigit():
        return int(value)

    return value

def build_proxy_config(settings: dict[str, str]) -> dict[str, Any] | None:
    """Build Pyrogram proxy dict for HTTP/SOCKS5, or None if disabled or MTProxy."""
    if settings.get("proxy_enabled") != "1":
        return None

    scheme = settings.get("proxy_scheme", "socks5").strip().lower()
    if scheme == "mtproto":
        return None

    host = settings.get("proxy_host", "").strip()
    port_raw = settings.get("proxy_port", "").strip()

    if not host or not port_raw.isdigit():
        return None
    if scheme not in ("http", "socks5"):
        scheme = "socks5"

    proxy: dict[str, Any] = {
        "scheme": scheme,
        "hostname": host,
        "port": int(port_raw),
    }
    username = settings.get("proxy_username", "").strip()
    password = settings.get("proxy_password", "").strip()
    if username:
        proxy["username"] = username
    if password:
        proxy["password"] = password
    return proxy

def build_display_name(user: Any) -> str:
    parts = [getattr(user, "first_name", None) or "", getattr(user, "last_name", None) or ""]
    full = " ".join(p for p in parts if p).strip()
    if full:
        return full
    username = getattr(user, "username", None)
    return f"@{username}" if username else f"ID:{getattr(user, 'id', 'unknown')}"

def create_pyrogram_client(
    settings: dict[str, str],
    session_dir: Path,
    session_name: str = "spy_telegram",
) -> Any:
    """Create a configured Pyrofork/Pyrogram Client instance (with HTTP/SOCKS5/MTProxy)."""
    api_id_raw = settings.get("api_id", "").strip()
    api_hash = settings.get("api_hash", "").strip()

    if not api_id_raw.isdigit() or not api_hash:
        raise ValueError(
            "Не указаны корректные api_id и api_hash. Настройте их в разделе [3] Настройки."
        )

    _ensure_event_loop()
    from pyrogram import Client

    if (
        settings.get("proxy_enabled") == "1"
        and settings.get("proxy_scheme", "").strip().lower() == "mtproto"
        and settings.get("proxy_host", "").strip()
        and settings.get("proxy_port", "").strip().isdigit()
        and settings.get("proxy_secret", "").strip()
    ):
        configure_mtproxy(
            host=settings["proxy_host"].strip(),
            port=int(settings["proxy_port"].strip()),
            secret_str=settings["proxy_secret"].strip(),
        )
    else:
        configure_mtproxy(None, None, None)

    proxy = build_proxy_config(settings)
    session_dir.mkdir(parents=True, exist_ok=True)

    return Client(
        name=session_name,
        api_id=int(api_id_raw),
        api_hash=api_hash,
        workdir=str(session_dir),
        proxy=proxy,
        device_model="Desktop",
        system_version="Windows 10",
        app_version="5.10.0",
        lang_code="ru",
    )

def detect_profile_events(
    prev_snapshot: dict[str, Any] | None,
    curr_bio: str | None,
    curr_photo_id: str | None,
    curr_story_ids: list[int] | None,
    curr_gift_ids: list[str] | None,
    settings: dict[str, str],
) -> list[tuple[str, str]]:
    """Compare current profile snapshot with previous snapshot and return (code, text) events."""
    if prev_snapshot is None:
        return []

    events: list[tuple[str, str]] = []

    if settings.get("event_avatar_change", "1") == "1" and curr_photo_id != prev_snapshot.get("photo_id"):
        if curr_photo_id and not prev_snapshot.get("photo_id"):
            events.append(("avatar_change", "Установлена новая аватарка"))
        elif not curr_photo_id and prev_snapshot.get("photo_id"):
            events.append(("avatar_change", "Аватарка удалена"))
        else:
            events.append(("avatar_change", "Смена аватарки"))

    if settings.get("event_bio_change", "1") == "1" and curr_bio is not None:
        prev_bio = prev_snapshot.get("bio")
        if prev_bio is not None and curr_bio != prev_bio:
            if not curr_bio:
                events.append(("bio_change", "Описание удалено"))
            else:
                preview = curr_bio if len(curr_bio) <= 80 else curr_bio[:77] + "..."
                events.append(("bio_change", f"Изменено описание: {preview}"))

    if settings.get("event_new_story", "1") == "1" and curr_story_ids is not None:
        prev_stories = set(prev_snapshot.get("story_ids") or [])
        new_stories = sorted(set(curr_story_ids) - prev_stories)
        if new_stories:
            count = len(new_stories)
            text = (
                f"Новая история (ID: {new_stories[-1]})"
                if count == 1
                else f"Новые истории ({count} шт.)"
            )
            events.append(("new_story", text))

    if curr_gift_ids is not None:
        prev_gifts = set(prev_snapshot.get("visible_gift_ids") or [])
        curr_gifts = set(curr_gift_ids)

        if settings.get("event_new_gifts", "1") == "1":
            added_gifts = sorted(curr_gifts - prev_gifts)
            if added_gifts:
                count = len(added_gifts)
                text = (
                    "Новый или открытый подарок в профиле"
                    if count == 1
                    else f"Новые / открытые подарки ({count} шт.)"
                )
                events.append(("new_gift", text))

        if settings.get("event_hidden_gifts", "1") == "1":
            removed_gifts = sorted(prev_gifts - curr_gifts)
            if removed_gifts:
                count = len(removed_gifts)
                text = (
                    "Скрыт подарок из профиля"
                    if count == 1
                    else f"Скрыты подарки ({count} шт.)"
                )
                events.append(("hidden_gift", text))

    return events

async def _fetch_story_ids(client: Any, uid: int) -> list[int] | None:
    try:
        story_ids: list[int] = []
        async for story in client.get_peer_stories(uid):
            if getattr(story, "id", None) is not None:
                story_ids.append(int(story.id))
        return story_ids
    except Exception:
        return None

async def _fetch_visible_gift_ids(
    client: Any,
    uid: int,
    console: Console | None = None,
    verbose: bool = False,
) -> list[str] | None:
    """Fetch currently visible (non-hidden) profile gifts via raw GetSavedStarGifts."""
    try:
        from pyrogram import raw

        peer = await client.resolve_peer(uid)
        gift_keys: list[str] = []
        seen_counts: dict[str, int] = {}
        offset = ""

        while True:
            res = await client.invoke(
                raw.functions.payments.GetSavedStarGifts(
                    peer=peer,
                    offset=offset,
                    limit=100,
                    exclude_unsaved=True,
                ),
                sleep_threshold=60,
            )
            gifts = getattr(res, "gifts", None) or []
            if not gifts:
                break

            for saved_gift in gifts:
                if getattr(saved_gift, "unsaved", False):
                    continue
                gift_obj = getattr(saved_gift, "gift", None)
                saved_id = getattr(saved_gift, "saved_id", None)
                msg_id = getattr(saved_gift, "msg_id", None)
                date_ts = getattr(saved_gift, "date", None)
                gift_id = getattr(gift_obj, "id", None)
                slug = getattr(gift_obj, "slug", None) or getattr(gift_obj, "title", None) or ""

                base_key = f"{saved_id or ''}|{msg_id or ''}|{gift_id or ''}|{date_ts or ''}|{slug}"
                count = seen_counts.get(base_key, 0) + 1
                seen_counts[base_key] = count
                gift_keys.append(f"{base_key}#{count}")

            next_offset = getattr(res, "next_offset", None)
            if not next_offset or next_offset == offset:
                break
            offset = next_offset

        return gift_keys
    except Exception as exc:
        if verbose and console is not None:
            console.print(f"[dim]  [gifts] не удалось получить подарки ID:{uid}: {exc}[/dim]")
        return None

async def check_single_target(
    client: Any,
    db: Database,
    uid: int,
    console: Console | None = None,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """Poll one target for online status and all enabled profile events.

    Returns list of newly created log entries from this tick.
    """
    created_logs: list[dict[str, Any]] = []
    settings = await db.get_all_settings()
    notifications_enabled = settings.get("notifications_enabled") == "1"
    notification_sound = settings.get("notification_sound", "1") == "1"

    user = await client.get_users(uid)
    if isinstance(user, list):
        user = user[0]

    now = datetime.now()
    display_name = build_display_name(user)
    ref = f"@{user.username}" if user.username else f"ID:{user.id}"

    if settings.get("event_online", "1") == "1":
        formatted = format_user_status(user, now=now)
        previous_log = await db.get_last_log(user.id)
        notify = should_notify_online(
            notifications_enabled=notifications_enabled,
            current_is_online=formatted.is_online,
            previous_log=previous_log,
        )

        log_entry = await db.add_log(
            user_id=user.id,
            username=user.username,
            display_name=display_name,
            status_code=formatted.code,
            status_text=formatted.text,
            is_online=formatted.is_online,
            check_dt=now,
            last_online_ts=formatted.last_online_ts,
        )
        created_logs.append(log_entry)

        if verbose and console is not None:
            color = (
                "bold green"
                if formatted.is_online
                else ("yellow" if formatted.code == "recently" else "dim")
            )
            console.print(
                f"[cyan][{log_entry['check_time']}][/cyan] "
                f"{display_name} ({ref}) — [{color}]{formatted.text}[/{color}]"
            )

        if notify:
            sent = send_windows_notification(
                title="SpyTelegram — Пользователь в сети",
                message=f"{display_name} ({ref}) зашёл в сеть в {log_entry['check_time']}",
                sound=notification_sound,
            )
            if sent and verbose and console is not None:
                console.print(f"  [magenta]↳ Отправлено уведомление ({ref})[/magenta]")

    need_bio = settings.get("event_bio_change", "1") == "1"
    need_avatar = settings.get("event_avatar_change", "1") == "1"
    need_story = settings.get("event_new_story", "1") == "1"
    need_gifts = (
        settings.get("event_new_gifts", "1") == "1"
        or settings.get("event_hidden_gifts", "1") == "1"
    )

    if not (need_bio or need_avatar or need_story or need_gifts):
        return created_logs

    prev_snapshot = await db.get_snapshot(user.id)

    curr_photo_id: str | None = None
    photo = getattr(user, "photo", None)
    if photo is not None:
        curr_photo_id = getattr(photo, "big_file_id", None) or getattr(
            photo, "small_file_id", None
        )

    curr_bio: str | None = prev_snapshot.get("bio") if prev_snapshot else None
    if need_bio:
        try:
            chat = await client.get_chat(user.id)
            curr_bio = getattr(chat, "bio", "") or ""
        except Exception:
            pass

    curr_story_ids: list[int] | None = None
    if need_story:
        curr_story_ids = await _fetch_story_ids(client, user.id)

    curr_gift_ids: list[str] | None = None
    if need_gifts:
        curr_gift_ids = await _fetch_visible_gift_ids(
            client, user.id, console=console, verbose=verbose
        )

    events = detect_profile_events(
        prev_snapshot=prev_snapshot,
        curr_bio=curr_bio,
        curr_photo_id=curr_photo_id,
        curr_story_ids=curr_story_ids,
        curr_gift_ids=curr_gift_ids,
        settings=settings,
    )

    await db.save_snapshot(
        user_id=user.id,
        bio=curr_bio,
        photo_id=curr_photo_id,
        story_ids=(
            curr_story_ids
            if curr_story_ids is not None
            else (prev_snapshot.get("story_ids") if prev_snapshot else [])
        ),
        visible_gift_ids=(
            curr_gift_ids
            if curr_gift_ids is not None
            else (prev_snapshot.get("visible_gift_ids") if prev_snapshot else [])
        ),
    )

    for code, text in events:
        log_entry = await db.add_log(
            user_id=user.id,
            username=user.username,
            display_name=display_name,
            status_code=code,
            status_text=text,
            is_online=False,
            check_dt=now,
        )
        created_logs.append(log_entry)
        if verbose and console is not None:
            console.print(
                f"[cyan][{log_entry['check_time']}][/cyan] "
                f"{display_name} ({ref}) — [bold magenta]{text}[/bold magenta]"
            )
        if notifications_enabled:
            send_windows_notification(
                title=f"SpyTelegram — Событие ({ref})",
                message=f"{display_name}: {text} ({log_entry['check_time']})",
                sound=notification_sound,
            )

    return created_logs

class BackgroundTracker:
    """Manages shared Pyrogram client and background polling for permanent targets."""

    def __init__(self, db: Database, session_dir: Path, console: Console) -> None:
        self.db = db
        self.session_dir = session_dir
        self.console = console
        self.client: Any = None
        self._bg_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._call_lock = asyncio.Lock()
        self._foreground_uids: set[int] = set()

    @property
    def is_running(self) -> bool:
        return self._bg_task is not None and not self._bg_task.done()

    async def ensure_client(self, silent: bool = False) -> Any:
        async with self._lock:
            if self.client is not None:
                return self.client
            settings = await self.db.get_all_settings()
            client = create_pyrogram_client(settings, self.session_dir)
            if not silent:
                self.console.print("[cyan]Подключение к Telegram...[/cyan]")
            await asyncio.wait_for(client.start(), timeout=20.0)
            self.client = client
            return self.client

    async def resolve_target(self, raw: str) -> dict[str, Any]:
        """Resolve @username or ID via Telegram and return normalized user info."""
        client = await self.ensure_client()
        parsed = parse_target_input(raw)
        async with self._call_lock:
            user = await client.get_users(parsed)
        if isinstance(user, list):
            user = user[0]
        return {
            "user_id": int(user.id),
            "username": user.username or "",
            "display_name": build_display_name(user),
        }

    async def start_background_if_needed(self, silent: bool = True) -> None:
        """Start background polling task if there are permanent targets and API is configured."""
        if self.is_running:
            return
        permanent = await self.db.get_permanent_targets()
        if not permanent:
            return
        settings = await self.db.get_all_settings()
        if not settings.get("api_id", "").isdigit() or not settings.get("api_hash", "").strip():
            return
        await self.ensure_client(silent=silent)
        self._bg_task = asyncio.create_task(self._background_loop())

    async def _background_loop(self) -> None:
        try:
            while True:
                settings = await self.db.get_all_settings()
                interval = max(5, int(settings.get("check_interval", "30") or "30"))
                permanent = await self.db.get_permanent_targets()

                if not permanent:
                    await asyncio.sleep(5)
                    continue

                for t in permanent:
                    uid = int(t["user_id"])
                    if uid in self._foreground_uids:
                        continue
                    try:
                        async with self._call_lock:
                            await check_single_target(
                                client=self.client,
                                db=self.db,
                                uid=uid,
                                console=None,
                                verbose=False,
                            )
                    except Exception:
                        pass

                await asyncio.sleep(interval)
        except asyncio.CancelledError:
            return

    async def watch_foreground(
        self,
        user_ids: list[int],
        stop_event: asyncio.Event | None = None,
    ) -> None:
        """Poll target user IDs in foreground with live console output until stop_event / Ctrl+C."""
        client = await self.ensure_client()
        settings = await self.db.get_all_settings()
        interval = max(5, int(settings.get("check_interval", "30") or "30"))

        self.console.print(
            f"\n[bold green]Отслеживание запущено[/bold green] "
            f"(интервал: каждые {interval} сек). Нажмите [bold]Ctrl+C[/bold] для возврата в меню.\n"
        )
        self._foreground_uids.update(user_ids)
        try:
            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                settings = await self.db.get_all_settings()
                interval = max(5, int(settings.get("check_interval", "30") or "30"))
                for uid in user_ids:
                    if stop_event is not None and stop_event.is_set():
                        break
                    try:
                        async with self._call_lock:
                            await check_single_target(
                                client=client,
                                db=self.db,
                                uid=uid,
                                console=self.console,
                                verbose=True,
                            )
                    except Exception as exc:
                        now_str = datetime.now().strftime("%H:%M:%S")
                        self.console.print(
                            f"[cyan][{now_str}][/cyan] [red]Ошибка проверки ID:{uid}: {exc}[/red]"
                        )
                if stop_event is not None:
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=interval)
                        break
                    except asyncio.TimeoutError:
                        continue
                else:
                    await asyncio.sleep(interval)
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass
        finally:
            self._foreground_uids.difference_update(user_ids)
            self.console.print("\n[yellow]Просмотр в реальном времени остановлен. Возврат в меню...[/yellow]")

    async def restart_client(self) -> None:
        """Stop client/background task so next operation uses updated API/proxy settings."""
        was_running = self.is_running
        await self.stop()
        if was_running:
            await self.start_background_if_needed()

    async def stop(self) -> None:
        if self._bg_task is not None and not self._bg_task.done():
            self._bg_task.cancel()
            try:
                await self._bg_task
            except asyncio.CancelledError:
                pass
        self._bg_task = None

        async with self._lock:
            if self.client is not None:
                try:
                    await self.client.stop()
                except Exception:
                    pass
                self.client = None
