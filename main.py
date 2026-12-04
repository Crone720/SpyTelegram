"""SpyTelegram — CLI Telegram online & profile activity tracker with Windows Tray."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

from prompt_toolkit import PromptSession
from prompt_toolkit.key_binding import KeyBindings
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

from author_view import render_author_screen
from autostart import (
    disable_autostart,
    enable_autostart,
    get_autostart_platform_label,
    is_autostart_enabled,
)
from database import Database
from exporter import export_html, export_json, export_txt
from ipc import DaemonIPCClient, DaemonIPCServer
from mtproxy import parse_mtproxy_link
from proxy_checker import check_proxy
from proxy_picker import (
    pick_proxy_interactive,
    pick_proxy_scheme_interactive,
    ping_all_proxies,
    ping_rich_markup,
    scheme_tag,
)
from target_picker import pick_target_interactive
from tracker import BackgroundTracker, check_single_target
from tray import WindowsTray, configure_console_close_only, focus_window_by_pid

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "spy_telegram.db"
EXPORTS_DIR = BASE_DIR / "exports"
ICO_PATH = BASE_DIR / "assets" / "icon.ico"
SESSION_PATH = BASE_DIR / "spy_telegram.session"

console = Console()

EVENT_ITEMS: list[tuple[str, str]] = [
    ("event_online", "Онлайн (статус в сети / был недавно)"),
    ("event_new_gifts", "Новые подарки (новый или открытый)"),
    ("event_hidden_gifts", "Скрытые подарки (скрыт из профиля)"),
    ("event_new_story", "Новая история"),
    ("event_avatar_change", "Смена аватарки"),
    ("event_bio_change", "Описание (Bio)"),
]

async def async_ask(
    prompt: str,
    default: str = "",
    choices: list[str] | None = None,
) -> str:
    """Run Rich Prompt.ask in a thread so asyncio never blocks."""
    kwargs: dict[str, object] = {"default": default}
    if choices is not None:
        kwargs["choices"] = choices
    result = await asyncio.to_thread(Prompt.ask, prompt, **kwargs)
    return str(result)

async def async_input_cancelable(prompt_text: str, default: str = "") -> str | None:
    """Prompt for text where Esc or Ctrl+C cleanly cancels and returns None."""
    kb = KeyBindings()

    @kb.add("escape")
    @kb.add("c-c")
    def _cancel(event: Any) -> None:
        event.app.exit(result=None)

    session: PromptSession[str | None] = PromptSession(key_bindings=kb)
    suffix = f" ({default})" if default else ""
    try:
        res = await session.prompt_async(f"{prompt_text}{suffix}: ")
    except (KeyboardInterrupt, EOFError):
        return None
    except Exception:
        try:
            res = await async_ask(prompt_text, default=default)
        except (KeyboardInterrupt, EOFError):
            return None

    if res is None:
        return None
    text = str(res).strip()
    return text if text else default

def _configure_logging() -> None:
    """Prevent noisy asyncio/pyrogram socket warnings from corrupting the CLI UI."""
    for name in ("asyncio", "pyrogram", "pyrogram.connection", "pyrogram.session"):
        logger = logging.getLogger(name)
        logger.setLevel(logging.CRITICAL)
        logger.propagate = False

def _open_file_in_os(path: Path) -> tuple[bool, str]:
    """Open an exported file (.html / .txt / .json) using the default OS application."""
    try:
        resolved = path.resolve()
        if sys.platform == "win32":
            os.startfile(str(resolved))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(resolved)])
        else:
            subprocess.Popen(["xdg-open", str(resolved)])
        return True, f"Открыт файл: {resolved.name}"
    except Exception as exc:
        return False, f"Не удалось открыть файл: {exc}"

async def menu_author() -> None:
    render_author_screen(console)
    await async_ask("\nНажмите Enter для возврата в главное меню", default="")

def _status_style(status_code: str) -> str:
    if status_code == "online":
        return "bold green"
    if status_code == "recently":
        return "yellow"
    if status_code in ("new_gift", "hidden_gift", "new_story", "avatar_change", "bio_change"):
        return "bold magenta"
    return "white"

def _print_log_line(row: dict[str, Any]) -> None:
    ref = f"@{row['username']}" if row.get("username") else f"ID:{row['user_id']}"
    dname = row.get("display_name") or ref
    style = _status_style(row.get("status_code", "unknown"))
    console.print(
        f"[cyan][{row['check_time']}][/cyan] "
        f"{dname} ({ref}) — [{style}]{row['status_text']}[/{style}]"
    )

def print_banner(bg_running: bool, permanent_count: int, tray_active: bool) -> None:
    if bg_running and permanent_count > 0:
        bg_line = f"[green]Фоновое отслеживание: активно ({permanent_count} целей)[/green]"
    elif permanent_count > 0:
        bg_line = f"[yellow]Постоянных целей: {permanent_count} (фон запустится при подключении)[/yellow]"
    else:
        bg_line = "[dim]Фоновое отслеживание: нет постоянных целей[/dim]"

    tray_line = (
        "\n[dim]Трей активен: крестик / Alt+F4 скрывает окно в трей (выход — ПКМ в трее)[/dim]"
        if tray_active
        else ""
    )

    console.print(
        Panel.fit(
            "[bold cyan]SpyTelegram[/bold cyan]\n"
            "[dim]Отслеживание активности Telegram[/dim]\n"
            f"{bg_line}{tray_line}",
            border_style="cyan",
        )
    )

def _spawn_tray_daemon() -> None:
    """Launch the persistent Windows tray daemon silently in the background."""
    if sys.platform != "win32":
        return
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    runner = pythonw if pythonw.exists() else exe
    creationflags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )
    subprocess.Popen(
        [str(runner), str(Path(__file__).resolve()), "--autostart"],
        cwd=str(BASE_DIR),
        creationflags=creationflags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

async def _ensure_telegram_authorized(
    db: Database,
    tracker: BackgroundTracker,
    ipc_client: DaemonIPCClient | None,
) -> bool:
    """If session file does not exist yet, authorize interactively in cmd, then hand off to daemon."""
    if SESSION_PATH.exists():
        return True

    console.print("[cyan]Первый вход в Telegram — выполните авторизацию:[/cyan]")
    try:
        await tracker.ensure_client()
        await tracker.stop()
        if ipc_client is not None:
            await ipc_client.call("reload")
        return True
    except Exception as exc:
        console.print(f"[bold red]Ошибка авторизации Telegram: {exc}[/bold red]")
        return False

async def _resolve_target_via_backend(
    raw: str,
    db: Database,
    tracker: BackgroundTracker,
    ipc_client: DaemonIPCClient | None,
) -> dict[str, Any]:
    if ipc_client is not None and await ipc_client.is_alive():
        if not await _ensure_telegram_authorized(db, tracker, ipc_client):
            raise RuntimeError("Авторизация Telegram не выполнена.")
        resp = await ipc_client.call("resolve", raw=raw, timeout=30.0)
        if resp and resp.get("ok"):
            return resp["user"]
        err = (resp or {}).get("error") or "Нет ответа от фонового сервиса"
        raise RuntimeError(err)

    return await tracker.resolve_target(raw)

async def _watch_foreground_via_backend(
    user_ids: list[int],
    db: Database,
    tracker: BackgroundTracker,
    ipc_client: DaemonIPCClient | None,
) -> None:
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()
    prev_sigint = signal.getsignal(signal.SIGINT)

    def _on_sigint(_signum: int, _frame: Any) -> None:
        loop.call_soon_threadsafe(stop_event.set)

    signal.signal(signal.SIGINT, _on_sigint)
    try:
        if ipc_client is not None and await ipc_client.is_alive():
            settings = await db.get_all_settings()
            interval = max(5, int(settings.get("check_interval", "30") or "30"))
            console.clear()
            console.print(
                f"[bold green]Отслеживание запущено[/bold green] "
                f"(интервал: каждые {interval} сек). Нажмите [bold]Ctrl+C[/bold] для возврата в меню.\n"
            )
            await ipc_client.call("set_foreground", user_ids=user_ids)
            try:
                while not stop_event.is_set():
                    settings = await db.get_all_settings()
                    interval = max(5, int(settings.get("check_interval", "30") or "30"))
                    for uid in user_ids:
                        if stop_event.is_set():
                            break
                        resp = await ipc_client.call("check_now", user_id=uid, timeout=30.0)
                        if resp and resp.get("ok"):
                            for row in resp.get("logs", []):
                                _print_log_line(row)
                        else:
                            err = (resp or {}).get("error") or "Ошибка связи с фоновым сервисом"
                            console.print(f"[red]Ошибка проверки ID:{uid}: {err}[/red]")
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=interval)
                        break
                    except asyncio.TimeoutError:
                        continue
            finally:
                await ipc_client.call("clear_foreground", user_ids=user_ids)
                console.print(
                    "\n[yellow]Просмотр в реальном времени остановлен. Возврат в меню...[/yellow]"
                )
            return

        await tracker.watch_foreground(user_ids, stop_event=stop_event)
    finally:
        signal.signal(signal.SIGINT, prev_sigint)

async def _notify_backend_reload(
    tracker: BackgroundTracker,
    ipc_client: DaemonIPCClient | None,
) -> None:
    if ipc_client is not None and await ipc_client.is_alive():
        await ipc_client.call("reload")
    else:
        await tracker.restart_client()

async def menu_track(
    db: Database,
    tracker: BackgroundTracker,
    ipc_client: DaemonIPCClient | None,
) -> str:
    settings = await db.get_all_settings()
    if not settings.get("api_id", "").isdigit() or not settings.get("api_hash", "").strip():
        return "[bold red]Сначала укажите api_id и api_hash в разделе [3] Настройки![/bold red]"

    permanent_targets = await db.get_permanent_targets()
    recent_targets = await db.get_recent_targets()

    console.clear()
    try:
        raw = await pick_target_interactive(permanent_targets, recent_targets)
    except Exception:
        raw = (await async_ask("Введите @username или ID (пусто — назад)", default="")).strip() or None

    if not raw:
        return ""

    console.clear()
    console.print(f"[cyan]Поиск пользователя '{raw}'...[/cyan]")
    try:
        user_info = await _resolve_target_via_backend(raw, db, tracker, ipc_client)
    except Exception as exc:
        return f"[bold red]Не удалось найти пользователя '{raw}': {exc}[/bold red]"

    uid = user_info["user_id"]
    uname = user_info["username"]
    dname = user_info["display_name"]
    ref = f"@{uname}" if uname else f"ID:{uid}"

    existing = await db.get_target(uid)
    is_already_perm = bool(existing and existing.get("is_permanent"))

    console.clear()
    console.print(f"[bold cyan]Выбрана цель:[/bold cyan] {dname} ({ref})\n")

    if is_already_perm:
        console.print("[green]Этот пользователь уже в постоянном фоновом отслеживании.[/green]")
        console.print("[1] Смотреть логи в реальном времени")
        console.print("[2] Убрать из постоянного отслеживания")
        console.print("[0] Назад")
        action = (await async_ask("Выберите действие", default="1")).strip()
        if action == "1":
            await db.upsert_target(uid, uname, dname, active=True, is_permanent=True)
            await _watch_foreground_via_backend([uid], db, tracker, ipc_client)
            return "[yellow]Просмотр в реальном времени остановлен.[/yellow]"
        if action == "2":
            await db.set_target_permanent(uid, False)
            return f"[yellow]{dname} ({ref}) убран из постоянного отслеживания.[/yellow]"
        return ""

    console.print("[1] Добавить в постоянное отслеживание (в фоне)")
    console.print("[2] Отслеживать только сейчас")
    console.print("[0] Отмена")
    mode = (await async_ask("Выберите режим", default="1")).strip()

    if mode == "1":
        await db.upsert_target(uid, uname, dname, active=True, is_permanent=True)
        if ipc_client is not None and await ipc_client.is_alive():
            await ipc_client.call("reload")
        else:
            await tracker.start_background_if_needed()
        console.clear()
        console.print(
            f"[bold green]{dname} ({ref}) добавлен в постоянное фоновое отслеживание![/bold green]"
        )
        watch_now = (
            await async_ask(
                "Открыть просмотр логов в реальном времени сейчас? (y/N)", default="n"
            )
        ).strip().lower()
        if watch_now in ("y", "yes", "д", "да"):
            await _watch_foreground_via_backend([uid], db, tracker, ipc_client)
            return "[yellow]Просмотр в реальном времени остановлен.[/yellow]"
        return f"[green]{dname} ({ref}) добавлен в постоянное фоновое отслеживание.[/green]"
    if mode == "2":
        await db.upsert_target(uid, uname, dname, active=True, is_permanent=False)
        await _watch_foreground_via_backend([uid], db, tracker, ipc_client)
        return "[yellow]Отслеживание остановлено.[/yellow]"
    return ""

async def menu_check(db: Database) -> str:
    settings = await db.get_all_settings()
    log_limit = int(settings.get("log_limit", "15") or "15")

    targets = await db.get_targets()
    selected_user_id: int | None = None
    export_label = "all"

    console.clear()
    if targets:
        console.print("[bold cyan]=== Проверить логи ===[/bold cyan]\n")
        console.print("[bold]Фильтр по пользователю:[/bold]")
        console.print("  [0] Все пользователи")
        for idx, t in enumerate(targets, start=1):
            ref = f"@{t['username']}" if t.get("username") else f"ID:{t['user_id']}"
            tag = " [green][фон][/green]" if t.get("is_permanent") else ""
            console.print(f"  [{idx}] {t['display_name']} ({ref}){tag}")
        choice = (await async_ask("\nВыберите пользователя", default="0")).strip()
        if choice.isdigit():
            num = int(choice)
            if 1 <= num <= len(targets):
                chosen = targets[num - 1]
                selected_user_id = int(chosen["user_id"])
                export_label = chosen.get("username") or str(selected_user_id)

    logs = await db.get_logs(limit=log_limit, user_id=selected_user_id)

    if not logs:
        return "[yellow]Логи пока отсутствуют.[/yellow]"

    console.clear()
    table = Table(
        title=f"Последние логи (показано {len(logs)} из лимита {log_limit})",
        show_lines=False,
        header_style="bold cyan",
    )
    table.add_column("Дата", style="dim", no_wrap=True)
    table.add_column("Время (HH:MM:SS)", style="cyan", no_wrap=True)
    table.add_column("Пользователь", style="white")
    table.add_column("ID", style="dim", no_wrap=True)
    table.add_column("Статус / Событие")

    for row in logs:
        ref = f"@{row['username']}" if row.get("username") else f"ID:{row['user_id']}"
        name = row.get("display_name") or ref
        user_col = f"{name} ({ref})" if name != ref else ref
        style = _status_style(row["status_code"])
        table.add_row(
            row["check_date"],
            row["check_time"],
            user_col,
            str(row["user_id"]),
            f"[{style}]{row['status_text']}[/{style}]",
        )

    console.print(table)

    console.print(
        "\n[bold]Экспорт ВСЕХ логов (без ограничений):[/bold] "
        "[1] .json   [2] .txt   [3] .html   [0] Назад"
    )
    exp_choice = (await async_ask("Выберите действие", default="0")).strip()

    exported_path: Path | None = None
    exported_fmt = ""
    if exp_choice in ("1", "2", "3"):
        all_logs = await db.get_logs(limit=None, user_id=selected_user_id)
        if exp_choice == "1":
            exported_path = export_json(all_logs, EXPORTS_DIR, export_label)
            exported_fmt = "JSON"
        elif exp_choice == "2":
            exported_path = export_txt(all_logs, EXPORTS_DIR, export_label)
            exported_fmt = "TXT"
        elif exp_choice == "3":
            exported_path = export_html(all_logs, EXPORTS_DIR, export_label)
            exported_fmt = "HTML"

    if exported_path is not None:
        console.clear()
        console.print(
            f"[bold green]Экспортировано в {exported_fmt} ({len(all_logs)} записей):[/bold green] "
            f"{exported_path}\n"
        )
        console.print("[1] Открыть файл")
        console.print("[0] Назад в меню")
        open_choice = (await async_ask("\nВыберите действие", default="1")).strip()
        if open_choice == "1":
            ok, msg = _open_file_in_os(exported_path)
            color = "green" if ok else "red"
            return f"[{color}]{msg}[/{color}]"
        return f"[green]Экспортировано в {exported_fmt} ({len(all_logs)} записей):[/green] {exported_path}"
    return ""

async def menu_events(db: Database) -> None:
    notice = ""
    while True:
        console.clear()
        if notice:
            console.print(f"{notice}\n")
            notice = ""
        s = await db.get_all_settings()
        console.print("[bold cyan]=== Отслеживаемые события (Ивенты) ===[/bold cyan]\n")
        for idx, (key, label) in enumerate(EVENT_ITEMS, start=1):
            enabled = s.get(key, "1") == "1"
            badge = "[green]Вкл[/green]" if enabled else "[dim]Выкл[/dim]"
            console.print(f"[{idx}] {label} — {badge}")
        console.print("[0] Назад")

        choice = (await async_ask("\nВыберите событие для переключения", default="0")).strip()
        if choice == "0":
            return
        if choice.isdigit():
            idx = int(choice)
            if 1 <= idx <= len(EVENT_ITEMS):
                key, label = EVENT_ITEMS[idx - 1]
                new_val = "0" if s.get(key, "1") == "1" else "1"
                await db.set_setting(key, new_val)
                state = "включено" if new_val == "1" else "выключено"
                notice = f"[green]{label}: {state}.[/green]"

async def _add_new_proxy_flow(
    db: Database,
    tracker: BackgroundTracker,
    ipc_client: DaemonIPCClient | None,
) -> None:
    s = await db.get_all_settings()
    try:
        scheme = await pick_proxy_scheme_interactive(s.get("proxy_scheme") or "mtproto")
    except Exception:
        console.print("[1] MTProto   [2] SOCKS5   [3] HTTP   [0] Отмена")
        raw_ch = (await async_ask("Тип прокси", default="1")).strip().lower()
        scheme = {
            "1": "mtproto",
            "mtproto": "mtproto",
            "2": "socks5",
            "socks5": "socks5",
            "3": "http",
            "http": "http",
        }.get(raw_ch)

    if not scheme:
        return

    host = ""
    port = ""
    username = ""
    password = ""
    secret = ""

    if scheme == "mtproto":
        console.print(
            "[dim]Можно вставить ссылку tg://proxy?... / https://t.me/proxy?... "
            "или ввести сервер, порт и секрет вручную.[/dim]"
        )
        first_input = (
            await async_ask("Ссылка MTProxy или хост (IP/домен)", default="")
        ).strip()
        parsed_link = parse_mtproxy_link(first_input)
        if parsed_link:
            host, port_int, secret = parsed_link
            port = str(port_int)
            console.print(f"[cyan]Распознана ссылка:[/cyan] {host}:{port}")
        else:
            host = first_input
            port = (await async_ask("Порт", default="443")).strip()
            secret = (await async_ask("Секрет MTProxy (hex или base64)", default="")).strip()
    else:
        host = (await async_ask("Хост (IP или домен)", default="")).strip()
        port = (await async_ask("Порт", default="1080")).strip()
        username = (await async_ask("Логин (Enter если не нужен)", default="")).strip()
        password = (await async_ask("Пароль (Enter если не нужен)", default="")).strip()

    if not host or not port.isdigit():
        console.print("[red]Некорректный хост или порт.[/red]")
        return
    if scheme == "mtproto" and not secret:
        console.print("[red]Для MTProxy необходимо указать секрет.[/red]")
        return

    name = (await async_ask("Название прокси (необязательно)", default="")).strip()

    console.print("[cyan]Проверяю работоспособность прокси...[/cyan]")
    ok, msg, lat = await check_proxy(
        scheme=scheme,
        host=host,
        port=int(port),
        username=username,
        password=password,
        secret=secret,
    )
    ping_str = ping_rich_markup(ok, lat)
    console.print(f"[{scheme_tag(scheme)}] {host}:{port} - {ping_str}  [dim]({msg})[/dim]")

    if not ok:
        save_anyway = (
            await async_ask(
                "Прокси не прошёл проверку. Всё равно сохранить? (y/N)", default="n"
            )
        ).strip().lower()
        if save_anyway not in ("y", "yes", "д", "да"):
            return

    proxy_id = await db.save_proxy(
        scheme=scheme,
        host=host,
        port=int(port),
        username=username,
        password=password,
        secret=secret,
        name=name,
    )
    activate_now = (
        await async_ask("Сделать этот прокси активным сейчас? (Y/n)", default="y")
    ).strip().lower()
    if activate_now not in ("n", "no", "н", "нет"):
        await db.activate_saved_proxy(proxy_id)
        await _notify_backend_reload(tracker, ipc_client)
        console.print(f"[green]Прокси сохранён и включён: [{scheme_tag(scheme)}] {host}:{port}[/green]")
    else:
        console.print(f"[green]Прокси сохранён в список: [{scheme_tag(scheme)}] {host}:{port}[/green]")

def _render_proxy_ping_table(
    proxies: list[dict[str, Any]],
    pings: dict[int, tuple[bool, float | None, str]],
    active_settings: dict[str, str],
) -> None:
    table = Table(
        title="Пинг сохранённых прокси",
        show_lines=False,
        header_style="bold cyan",
    )
    table.add_column("Прокси", style="white")
    table.add_column("Пинг", no_wrap=True)
    table.add_column("Статус", style="dim")

    for p in proxies:
        pid = int(p["id"])
        ok, lat, msg = pings.get(pid, (False, None, "Не проверен"))
        is_active = (
            active_settings.get("proxy_enabled") == "1"
            and p["scheme"].lower() == active_settings.get("proxy_scheme", "").lower()
            and p["host"] == active_settings.get("proxy_host", "")
            and str(p["port"]) == str(active_settings.get("proxy_port", ""))
            and p["secret"] == active_settings.get("proxy_secret", "")
        )
        star = "[bold green]★ [/bold green]" if is_active else "  "
        name_part = f" ({p['name']})" if p.get("name") else ""
        label = f"{star}[cyan][{scheme_tag(p['scheme'])}][/cyan] {p['host']}:{p['port']}{name_part}"
        table.add_row(label, ping_rich_markup(ok, lat), msg)

    console.print()
    console.print(table)

async def menu_proxy(
    db: Database,
    tracker: BackgroundTracker,
    ipc_client: DaemonIPCClient | None,
) -> str:
    pings: dict[int, tuple[bool, float | None, str]] = {}
    notice = ""

    while True:
        console.clear()
        if notice:
            console.print(f"{notice}\n")
            notice = ""

        s = await db.get_all_settings()
        proxies = await db.get_saved_proxies()

        if pings and proxies:
            _render_proxy_ping_table(proxies, pings, s)
            console.print()

        try:
            action, proxy_id = await pick_proxy_interactive(proxies, s, pings=pings)
        except Exception:
            console.print("[1] Добавить прокси  [2] Пинг всех  [3] Отключить  [0] Назад")
            ch = (await async_ask("Выбор", default="0")).strip()
            action = {"1": "add", "2": "ping", "3": "disable"}.get(ch, "back")
            proxy_id = None

        if action == "back":
            return ""

        if action == "select" and proxy_id is not None:
            activated = await db.activate_saved_proxy(proxy_id)
            if activated:
                await _notify_backend_reload(tracker, ipc_client)
                return (
                    f"[bold green]Активный прокси:[/bold green] "
                    f"[{scheme_tag(activated['scheme'])}] {activated['host']}:{activated['port']}"
                )
            return ""

        if action == "ping":
            if not proxies:
                notice = "[yellow]Нет сохранённых прокси для проверки.[/yellow]"
                continue
            console.clear()
            console.print(f"[cyan]Пингую {len(proxies)} сохранённых прокси...[/cyan]")
            pings = await ping_all_proxies(proxies)
            notice = f"[green]Проверка завершена ({len(proxies)} прокси).[/green]"
            continue

        if action == "add":
            console.clear()
            await _add_new_proxy_flow(db, tracker, ipc_client)
            continue

        if action == "delete" and proxy_id is not None:
            await db.delete_saved_proxy(proxy_id)
            pings.pop(proxy_id, None)
            notice = "[yellow]Прокси удалён из сохранённых.[/yellow]"
            continue

        if action == "disable":
            await db.set_setting("proxy_enabled", "0")
            await _notify_backend_reload(tracker, ipc_client)
            notice = "[yellow]Прокси отключён.[/yellow]"
            continue

async def menu_settings(
    db: Database,
    tracker: BackgroundTracker,
    ipc_client: DaemonIPCClient | None,
) -> None:
    notice = ""
    while True:
        console.clear()
        if notice:
            console.print(f"{notice}\n")
            notice = ""

        s = await db.get_all_settings()
        api_ok = bool(s.get("api_id", "").isdigit() and s.get("api_hash", "").strip())
        api_state = f"[green]Заданы (ID: {s['api_id']})[/green]" if api_ok else "[red]Не заданы[/red]"
        notif_state = (
            "[green]Вкл[/green]" if s.get("notifications_enabled") == "1" else "[dim]Выкл[/dim]"
        )
        sound_state = (
            "[green]Вкл[/green]" if s.get("notification_sound", "1") == "1" else "[dim]Выкл[/dim]"
        )
        autostart_on = is_autostart_enabled()
        autostart_state = "[green]Вкл[/green]" if autostart_on else "[dim]Выкл[/dim]"
        platform_label = get_autostart_platform_label()
        proxy_state = (
            f"[green]{s['proxy_scheme']}://{s['proxy_host']}:{s['proxy_port']}[/green]"
            if s.get("proxy_enabled") == "1" and s.get("proxy_host")
            else "[dim]Выкл[/dim]"
        )
        enabled_events_count = sum(1 for key, _ in EVENT_ITEMS if s.get(key, "1") == "1")

        console.print("[bold cyan]=== Настройки ===[/bold cyan]\n")
        console.print(f"[1] API ID и API Hash ({api_state})")
        console.print(f"[2] Количество последних логов (сейчас: [cyan]{s['log_limit']}[/cyan])")
        console.print(
            f"[3] Время обновления / интервал (сейчас: [cyan]{s['check_interval']} сек[/cyan], от 5)"
        )
        console.print(
            f"[4] Отслеживаемые события / Ивенты "
            f"([cyan]{enabled_events_count}/{len(EVENT_ITEMS)} вкл[/cyan])"
        )
        console.print(f"[5] Уведомления Windows ({notif_state})")
        console.print(f"[6] Звук уведомлений ({sound_state})")
        console.print(f"[7] Автозагрузка [{platform_label}] ({autostart_state})")
        console.print(f"[8] Прокси HTTP / SOCKS5 / MTProxy ({proxy_state})")
        console.print("[0] Назад")

        choice = (await async_ask("\nВыберите пункт", default="0")).strip()

        if choice == "0":
            return

        if choice == "1":
            console.clear()
            console.print("[bold cyan]=== API ID и API Hash ===[/bold cyan]")
            console.print("[dim]Получить api_id и api_hash можно на https://my.telegram.org[/dim]")
            console.print("[dim]Esc или Ctrl+C — вернуться в настройки[/dim]\n")

            if api_ok:
                masked_hash = (
                    s["api_hash"][:4] + "..." + s["api_hash"][-4:]
                    if len(s["api_hash"]) >= 8
                    else "****"
                )
                console.print(
                    f"[green]Текущие данные:[/green] api_id=[cyan]{s['api_id']}[/cyan], "
                    f"api_hash=[cyan]{masked_hash}[/cyan]\n"
                )
                console.print("[1] Изменить API ID и API Hash")
                console.print("[2] Очистить сохранённые данные")
                console.print("[0] Назад")
                sub = await async_input_cancelable("\nВыберите действие", default="0")
                if sub is None or sub == "0":
                    continue
                if sub == "2":
                    await db.set_setting("api_id", "")
                    await db.set_setting("api_hash", "")
                    await _notify_backend_reload(tracker, ipc_client)
                    notice = "[yellow]API ID и API Hash очищены.[/yellow]"
                    continue
                if sub != "1":
                    continue
                console.print()

            api_id = await async_input_cancelable("Введите api_id", default=s.get("api_id", ""))
            if api_id is None:
                continue
            api_hash = await async_input_cancelable(
                "Введите api_hash", default=s.get("api_hash", "")
            )
            if api_hash is None:
                continue

            if not api_id.isdigit() or not api_hash:
                notice = "[red]Ошибка: api_id должен быть числом, а api_hash не пустым.[/red]"
            else:
                await db.set_setting("api_id", api_id)
                await db.set_setting("api_hash", api_hash)
                await _notify_backend_reload(tracker, ipc_client)
                notice = "[green]api_id и api_hash сохранены.[/green]"

        elif choice == "2":
            console.clear()
            console.print("[dim]Esc или Ctrl+C — вернуться в настройки[/dim]\n")
            raw_limit = await async_input_cancelable(
                "Сколько последних логов показывать в 'Проверить'",
                default=s.get("log_limit", "15"),
            )
            if raw_limit is None:
                continue
            if raw_limit.isdigit() and int(raw_limit) > 0:
                await db.set_setting("log_limit", int(raw_limit))
                notice = f"[green]Количество логов изменено на {raw_limit}.[/green]"
            else:
                notice = "[red]Введите положительное число.[/red]"

        elif choice == "3":
            console.clear()
            console.print("[dim]Esc или Ctrl+C — вернуться в настройки[/dim]\n")
            raw_interval = await async_input_cancelable(
                "Интервал обновления в секундах (от 5, по умолчанию 30)",
                default=s.get("check_interval", "30"),
            )
            if raw_interval is None:
                continue
            if raw_interval.isdigit() and int(raw_interval) >= 5:
                await db.set_setting("check_interval", int(raw_interval))
                notice = f"[green]Интервал обновления установлен: {raw_interval} сек.[/green]"
            else:
                notice = "[red]Введите число не меньше 5 секунд.[/red]"

        elif choice == "4":
            await menu_events(db)

        elif choice == "5":
            new_val = "0" if s.get("notifications_enabled") == "1" else "1"
            await db.set_setting("notifications_enabled", new_val)
            state_text = "включены" if new_val == "1" else "выключены"
            notice = f"[green]Уведомления Windows {state_text}.[/green]"

        elif choice == "6":
            new_val = "0" if s.get("notification_sound", "1") == "1" else "1"
            await db.set_setting("notification_sound", new_val)
            state_text = "включён" if new_val == "1" else "выключен (без звука)"
            notice = f"[green]Звук уведомлений {state_text}.[/green]"

        elif choice == "7":
            if autostart_on:
                ok, msg = disable_autostart()
            else:
                ok, msg = enable_autostart(Path(__file__).resolve())
            color = "green" if ok else "red"
            notice = f"[{color}]{msg}[/{color}]"

        elif choice == "8":
            res_msg = await menu_proxy(db, tracker, ipc_client)
            if res_msg:
                notice = res_msg

async def run_tray_daemon(db: Database) -> None:
    """Persistent Windows tray + background tracker + local IPC server."""
    ipc_check = DaemonIPCClient(BASE_DIR)
    if await ipc_check.is_alive():
        return

    tracker = BackgroundTracker(db, BASE_DIR, console)
    loop = asyncio.get_running_loop()
    shutdown_event = asyncio.Event()
    ui_proc_holder: dict[str, subprocess.Popen[Any] | None] = {"proc": None}

    def _open_ui_cmd() -> None:
        proc = ui_proc_holder["proc"]
        if proc is not None and proc.poll() is None:
            focus_window_by_pid(proc.pid)
            return

        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe":
            py_console = exe.with_name("python.exe")
            if py_console.exists():
                exe = py_console

        creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        ui_proc_holder["proc"] = subprocess.Popen(
            [str(exe), str(Path(__file__).resolve()), "--ui"],
            cwd=str(BASE_DIR),
            creationflags=creationflags,
        )

    def _exit_all() -> None:
        proc = ui_proc_holder["proc"]
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        loop.call_soon_threadsafe(shutdown_event.set)

    async def _handle_ipc(req: dict[str, Any]) -> dict[str, Any]:
        cmd = req.get("cmd")
        if cmd == "ping":
            perm = await db.get_permanent_targets()
            return {"ok": True, "bg_running": tracker.is_running, "permanent_count": len(perm)}

        if cmd == "resolve":
            user_info = await tracker.resolve_target(str(req.get("raw", "")))
            return {"ok": True, "user": user_info}

        if cmd == "check_now":
            client = await tracker.ensure_client()
            uid = int(req["user_id"])
            async with tracker._call_lock:
                logs = await check_single_target(client, db, uid, console=None, verbose=False)
            return {"ok": True, "logs": logs}

        if cmd == "set_foreground":
            uids = [int(x) for x in (req.get("user_ids") or [])]
            tracker._foreground_uids.update(uids)
            return {"ok": True}

        if cmd == "clear_foreground":
            uids = [int(x) for x in (req.get("user_ids") or [])]
            tracker._foreground_uids.difference_update(uids)
            return {"ok": True}

        if cmd == "reload":
            async def _do_reload() -> None:
                try:
                    await tracker.stop()
                    if SESSION_PATH.exists():
                        await tracker.start_background_if_needed(silent=True)
                except Exception:
                    pass

            asyncio.create_task(_do_reload())
            return {"ok": True}

        if cmd == "shutdown":
            _exit_all()
            return {"ok": True}

        return {"ok": False, "error": f"Unknown command: {cmd}"}

    ipc_server = DaemonIPCServer(BASE_DIR, _handle_ipc)
    await ipc_server.start()

    tray = WindowsTray(
        ico_path=ICO_PATH,
        on_open=_open_ui_cmd,
        on_exit=_exit_all,
        tooltip="SpyTelegram — ЛКМ×2 открыть, ПКМ меню",
    )
    tray.start()

    async def _bg_autostart() -> None:
        if SESSION_PATH.exists():
            try:
                await tracker.start_background_if_needed()
            except Exception:
                pass

    bg_init_task = asyncio.create_task(_bg_autostart())

    try:
        await shutdown_event.wait()
    finally:
        bg_init_task.cancel()
        tray.stop()
        await ipc_server.stop()
        await tracker.stop()

async def run_linux_autostart(db: Database) -> None:
    """Headless background tracking mode for Linux systemd."""
    tracker = BackgroundTracker(db, BASE_DIR, console)
    try:
        permanent = await db.get_permanent_targets()
        targets = permanent or await db.get_targets(only_active=True)
        if not targets:
            console.print("[yellow]Нет сохранённых целей для автоотслеживания.[/yellow]")
            return
        target_ids = [int(t["user_id"]) for t in targets]
        console.print(f"[cyan]Автозапуск SpyTelegram: отслеживание {len(target_ids)} целей...[/cyan]")
        await tracker.watch_foreground(target_ids)
    finally:
        await tracker.stop()

async def interactive_main(db: Database, ui_mode: bool) -> None:
    ipc_client: DaemonIPCClient | None = None

    if sys.platform == "win32":
        configure_console_close_only()
        ipc_client = DaemonIPCClient(BASE_DIR)
        if not ui_mode and not await ipc_client.is_alive():
            _spawn_tray_daemon()
            for _ in range(25):
                if await ipc_client.is_alive():
                    break
                await asyncio.sleep(0.1)

    tracker = BackgroundTracker(db, BASE_DIR, console)
    tray_active = bool(ipc_client is not None and await ipc_client.is_alive())

    bg_init_task: asyncio.Task[None] | None = None
    if not tray_active and SESSION_PATH.exists():
        async def _nonblocking_bg_start() -> None:
            try:
                await tracker.start_background_if_needed(silent=True)
            except Exception:
                pass

        bg_init_task = asyncio.create_task(_nonblocking_bg_start())

    notice = ""
    try:
        while True:
            console.clear()
            tray_active = bool(ipc_client is not None and await ipc_client.is_alive())
            if tray_active and ipc_client is not None:
                status = await ipc_client.call("ping", timeout=1.5) or {}
                bg_running = bool(status.get("bg_running"))
                perm_count = int(status.get("permanent_count", 0))
            else:
                bg_running = tracker.is_running
                perm_count = len(await db.get_permanent_targets())

            print_banner(bg_running, perm_count, tray_active)
            if notice:
                console.print(f"\n{notice}")
                notice = ""

            console.print("\n[bold]Главное меню:[/bold]")
            console.print("[1] Отслеживать")
            console.print("[2] Проверить")
            console.print("[3] Настройки")
            console.print("[4] Автор")
            if tray_active:
                console.print("[0] Свернуть в трей")
            else:
                console.print("[0] Выход")

            choice = (await async_ask("\nВыберите пункт", default="1")).strip()

            if choice == "1":
                notice = await menu_track(db, tracker, ipc_client)
            elif choice == "2":
                notice = await menu_check(db)
            elif choice == "3":
                await menu_settings(db, tracker, ipc_client)
            elif choice == "4":
                await menu_author()
            elif choice == "0":
                console.clear()
                if tray_active:
                    console.print("[cyan]Окно закрыто. SpyTelegram продолжает работу в трее.[/cyan]")
                else:
                    console.print("[cyan]Завершение работы SpyTelegram...[/cyan]")
                break
            else:
                notice = "[red]Неверный пункт меню.[/red]"
    finally:
        if bg_init_task is not None and not bg_init_task.done():
            bg_init_task.cancel()
        await tracker.stop()

async def async_main(autostart: bool, ui_mode: bool) -> None:
    db = Database(DB_PATH)
    await db.init()

    if autostart:
        if sys.platform == "win32":
            await run_tray_daemon(db)
        else:
            await run_linux_autostart(db)
    else:
        await interactive_main(db, ui_mode=ui_mode)

def main() -> None:
    _configure_logging()
    parser = argparse.ArgumentParser(description="SpyTelegram CLI")
    parser.add_argument(
        "--autostart",
        action="store_true",
        help="Запуск фонового сервиса (на Windows — с иконкой в трее)",
    )
    parser.add_argument(
        "--ui",
        action="store_true",
        help="Открыть интерактивное окно cmd, подключённое к фоновому сервису в трее",
    )
    args = parser.parse_args()

    if args.autostart and sys.platform == "win32":
        exe = Path(sys.executable)
        if exe.name.lower() != "pythonw.exe":
            pythonw = exe.with_name("pythonw.exe")
            if pythonw.exists():
                _spawn_tray_daemon()
                sys.exit(0)

    try:
        asyncio.run(async_main(autostart=args.autostart, ui_mode=args.ui))
    except KeyboardInterrupt:
        console.print("\n[cyan]Окно SpyTelegram закрыто.[/cyan]")
        sys.exit(0)

if __name__ == "__main__":
    main()
