"""Log exporters for JSON, TXT, and interactive HTML formats."""

from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any

GITHUB_REPO_URL = "https://github.com/Crone720/SpyTelegram"
XROCKET_URL = "https://t.me/xrocket?start=inv_8lGYV0lps4rBVjq"
CRYPTOBOT_URL = "https://t.me/send?start=IV6HHjjxRRj1"
CHANNEL_URL = "https://t.me/laguna_vkripa"

REPORT_TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "report.html"

def _build_filename(export_dir: Path, label: str, ext: str) -> Path:
    export_dir.mkdir(parents=True, exist_ok=True)
    safe_label = "".join(
        ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in label
    ).strip("_")
    safe_label = safe_label or "all"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return export_dir / f"spytelegram_{safe_label}_{stamp}.{ext}"

def export_json(logs: list[dict[str, Any]], export_dir: Path, label: str = "all") -> Path:
    out_path = _build_filename(export_dir, label, "json")
    payload = {
        "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(logs),
        "logs": logs,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path

def export_txt(logs: list[dict[str, Any]], export_dir: Path, label: str = "all") -> Path:
    out_path = _build_filename(export_dir, label, "txt")
    lines = [
        f"SpyTelegram Export — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"Всего записей: {len(logs)}",
        "-" * 72,
    ]
    for row in logs:
        user_ref = f"@{row['username']}" if row.get("username") else f"ID:{row['user_id']}"
        display = row.get("display_name") or ""
        name_part = f"{display} ({user_ref})" if display else user_ref
        lines.append(
            f"[{row['check_date']} {row['check_time']}] {name_part} — {row['status_text']}"
        )
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path

def export_html(logs: list[dict[str, Any]], export_dir: Path, label: str = "all") -> Path:
    out_path = _build_filename(export_dir, label, "html")
    exported_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    normalized_logs: list[dict[str, Any]] = []
    for row in logs:
        uname = str(row.get("username") or "").strip()
        uid = str(row.get("user_id") or "")
        user_ref = f"@{uname}" if uname else f"ID:{uid}"
        normalized_logs.append(
            {
                "id": row.get("id", 0),
                "date": str(row.get("check_date") or ""),
                "time": str(row.get("check_time") or ""),
                "display": str(row.get("display_name") or user_ref),
                "username": user_ref,
                "uid": uid,
                "code": str(row.get("status_code") or "unknown"),
                "text": str(row.get("status_text") or ""),
            }
        )

    logs_json = json.dumps(normalized_logs, ensure_ascii=False).replace("</", "<\\/")
    template = REPORT_TEMPLATE_PATH.read_text(encoding="utf-8")

    replacements = {
        "{{TITLE}}": html.escape(label),
        "{{EXPORTED_AT}}": html.escape(exported_at),
        "{{GITHUB_REPO_URL}}": GITHUB_REPO_URL,
        "{{CHANNEL_URL}}": CHANNEL_URL,
        "{{XROCKET_URL}}": XROCKET_URL,
        "{{CRYPTOBOT_URL}}": CRYPTOBOT_URL,
        "{{LOGS_JSON}}": logs_json,
    }
    rendered = template
    for token, value in replacements.items():
        rendered = rendered.replace(token, value)

    out_path.write_text(rendered, encoding="utf-8")
    return out_path
