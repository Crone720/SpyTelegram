"""Cross-platform autostart management (Windows Registry & Linux systemd user service)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_VALUE_NAME = "SpyTelegram"
SYSTEMD_SERVICE_NAME = "spytelegram.service"

def get_autostart_platform_label() -> str:
    if sys.platform == "win32":
        return "Windows"
    if sys.platform.startswith("linux"):
        return "Linux (systemctl)"
    return sys.platform

def _systemd_unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / SYSTEMD_SERVICE_NAME

def _is_linux_autostart_enabled() -> bool:
    unit = _systemd_unit_path()
    if not unit.exists():
        return False
    try:
        res = subprocess.run(
            ["systemctl", "--user", "is-enabled", SYSTEMD_SERVICE_NAME],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return res.returncode == 0 and res.stdout.strip() == "enabled"
    except Exception:
        return unit.exists()

def _enable_linux_autostart(script_path: Path) -> tuple[bool, str]:
    unit_path = _systemd_unit_path()
    unit_path.parent.mkdir(parents=True, exist_ok=True)
    exec_cmd = f'"{sys.executable}" "{script_path.resolve()}" --autostart'
    workdir = str(script_path.resolve().parent)

    unit_content = f"""[Unit]
Description=SpyTelegram Background Tracker
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory={workdir}
ExecStart={exec_cmd}
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
"""
    try:
        unit_path.write_text(unit_content, encoding="utf-8")
        subprocess.run(
            ["systemctl", "--user", "daemon-reload"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        subprocess.run(
            ["systemctl", "--user", "enable", "--now", SYSTEMD_SERVICE_NAME],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return True, f"Добавлено в автозагрузку Linux (systemctl --user): {unit_path}"
    except FileNotFoundError:
        return False, "systemctl не найден в системе."
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or exc.stdout or str(exc)).strip()
        return False, f"Ошибка systemctl: {err}"
    except OSError as exc:
        return False, f"Не удалось создать unit-файл: {exc}"

def _disable_linux_autostart() -> tuple[bool, str]:
    unit_path = _systemd_unit_path()
    try:
        subprocess.run(
            ["systemctl", "--user", "disable", "--now", SYSTEMD_SERVICE_NAME],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if unit_path.exists():
            unit_path.unlink()
        subprocess.run(
            ["systemctl", "--user", "daemon-reload"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return True, "Удалено из автозагрузки Linux (systemctl --user)."
    except Exception as exc:
        return False, f"Не удалось удалить из автозагрузки Linux: {exc}"

def is_autostart_enabled() -> bool:
    """Check whether SpyTelegram is registered in OS startup (Windows or Linux)."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ
            ) as key:
                winreg.QueryValueEx(key, APP_VALUE_NAME)
                return True
        except (FileNotFoundError, OSError):
            return False

    if sys.platform.startswith("linux"):
        return _is_linux_autostart_enabled()

    return False

def enable_autostart(script_path: str | Path) -> tuple[bool, str]:
    """Add SpyTelegram (--autostart) to Windows Registry or Linux systemd user unit."""
    resolved = Path(script_path).resolve()

    if sys.platform == "win32":
        exe_path = Path(sys.executable)
        pythonw = exe_path.with_name("pythonw.exe")
        runner = pythonw if pythonw.exists() else exe_path
        command = f'"{runner}" "{resolved}" --autostart'
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.SetValueEx(key, APP_VALUE_NAME, 0, winreg.REG_SZ, command)
            return True, f"Добавлено в автозагрузку Windows: {command}"
        except OSError as exc:
            return False, f"Не удалось добавить в автозагрузку Windows: {exc}"

    if sys.platform.startswith("linux"):
        return _enable_linux_autostart(resolved)

    return False, f"Автозагрузка не поддерживается на ОС: {sys.platform}"

def disable_autostart() -> tuple[bool, str]:
    """Remove SpyTelegram from Windows Registry or Linux systemd user unit."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, APP_VALUE_NAME)
            return True, "Удалено из автозагрузки Windows."
        except FileNotFoundError:
            return True, "Запись в автозагрузке Windows уже отсутствует."
        except OSError as exc:
            return False, f"Не удалось удалить из автозагрузки Windows: {exc}"

    if sys.platform.startswith("linux"):
        return _disable_linux_autostart()

    return False, f"Автозагрузка не поддерживается на ОС: {sys.platform}"
