"""Interactive saved-proxy selector and concurrent ping table."""

from __future__ import annotations

import asyncio
from typing import Any

from prompt_toolkit.application import Application
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout.containers import HSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import Frame

from proxy_checker import check_proxy

PAGE_SIZE = 8

def scheme_tag(scheme: str) -> str:
    low = (scheme or "").strip().lower()
    if low == "mtproto":
        return "MTProto"
    if low == "socks5":
        return "SOCKS5"
    if low == "http":
        return "HTTP"
    return low.upper() or "PROXY"

def ping_color_class(ok: bool, latency_ms: float | None) -> tuple[str, str]:
    """Return (text, style_class) for prompt_toolkit:
    - < 250ms: green
    - 250..1500ms: dark yellow
    - > 1500ms or unavailable: red
    """
    if not ok or latency_ms is None:
        return "Unavailable", "class:ping_bad"
    ms_int = max(1, int(round(latency_ms)))
    if ms_int < 250:
        return f"{ms_int}ms", "class:ping_good"
    if ms_int <= 1500:
        return f"{ms_int}ms", "class:ping_warn"
    return f"{ms_int}ms", "class:ping_bad"

def ping_rich_markup(ok: bool, latency_ms: float | None) -> str:
    """Return Rich-colored latency string matching green / dark yellow / red thresholds."""
    if not ok or latency_ms is None:
        return "[bold red]Unavailable[/bold red]"
    ms_int = max(1, int(round(latency_ms)))
    if ms_int < 250:
        return f"[bold green]{ms_int}ms[/bold green]"
    if ms_int <= 1500:
        return f"[dark_orange3]{ms_int}ms[/dark_orange3]"
    return f"[bold red]{ms_int}ms[/bold red]"

async def ping_all_proxies(
    proxies: list[dict[str, Any]],
    timeout: float = 5.0,
) -> dict[int, tuple[bool, float | None, str]]:
    """Ping all saved proxies concurrently and return {proxy_id: (ok, latency_ms, message)}."""

    async def _one(p: dict[str, Any]) -> tuple[int, tuple[bool, float | None, str]]:
        ok, msg, lat = await check_proxy(
            scheme=p["scheme"],
            host=p["host"],
            port=int(p["port"]),
            username=p.get("username", ""),
            password=p.get("password", ""),
            secret=p.get("secret", ""),
            timeout=timeout,
        )
        return int(p["id"]), (ok, lat, msg)

    results = await asyncio.gather(*(_one(p) for p in proxies))
    return dict(results)

def _is_active_proxy(proxy: dict[str, Any], active_settings: dict[str, str]) -> bool:
    if active_settings.get("proxy_enabled") != "1":
        return False
    return (
        proxy.get("scheme", "").lower() == active_settings.get("proxy_scheme", "").lower()
        and proxy.get("host", "") == active_settings.get("proxy_host", "")
        and str(proxy.get("port", "")) == str(active_settings.get("proxy_port", ""))
        and proxy.get("secret", "") == active_settings.get("proxy_secret", "")
    )

async def pick_proxy_interactive(
    proxies: list[dict[str, Any]],
    active_settings: dict[str, str],
    pings: dict[int, tuple[bool, float | None, str]] | None = None,
) -> tuple[str, int | None]:
    """Interactive saved-proxy selector with arrow keys and color-coded ping.

    Returns (action, proxy_id):
      - ("select", proxy_id) -> activate this saved proxy
      - ("ping", None)       -> ping all saved proxies
      - ("add", None)        -> add new proxy
      - ("delete", proxy_id) -> delete highlighted proxy
      - ("disable", None)    -> disable proxy
      - ("back", None)       -> exit back to settings
    """
    ping_map = pings or {}
    state: dict[str, Any] = {
        "idx": 0,
        "offset": 0,
        "action": "back",
        "proxy_id": None,
    }

    for i, p in enumerate(proxies):
        if _is_active_proxy(p, active_settings):
            state["idx"] = i
            break

    def _clamp() -> None:
        if not proxies:
            state["idx"] = 0
            state["offset"] = 0
            return
        state["idx"] = max(0, min(state["idx"], len(proxies) - 1))
        if state["idx"] < state["offset"]:
            state["offset"] = state["idx"]
        elif state["idx"] >= state["offset"] + PAGE_SIZE:
            state["offset"] = state["idx"] - PAGE_SIZE + 1

    def _render_list() -> list[tuple[str, str]]:
        _clamp()
        lines: list[tuple[str, str]] = []
        if not proxies:
            lines.append(("class:muted", "  (нет сохранённых прокси — нажмите A чтобы добавить)\n"))
            for _ in range(PAGE_SIZE - 1):
                lines.append(("", "\n"))
            return lines

        off = state["offset"]
        visible = proxies[off : off + PAGE_SIZE]
        for i, p in enumerate(visible):
            real_i = off + i
            selected = real_i == state["idx"]
            active = _is_active_proxy(p, active_settings)
            pid = int(p["id"])

            prefix = " > " if selected else "   "
            star = "★ " if active else "• "
            name_part = f" ({p['name']})" if p.get("name") else ""
            base_label = f"[{scheme_tag(p['scheme'])}] {p['host']}:{p['port']}{name_part}"

            row_style = "class:selected" if selected else ("class:active" if active else "class:item")
            lines.append((row_style, f"{prefix}{star}{base_label}"))

            if pid in ping_map:
                ok, lat, _ = ping_map[pid]
                p_text, p_cls = ping_color_class(ok, lat)
                lines.append((row_style, " - "))
                lines.append((p_cls, p_text))
            else:
                lines.append(("class:muted", " - [не проверен]"))

            lines.append(("", "\n"))

        for _ in range(PAGE_SIZE - len(visible)):
            lines.append(("", "\n"))

        up_ind = "↑" if off > 0 else " "
        down_ind = "↓" if off + PAGE_SIZE < len(proxies) else " "
        end_pos = min(off + PAGE_SIZE, len(proxies))
        lines.append(("class:muted", f"  {up_ind} {off + 1}-{end_pos} из {len(proxies)} {down_ind}"))
        return lines

    def _render_hint() -> list[tuple[str, str]]:
        return [
            (
                "class:hint",
                "↑/↓ выбор • Enter подключить • P пинг всех • A добавить • D удалить • O откл • Esc назад",
            )
        ]

    kb = KeyBindings()

    @kb.add("up")
    def _up(event: Any) -> None:
        if proxies:
            state["idx"] = max(0, state["idx"] - 1)
            _clamp()

    @kb.add("down")
    def _down(event: Any) -> None:
        if proxies:
            state["idx"] = min(len(proxies) - 1, state["idx"] + 1)
            _clamp()

    @kb.add("enter")
    def _enter(event: Any) -> None:
        if proxies:
            state["action"] = "select"
            state["proxy_id"] = int(proxies[state["idx"]]["id"])
        event.app.exit()

    @kb.add("p")
    @kb.add("P")
    @kb.add("з")
    @kb.add("З")
    def _ping(event: Any) -> None:
        state["action"] = "ping"
        event.app.exit()

    @kb.add("a")
    @kb.add("A")
    @kb.add("ф")
    @kb.add("Ф")
    def _add(event: Any) -> None:
        state["action"] = "add"
        event.app.exit()

    @kb.add("d")
    @kb.add("D")
    @kb.add("в")
    @kb.add("В")
    def _delete(event: Any) -> None:
        if proxies:
            state["action"] = "delete"
            state["proxy_id"] = int(proxies[state["idx"]]["id"])
            event.app.exit()

    @kb.add("o")
    @kb.add("O")
    @kb.add("щ")
    @kb.add("Щ")
    def _disable(event: Any) -> None:
        state["action"] = "disable"
        event.app.exit()

    @kb.add("escape")
    @kb.add("c-c")
    def _cancel(event: Any) -> None:
        state["action"] = "back"
        event.app.exit()

    proxy_frame = Frame(
        Window(
            content=FormattedTextControl(_render_list),
            height=Dimension.exact(PAGE_SIZE + 1),
        ),
        title="Сохранённые прокси (★ — активный)",
    )
    hint_bar = Window(
        content=FormattedTextControl(_render_hint),
        height=Dimension.exact(1),
    )

    style = Style.from_dict(
        {
            "frame.border": "ansicyan",
            "frame.label": "bold ansicyan",
            "selected": "bg:ansicyan fg:ansiblack bold",
            "active": "ansigreen bold",
            "item": "ansiwhite",
            "muted": "ansibrightblack",
            "hint": "ansibrightblack",
            "ping_good": "ansigreen bold",
            "ping_warn": "ansiyellow bold",
            "ping_bad": "ansired bold",
        }
    )

    app: Application[None] = Application(
        layout=Layout(HSplit([proxy_frame, hint_bar])),
        key_bindings=kb,
        style=style,
        full_screen=False,
        mouse_support=False,
    )
    await app.run_async()
    return state["action"], state["proxy_id"]

SCHEME_OPTIONS: list[tuple[str, str]] = [
    ("mtproto", "[1] MTProto (tg://proxy / секрет)"),
    ("socks5", "[2] SOCKS5"),
    ("http", "[3] HTTP"),
]

async def pick_proxy_scheme_interactive(default_scheme: str = "mtproto") -> str | None:
    """Interactive selector for proxy type using ↑/↓ + Enter OR direct keys 1/2/3."""
    start_idx = 0
    for i, (code, _) in enumerate(SCHEME_OPTIONS):
        if code == default_scheme.lower():
            start_idx = i
            break

    state: dict[str, Any] = {"idx": start_idx, "result": None}

    def _render() -> list[tuple[str, str]]:
        lines: list[tuple[str, str]] = []
        for i, (_, label) in enumerate(SCHEME_OPTIONS):
            if i == state["idx"]:
                lines.append(("class:selected", f" > {label:<38}\n"))
            else:
                lines.append(("class:item", f"   {label:<38}\n"))
        return lines

    kb = KeyBindings()

    @kb.add("up")
    def _up(event: Any) -> None:
        state["idx"] = (state["idx"] - 1) % len(SCHEME_OPTIONS)

    @kb.add("down")
    def _down(event: Any) -> None:
        state["idx"] = (state["idx"] + 1) % len(SCHEME_OPTIONS)

    @kb.add("enter")
    def _enter(event: Any) -> None:
        state["result"] = SCHEME_OPTIONS[state["idx"]][0]
        event.app.exit()

    @kb.add("1")
    def _k1(event: Any) -> None:
        state["result"] = SCHEME_OPTIONS[0][0]
        event.app.exit()

    @kb.add("2")
    def _k2(event: Any) -> None:
        state["result"] = SCHEME_OPTIONS[1][0]
        event.app.exit()

    @kb.add("3")
    def _k3(event: Any) -> None:
        state["result"] = SCHEME_OPTIONS[2][0]
        event.app.exit()

    @kb.add("escape")
    @kb.add("c-c")
    def _cancel(event: Any) -> None:
        state["result"] = None
        event.app.exit()

    frame = Frame(
        Window(
            content=FormattedTextControl(_render),
            height=Dimension.exact(len(SCHEME_OPTIONS)),
        ),
        title="Выберите тип прокси",
    )
    hint = Window(
        content=FormattedTextControl(
            lambda: [("class:hint", "↑/↓ выбор • Enter или 1/2/3 подтвердить • Esc отмена")]
        ),
        height=Dimension.exact(1),
    )

    style = Style.from_dict(
        {
            "frame.border": "ansicyan",
            "frame.label": "bold ansicyan",
            "selected": "bg:ansicyan fg:ansiblack bold",
            "item": "ansiwhite",
            "hint": "ansibrightblack",
        }
    )

    app: Application[None] = Application(
        layout=Layout(HSplit([frame, hint])),
        key_bindings=kb,
        style=style,
        full_screen=False,
        mouse_support=False,
    )
    await app.run_async()
    return state["result"]
