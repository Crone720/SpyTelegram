"""Automated verification tests for SpyTelegram."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from autostart import get_autostart_platform_label
from database import Database
from exporter import export_html, export_json, export_txt
from ipc import DaemonIPCClient, DaemonIPCServer
from mtproxy import (
    build_fake_tls_client_hello,
    configure_mtproxy,
    parse_mtproxy_link,
    parse_mtproxy_secret,
)
from proxy_checker import check_proxy
from proxy_picker import ping_color_class, ping_rich_markup, scheme_tag
from status_formatter import format_user_status, should_notify_online
from target_picker import filter_targets
from tracker import (
    build_proxy_config,
    create_pyrogram_client,
    detect_profile_events,
    parse_target_input,
)
from tray import generate_tray_ico

class FakeStatus(Enum):
    ONLINE = 1
    OFFLINE = 2
    RECENTLY = 3
    LAST_WEEK = 4
    LAST_MONTH = 5
    LONG_AGO = 6

async def run_tests() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        db = Database(tmp_path / "test.db")
        await db.init()

        s = await db.get_all_settings()
        assert s["log_limit"] == "15"
        assert s["check_interval"] == "30"
        assert s["event_online"] == "1"
        assert s["event_new_gifts"] == "1"
        assert s["event_hidden_gifts"] == "1"
        assert s["event_new_story"] == "1"
        assert s["event_avatar_change"] == "1"
        assert s["event_bio_change"] == "1"

        await db.set_setting("log_limit", 30)
        await db.set_setting("check_interval", 10)
        await db.set_setting("api_id", "123456")
        await db.set_setting("api_hash", "0123456789abcdef0123456789abcdef")
        await db.set_setting("notifications_enabled", "1")
        assert await db.get_setting("check_interval") == "10"

        now = datetime(2026, 12, 3, 16, 30, 45)
        st_online = format_user_status(SimpleNamespace(status=FakeStatus.ONLINE), now=now)
        assert st_online.text == "В сети" and st_online.is_online is True

        st_recent = format_user_status(SimpleNamespace(status=FakeStatus.RECENTLY), now=now)
        assert st_recent.text == "Был недавно" and st_recent.is_online is False

        st_1m = format_user_status(
            SimpleNamespace(status=FakeStatus.OFFLINE, last_online_date=now - timedelta(minutes=1)),
            now=now,
        )
        assert st_1m.text == "Был 1 минуту назад", st_1m.text

        await db.upsert_target(42, "durov", "Pavel Durov", is_permanent=True)
        await db.upsert_target(99, "alice", "Alice", is_permanent=False)
        perm = await db.get_permanent_targets()
        recent = await db.get_recent_targets()
        assert len(perm) == 1 and perm[0]["user_id"] == 42
        assert len(recent) == 2

        assert len(filter_targets(recent, "@dur")) == 1
        assert len(filter_targets(recent, "99")) == 1
        assert len(filter_targets(recent, "zzz")) == 0

        await db.add_log(42, "durov", "Pavel Durov", "online", "В сети", True, check_dt=now)
        await db.add_log(
            42, "durov", "Pavel Durov", "avatar_change", "Смена аватарки", False, check_dt=now
        )
        last_online = await db.get_last_log(42)
        assert last_online is not None and last_online["is_online"] == 1
        assert should_notify_online(True, True, last_online) is False

        await db.save_snapshot(
            user_id=42,
            bio="Old bio",
            photo_id="photo_1",
            story_ids=[10],
            visible_gift_ids=["g1:star", "g2:rose"],
        )
        snap = await db.get_snapshot(42)
        events = detect_profile_events(
            prev_snapshot=snap,
            curr_bio="New bio!",
            curr_photo_id="photo_2",
            curr_story_ids=[10, 11],
            curr_gift_ids=["g1:star", "g3:crown"],
            settings=await db.get_all_settings(),
        )
        codes = {c for c, _ in events}
        assert codes == {"avatar_change", "bio_change", "new_story", "new_gift", "hidden_gift"}, codes

        disabled_settings = dict(await db.get_all_settings(), event_bio_change="0", event_hidden_gifts="0")
        events_filtered = detect_profile_events(
            prev_snapshot=snap,
            curr_bio="New bio!",
            curr_photo_id="photo_2",
            curr_story_ids=[10, 11],
            curr_gift_ids=["g1:star", "g3:crown"],
            settings=disabled_settings,
        )
        filtered_codes = {c for c, _ in events_filtered}
        assert "bio_change" not in filtered_codes and "hidden_gift" not in filtered_codes

        logs = await db.get_logs(limit=15, user_id=42)
        exp_dir = tmp_path / "exports"
        j_path = export_json(logs, exp_dir, "durov")
        t_path = export_txt(logs, exp_dir, "durov")
        h_path = export_html(logs, exp_dir, "durov")
        assert json.loads(j_path.read_text(encoding="utf-8"))["count"] == 2
        assert "16:30:45" in t_path.read_text(encoding="utf-8")
        assert "Смена аватарки" in h_path.read_text(encoding="utf-8")

        link = "tg://proxy?server=1.2.3.4&port=443&secret=ee" + ("ab" * 16) + b"google.com".hex()
        parsed = parse_mtproxy_link(link)
        assert parsed is not None and parsed[0] == "1.2.3.4" and parsed[1] == 443

        sec_normal = parse_mtproxy_secret("01" * 16)
        assert sec_normal.mode == "normal" and len(sec_normal.key) == 16

        sec_dd = parse_mtproxy_secret("dd" + "02" * 16)
        assert sec_dd.mode == "dd" and len(sec_dd.key) == 16

        sec_ee = parse_mtproxy_secret(parsed[2])
        assert sec_ee.mode == "ee" and sec_ee.domain == b"google.com"
        hello, client_rand = build_fake_tls_client_hello(sec_ee)
        assert hello[:3] == b"\x16\x03\x01" and len(client_rand) == 32 and len(hello) >= 512

        ok, msg, latency = await check_proxy("socks5", "127.0.0.1", 1, timeout=1.0)
        assert ok is False and latency is None and msg

        settings_mt = dict(
            await db.get_all_settings(),
            proxy_enabled="1",
            proxy_scheme="mtproto",
            proxy_host="1.2.3.4",
            proxy_port="443",
            proxy_secret="dd" + "02" * 16,
        )
        assert build_proxy_config(settings_mt) is None
        client_mt = create_pyrogram_client(settings_mt, tmp_path / "sessions")
        assert client_mt.api_id == 123456
        configure_mtproxy(None, None, None)

        assert get_autostart_platform_label() in ("Windows", "Linux (systemctl)", sys.platform)
        assert parse_target_input("@durov") == "durov"
        assert parse_target_input("123456789") == 123456789

        assert s["notification_sound"] == "1"
        await db.set_setting("notification_sound", "0")
        assert await db.get_setting("notification_sound") == "0"

        ico_file = generate_tray_ico(tmp_path / "test.ico")
        ico_bytes = ico_file.read_bytes()
        assert ico_bytes[:4] == b"\x00\x00\x01\x00" and len(ico_bytes) > 1000

        async def _handler(req):
            if req.get("cmd") == "ping":
                return {"ok": True, "bg_running": True, "permanent_count": 2}
            return {"ok": False}

        srv = DaemonIPCServer(tmp_path, _handler)
        await srv.start()
        try:
            cli = DaemonIPCClient(tmp_path)
            assert await cli.is_alive() is True
            resp = await cli.call("ping")
            assert resp == {"ok": True, "bg_running": True, "permanent_count": 2}
        finally:
            await srv.stop()
        assert not (tmp_path / "spy_telegram.daemon.json").exists()

        pid1 = await db.save_proxy("mtproto", "127.0.0.1", 1443, secret="dd" + "01" * 16, name="Local")
        pid2 = await db.save_proxy("socks5", "10.0.0.1", 1080)
        saved = await db.get_saved_proxies()
        assert len(saved) == 2
        activated = await db.activate_saved_proxy(pid1)
        assert activated is not None and activated["host"] == "127.0.0.1"
        assert await db.get_setting("proxy_enabled") == "1"
        assert await db.get_setting("proxy_scheme") == "mtproto"
        await db.delete_saved_proxy(pid2)
        assert len(await db.get_saved_proxies()) == 1

        assert scheme_tag("mtproto") == "MTProto"
        assert ping_color_class(True, 20.0) == ("20ms", "class:ping_good")
        assert ping_color_class(True, 500.0) == ("500ms", "class:ping_warn")
        assert ping_color_class(True, 6000.0) == ("6000ms", "class:ping_bad")
        assert ping_color_class(False, None) == ("Unavailable", "class:ping_bad")
        assert "green" in ping_rich_markup(True, 20.0)
        assert "dark_orange3" in ping_rich_markup(True, 500.0)
        assert "red" in ping_rich_markup(True, 6000.0)
        assert "Unavailable" in ping_rich_markup(False, None)

    print("ALL TESTS PASSED!")

if __name__ == "__main__":
    asyncio.run(run_tests())
