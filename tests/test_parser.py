"""Проверки без Telegram и сети: python -m unittest discover tests"""

import asyncio
import json
import sys
import tempfile
import time
import types as pytypes
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Тестовый config вместо настоящего, чтобы не трогать рабочие ключи и сессии.
fake_config = pytypes.ModuleType("config")
fake_config.API_ID = 1
fake_config.API_HASH = "x"
fake_config.BOT_TOKEN = "1:test"
fake_config.MY_CHAT_IDS = [42]
fake_config.ACCOUNTS = [{"name": "a", "session": "test_a"}, {"name": "b", "session": "test_b"}]
sys.modules["config"] = fake_config

import main  # noqa: E402
from pyrogram import raw  # noqa: E402
from pyrogram.errors import AuthKeyUnregistered, FloodWait  # noqa: E402
from storage import Storage  # noqa: E402


def buttons(screen):
    return [b.callback_data for row in screen[1].inline_keyboard for b in row]


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = main.store = Storage(self.dir / "t.db")
        self.addCleanup(self.store.close)
        main.known_ids.clear()
        main.known_names.clear()
        main.recent_usernames.clear()
        main.stats.clear()
        main.running.set()
        main.candidates = asyncio.Queue(maxsize=main.QUEUE_MAX)
        main.active_account = None
        main.ACCOUNTS_STATE_FILE = self.dir / "state.json"
        for acc in main.accounts:
            acc.started, acc.need_login, acc.blocked_until = True, False, 0.0

    def fill(self, count, prefix="user"):
        for i in range(count):
            self.store.add_seller(f"{prefix}{i}", f"{prefix}{i}", f"https://t.me/nft/X-{i}", "Lol Pop", 1)

    def shown(self):
        return [r["username"] for r in self.store.batch_items(self.store.current_batch(10))]


class Viewing(Base):
    def test_everyone_is_shown_exactly_once(self):
        self.fill(25)
        seen = []
        while (batch := self.store.current_batch(10)) is not None:
            seen += self.shown()
            main.handle_action(f"done:{batch}")
        self.assertEqual(len(seen), 25)
        self.assertEqual(len(set(seen)), 25)
        self.assertIn("Новых пока нет", main.handle_action("new")[0][0])

    def test_open_batch_is_stable_when_new_sellers_arrive(self):
        self.fill(3)
        before = self.shown()
        self.fill(5, "late")
        self.assertEqual(self.shown(), before)
        main.handle_action(f"done:{self.store.current_batch(10)}")
        self.assertEqual(self.store.count_new(), 5)

    def test_double_tap_does_not_skip_a_batch(self):
        self.fill(30)
        first = self.store.current_batch(10)
        main.handle_action(f"done:{first}")
        second = self.shown()
        _, toast = main.handle_action(f"done:{first}")
        self.assertEqual(self.shown(), second)
        self.assertEqual(self.store.count_new(), 20)
        self.assertTrue(toast)

    def test_undo_goes_back_step_by_step(self):
        self.fill(30)
        first = self.shown()
        main.handle_action(f"done:{self.store.current_batch(10)}")
        second = self.shown()
        main.handle_action(f"done:{self.store.current_batch(10)}")
        self.shown()
        main.handle_action("undo")
        self.assertEqual(self.shown(), second)
        main.handle_action("undo")
        self.assertEqual(self.shown(), first)
        self.assertEqual(self.store.count_new(), 30)
        self.assertFalse(self.store.has_closed_batch())

    def test_stars_survive_viewing(self):
        self.fill(12)
        batch = self.store.current_batch(10)
        seller = self.store.batch_items(batch)[0]
        main.handle_action(f"star:{seller['id']}:new")
        main.handle_action(f"done:{batch}")
        self.assertIn(seller["username"], main.handle_action("starred:0")[0][0])
        main.handle_action(f"star:{seller['id']}:0")
        self.assertEqual(self.store.count_starred(), 0)

    def test_screens_fit_telegram_limits(self):
        for i in range(40):
            self.store.add_seller(i, f"u{i:031d}", "https://t.me/nft/KhabibsPapakha-123456", "Khabib's Papakha", 2)
        self.store.db.execute("UPDATE sellers SET starred = 1")
        for action in ("menu", "new", "starred:1", "status", "start_scan"):
            screen, _ = main.handle_action(action)
            self.assertLessEqual(len(screen[0]), 4096)
            self.assertTrue(all(len(b.encode()) <= 64 for b in buttons(screen)))

    def test_pause_is_remembered(self):
        main.handle_action("pause")
        self.assertFalse(main.running.is_set())
        self.assertEqual(self.store.get_meta("paused"), "1")
        main.handle_action("resume")
        self.assertTrue(main.running.is_set())


class History(Base):
    def test_legacy_import_happens_once(self):
        (self.dir / "reported_sellers.json").write_text('["1", "2"]')
        (self.dir / "reported_usernames.json").write_text('["Old"]')
        (self.dir / "pending_results.json").write_text('{"p": ["@Pend", "u", "Lol Pop", 1]}')
        self.store.import_legacy(self.dir)
        self.store.import_legacy(self.dir)
        self.assertEqual(self.store.known_ids(), {"1", "2"})
        self.assertEqual(self.store.known_names(), {"old", "pend"})
        self.assertEqual(self.shown(), ["Pend"])

    def test_broken_history_is_not_ignored(self):
        (self.dir / "reported_sellers.json").write_text("[broken")
        with self.assertRaises(ValueError):
            self.store.import_legacy(self.dir)
        self.assertEqual(self.store.get_meta("legacy_imported"), "")


def event(username, name="Ivan", collection="LolPop"):
    return json.dumps({
        "type": "live", "event": {"market": "telegram"},
        "card": {"collection": collection, "slug": "LolPop-1", "listing": {},
                 "owner": {"kind": "user", "username": username, "name": name}},
    })


class Feed(Base):
    def test_filters_and_duplicates(self):
        main.known_names.add("known")
        for payload in (event("Fresh"), event("fresh"), event("Known"), event("x", collection="Other"),
                        event("cn", name="王伟"), "garbage"):
            main.handle_event(payload)
        self.assertEqual(main.candidates.qsize(), 1)
        self.assertEqual(main.candidates.get_nowait(), ("Fresh", "https://t.me/nft/LolPop-1", "Lol Pop"))
        self.assertIn("cn", self.store.known_names())

    def test_full_queue_drops_oldest(self):
        main.candidates = asyncio.Queue(maxsize=2)
        for name in ("one", "two", "three"):
            main.handle_event(event(name))
        self.assertEqual([main.candidates.get_nowait()[0] for _ in range(2)], ["two", "three"])
        self.assertNotIn("one", main.recent_usernames)


def profile(level, user_id=7):
    user = pytypes.SimpleNamespace(id=user_id, phone=None, usernames=[], first_name="Ivan", last_name=None)
    rating = pytypes.SimpleNamespace(level=level)
    return pytypes.SimpleNamespace(users=[user], full_user=pytypes.SimpleNamespace(stars_rating=rating))


class Checking(Base):
    def clients(self, a, b=None, level=1):
        for acc, result in zip(main.accounts, (a, b)):
            acc.client = mock.Mock()
            acc.client.resolve_peer = mock.AsyncMock(side_effect=result)
            acc.client.invoke = mock.AsyncMock(return_value=profile(level))

    peer = raw.types.InputPeerUser(user_id=7, access_hash=1)

    async def test_good_seller_is_saved(self):
        self.clients([self.peer])
        await main.check_candidate("Good", "url", "Lol Pop")
        self.assertEqual(self.shown(), ["Good"])
        self.assertIn("7", main.known_ids)

    async def test_high_level_is_rejected_forever(self):
        self.clients([self.peer], level=9)
        await main.check_candidate("Rich", "url", "Lol Pop")
        self.assertEqual(self.store.count_new(), 0)
        self.assertIn("rich", self.store.known_names())

    async def test_temporary_error_is_not_forever(self):
        self.clients([OSError("net")])
        await main.check_candidate("Later", "url", "Lol Pop")
        self.assertNotIn("later", self.store.known_names())

    async def test_flood_switches_account(self):
        self.clients([FloodWait(5000)], [self.peer])
        await main.check_candidate("Good", "url", "Lol Pop")
        self.assertEqual(self.shown(), ["Good"])
        self.assertGreater(main.accounts[0].blocked_until, time.time() + 4000)

    async def test_logged_out_account_is_replaced(self):
        self.clients([AuthKeyUnregistered()], [self.peer])
        await main.check_candidate("Good", "url", "Lol Pop")
        self.assertEqual(self.shown(), ["Good"])
        self.assertTrue(main.accounts[0].need_login)

    async def test_waits_when_all_accounts_are_busy(self):
        self.clients([self.peer])
        for acc in main.accounts:
            acc.blocked_until = time.time() + 0.2
        with mock.patch.object(main, "ACCOUNTS_BUSY_SLEEP", 0.05):
            await main.check_candidate("Good", "url", "Lol Pop")
        self.assertEqual(self.shown(), ["Good"])


class Reminder(Base):
    async def test_once_a_day(self):
        self.fill(main.REMIND_FROM)
        with mock.patch.object(main, "notify_chats", mock.AsyncMock(return_value=True)) as notify:
            await main.remind_if_needed()
            await main.remind_if_needed()
        self.assertEqual(notify.await_count, 1)


class Login(Base):
    async def test_session_without_login_does_not_ask_for_phone(self):
        acc = main.Account({"name": "new", "session": "test_new"})
        acc.started = False
        acc.client.connect = mock.AsyncMock(return_value=False)
        acc.client.disconnect = mock.AsyncMock()
        await acc.start()
        self.assertTrue(acc.need_login)


if __name__ == "__main__":
    unittest.main()
