"""Interactive 2-column target picker with arrow scrolling and live autocomplete."""

from __future__ import annotations

from typing import Any

from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout.containers import HSplit, VSplit, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import Frame

PAGE_SIZE = 5

def format_target_label(target: dict[str, Any]) -> str:
    username = (target.get("username") or "").strip()
    display = (target.get("display_name") or "").strip()
    uid = target.get("user_id")
    ref = f"@{username}" if username else f"ID:{uid}"
    if display and display != ref:
        return f"{display} ({ref})"
    return ref

def filter_targets(targets: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Filter targets by @username, display_name, or numeric ID substring."""
    q = query.strip().lower().lstrip("@")
    if not q:
        return list(targets)
    matched: list[dict[str, Any]] = []
    for t in targets:
        uname = str(t.get("username") or "").lower()
        dname = str(t.get("display_name") or "").lower()
        uid = str(t.get("user_id") or "")
        if q in uname or q in dname or q in uid:
            matched.append(t)
    return matched

async def pick_target_interactive(
    permanent_targets: list[dict[str, Any]],
    recent_targets: list[dict[str, Any]],
) -> str | None:
    """Show a 2-column picker (Permanent | Recent, 5 rows each) with live autocomplete.

    Returns:
      - Selected user's `@username` or numeric ID string, OR
      - Newly typed `@username` / `id`, OR
      - None if cancelled (Esc / Ctrl+C).
    """
    state: dict[str, Any] = {
        "active_col": 0,
        "idx": [0, 0],
        "offset": [0, 0],
        "navigated": False,
        "result": None,
    }

    input_buffer = Buffer(multiline=False)

    def _filtered_lists() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        q = input_buffer.text
        return filter_targets(permanent_targets, q), filter_targets(recent_targets, q)

    def _clamp_selection() -> None:
        lists = _filtered_lists()
        for col in (0, 1):
            items = lists[col]
            if not items:
                state["idx"][col] = 0
                state["offset"][col] = 0
            else:
                state["idx"][col] = max(0, min(state["idx"][col], len(items) - 1))
                if state["idx"][col] < state["offset"][col]:
                    state["offset"][col] = state["idx"][col]
                elif state["idx"][col] >= state["offset"][col] + PAGE_SIZE:
                    state["offset"][col] = state["idx"][col] - PAGE_SIZE + 1

    def _on_text_changed(_buf: Buffer) -> None:
        state["navigated"] = False
        state["idx"] = [0, 0]
        state["offset"] = [0, 0]
        _clamp_selection()

    input_buffer.on_text_changed += _on_text_changed

    def _render_column(col: int) -> list[tuple[str, str]]:
        _clamp_selection()
        items = _filtered_lists()[col]
        is_active_col = state["active_col"] == col
        cur_idx = state["idx"][col]
        off = state["offset"][col]
        query = input_buffer.text.strip()

        lines: list[tuple[str, str]] = []
        if not items:
            empty_msg = "  (нет совпадений)" if query else "  (пусто)"
            lines.append(("class:muted", empty_msg + "\n"))
            for _ in range(PAGE_SIZE - 1):
                lines.append(("", "\n"))
            return lines

        visible = items[off : off + PAGE_SIZE]
        for i, item in enumerate(visible):
            real_i = off + i
            label = format_target_label(item)
            if len(label) > 36:
                label = label[:33] + "..."
            is_selected = is_active_col and real_i == cur_idx and (state["navigated"] or bool(query))
            if is_selected:
                lines.append(("class:selected", f" > {label:<36}\n"))
            else:
                prefix = " • " if not is_active_col or real_i != cur_idx else " › "
                lines.append(("class:item", f"{prefix}{label:<36}\n"))

        for _ in range(PAGE_SIZE - len(visible)):
            lines.append(("", "\n"))

        up_ind = "↑" if off > 0 else " "
        down_ind = "↓" if off + PAGE_SIZE < len(items) else " "
        end_pos = min(off + PAGE_SIZE, len(items))
        lines.append(("class:muted", f"  {up_ind} {off + 1}-{end_pos} из {len(items)} {down_ind}"))
        return lines

    def _render_autocomplete_hint() -> list[tuple[str, str]]:
        q = input_buffer.text.strip()
        if not q:
            return [
                (
                    "class:hint",
                    "↑/↓ листать • ←/→ или Tab колонка • Введите @username или ID • Enter выбор • Esc назад",
                )
            ]
        lists = _filtered_lists()
        active_items = lists[state["active_col"]] or lists[1 - state["active_col"]]
        if active_items:
            top = active_items[state["idx"][state["active_col"]] if lists[state["active_col"]] else 0]
            return [
                ("class:accent", f"Автодополнение: {format_target_label(top)}"),
                ("class:hint", "  (↑/↓ выбор из списка, Enter подтвердить)"),
            ]
        return [("class:hint", f"Новая цель: {q}  (Enter для добавления)")]

    kb = KeyBindings()

    @kb.add("up")
    def _up(event: Any) -> None:
        col = state["active_col"]
        items = _filtered_lists()[col]
        if items:
            state["navigated"] = True
            state["idx"][col] = max(0, state["idx"][col] - 1)
            _clamp_selection()

    @kb.add("down")
    def _down(event: Any) -> None:
        col = state["active_col"]
        items = _filtered_lists()[col]
        if items:
            state["navigated"] = True
            state["idx"][col] = min(len(items) - 1, state["idx"][col] + 1)
            _clamp_selection()

    @kb.add("left")
    def _left(event: Any) -> None:
        state["active_col"] = 0
        if _filtered_lists()[0]:
            state["navigated"] = True
        _clamp_selection()

    @kb.add("right")
    def _right(event: Any) -> None:
        state["active_col"] = 1
        if _filtered_lists()[1]:
            state["navigated"] = True
        _clamp_selection()

    @kb.add("tab")
    def _tab(event: Any) -> None:
        state["active_col"] = 1 - state["active_col"]
        if _filtered_lists()[state["active_col"]]:
            state["navigated"] = True
        _clamp_selection()

    @kb.add("enter")
    def _enter(event: Any) -> None:
        lists = _filtered_lists()
        col = state["active_col"]
        typed = input_buffer.text.strip()

        if state["navigated"] and lists[col]:
            chosen = lists[col][state["idx"][col]]
            uname = (chosen.get("username") or "").strip()
            state["result"] = f"@{uname}" if uname else str(chosen["user_id"])
            event.app.exit()
            return

        if typed:
            if not typed.lstrip("-").isdigit():
                active_list = lists[col] if lists[col] else lists[1 - col]
                if active_list:
                    idx = state["idx"][col] if lists[col] else 0
                    chosen = active_list[idx]
                    uname = (chosen.get("username") or "").strip()
                    state["result"] = f"@{uname}" if uname else str(chosen["user_id"])
                    event.app.exit()
                    return
            state["result"] = typed
            event.app.exit()
            return

        if lists[col]:
            chosen = lists[col][state["idx"][col]]
            uname = (chosen.get("username") or "").strip()
            state["result"] = f"@{uname}" if uname else str(chosen["user_id"])
        event.app.exit()

    @kb.add("escape")
    @kb.add("c-c")
    def _cancel(event: Any) -> None:
        state["result"] = None
        event.app.exit()

    left_frame = Frame(
        Window(
            content=FormattedTextControl(lambda: _render_column(0)),
            height=Dimension.exact(PAGE_SIZE + 1),
        ),
        title="Постоянное отслеживание",
    )
    right_frame = Frame(
        Window(
            content=FormattedTextControl(lambda: _render_column(1)),
            height=Dimension.exact(PAGE_SIZE + 1),
        ),
        title="Недавние",
    )

    input_frame = Frame(
        Window(
            content=BufferControl(buffer=input_buffer),
            height=Dimension.exact(1),
        ),
        title="Введите @username или ID (поиск / автодополнение)",
    )

    hint_bar = Window(
        content=FormattedTextControl(_render_autocomplete_hint),
        height=Dimension.exact(1),
    )

    root_container = HSplit(
        [
            VSplit([left_frame, right_frame], padding=1),
            input_frame,
            hint_bar,
        ]
    )

    style = Style.from_dict(
        {
            "frame.border": "ansicyan",
            "frame.label": "bold ansicyan",
            "selected": "bg:ansicyan fg:ansiblack bold",
            "item": "ansiwhite",
            "muted": "ansibrightblack",
            "hint": "ansibrightblack",
            "accent": "ansigreen bold",
        }
    )

    app: Application[None] = Application(
        layout=Layout(root_container),
        key_bindings=kb,
        style=style,
        full_screen=False,
        mouse_support=False,
    )

    await app.run_async()
    return state["result"]
