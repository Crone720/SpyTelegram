"""Windows toast notification helper for SpyTelegram."""

from __future__ import annotations

import subprocess
import sys

def send_windows_notification(title: str, message: str, sound: bool = True) -> bool:
    """Display a Windows toast notification. Returns True on success."""
    if sys.platform != "win32":
        return False

    try:
        from winotify import Notification, audio

        toast = Notification(
            app_id="SpyTelegram",
            title=title,
            msg=message,
            duration="short",
        )
        if sound:
            toast.set_audio(audio.Default, loop=False)
        toast.show()
        return True
    except Exception:
        pass

    safe_title = title.replace("'", "''")
    safe_msg = message.replace("'", "''")
    silent_xml = (
        "$audio = $template.CreateElement('audio'); "
        "$audio.SetAttribute('silent', 'true'); "
        "$template.DocumentElement.AppendChild($audio) > $null; "
        if not sound
        else ""
    )
    ps_script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
        "ContentType = WindowsRuntime] > $null; "
        "$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
        "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
        "$textNodes = $template.GetElementsByTagName('text'); "
        f"$textNodes.Item(0).AppendChild($template.CreateTextNode('{safe_title}')) > $null; "
        f"$textNodes.Item(1).AppendChild($template.CreateTextNode('{safe_msg}')) > $null; "
        f"{silent_xml}"
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($template); "
        "$notifier = [Windows.UI.Notifications.ToastNotificationManager]::"
        "CreateToastNotifier('SpyTelegram'); "
        "$notifier.Show($toast);"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            check=False,
            capture_output=True,
            timeout=5,
        )
        return True
    except Exception:
        return False
