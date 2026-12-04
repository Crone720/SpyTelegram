"""Author & Support screen with side-by-side compact Unicode QR codes."""

from __future__ import annotations

import qrcode
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

AUTHOR_GITHUB_URL = "https://github.com/Crone720"
PROJECT_GITHUB_URL = "https://github.com/Crone720/SpyTelegram"
CHANNEL_URL = "https://t.me/laguna_vkripa"

XROCKET_URL = "https://t.me/xrocket?start=inv_8lGYV0lps4rBVjq"
CRYPTOBOT_URL = "https://t.me/send?start=IV6HHjjxRRj1"

VPS_URL = "https://t.me/nodehost_bot?start=638"
PROXY_URL = "https://t.me/FoxyProxyShopBot?start=r_40801536"

def render_compact_qr(data: str) -> str:
    """Render a compact terminal QR code using Unicode half-blocks (2 rows per line)."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=1,
        border=1,
    )
    qr.add_data(data)
    qr.make(fit=True)
    matrix = qr.get_matrix()

    lines: list[str] = []
    rows = len(matrix)
    cols = len(matrix[0]) if rows else 0

    for r in range(0, rows, 2):
        row_chars: list[str] = []
        top_row = matrix[r]
        bot_row = matrix[r + 1] if r + 1 < rows else [False] * cols
        for c in range(cols):
            top = top_row[c]
            bot = bot_row[c]
            if top and bot:
                row_chars.append(" ")
            elif top and not bot:
                row_chars.append("▄")
            elif not top and bot:
                row_chars.append("▀")
            else:
                row_chars.append("█")
        lines.append("".join(row_chars))
    return "\n".join(lines)

def _qr_pair_table(
    left_title: str,
    left_url: str,
    right_title: str,
    right_url: str,
) -> Table:
    """Render two QR codes side-by-side (1 2 horizontally) with clickable links below."""
    left_qr = render_compact_qr(left_url)
    right_qr = render_compact_qr(right_url)

    left_panel = Panel.fit(
        f"[white]{left_qr}[/white]\n"
        f"[cyan][link={left_url}]{left_url}[/link][/cyan]",
        title=f"[bold]{left_title}[/bold]",
        border_style="bright_black",
    )
    right_panel = Panel.fit(
        f"[white]{right_qr}[/white]\n"
        f"[cyan][link={right_url}]{right_url}[/link][/cyan]",
        title=f"[bold]{right_title}[/bold]",
        border_style="bright_black",
    )

    grid = Table.grid(padding=(0, 2))
    grid.add_column()
    grid.add_column()
    grid.add_row(left_panel, right_panel)
    return grid

def render_author_screen(console: Console) -> None:
    """Display the [4] Автор One-Page screen with side-by-side QR codes and clickable links."""
    console.clear()
    console.print("[bold cyan]=== Автор и Поддержка ===[/bold cyan]\n")

    console.print("[bold]Поддержка проекта (Донат):[/bold]")
    console.print(
        _qr_pair_table(
            "1. Xrocket",
            XROCKET_URL,
            "2. Crypto Bot",
            CRYPTOBOT_URL,
        )
    )

    console.print("\n[bold]Рекомендуемые сервисы (VPS / Proxy):[/bold]")
    console.print(
        _qr_pair_table(
            "1. VPS (NodeHost)",
            VPS_URL,
            "2. Proxy (FoxyProxy)",
            PROXY_URL,
        )
    )

    console.print("\n[bold]Ссылки автора:[/bold]")
    console.print(
        f"  • GitHub автора:   [cyan][link={AUTHOR_GITHUB_URL}]{AUTHOR_GITHUB_URL}[/link][/cyan]"
    )
    console.print(
        f"  • GitHub проекта:  [cyan][link={PROJECT_GITHUB_URL}]{PROJECT_GITHUB_URL}[/link][/cyan]"
    )
    console.print(
        f"  • Telegram-канал:  [cyan][link={CHANNEL_URL}]t.me/laguna_vkripa[/link][/cyan]"
    )
