"""
NFT Parser 3.0

Источник событий: WebSocket-лента 0351.app (выставления на Telegram-маркете).
Проверки профиля (+888, покупные username, имя CJK/арабское, Profile Level)
делает юзербот Kurigram (pyrogram) по найденному username.

Работает постоянно: находки складываются в results.db (storage.py),
а бот на aiogram показывает их пачками. Просмотренные больше не появляются.
"""

import asyncio
import datetime
import html
import json
import logging
import random
import re
import time
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import aiohttp
import websockets
from aiogram import Bot, Dispatcher, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions
from pyrogram import Client, raw
from pyrogram.errors import (
    AuthKeyDuplicated,
    FloodWait,
    Unauthorized,
    UsernameInvalid,
    UsernameNotOccupied,
)

import config
from storage import Storage

# ============================================================
# SETTINGS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

MY_CHAT_IDS = [int(x) for x in (getattr(config, "MY_CHAT_IDS", None) or [])]

O351_KEY = getattr(config, "O351_KEY", "")
WS_URL = "wss://0351.app/v1/ws"
KEY_PAGE_URL = "https://0351.app/live"  # siteKey лежит в HTML этой страницы

MAX_PROFILE_LEVEL = int(getattr(config, "MAX_PROFILE_LEVEL", 2))

# Сколько продавцов показывать за раз.
BATCH_SIZE = int(getattr(config, "BATCH_SIZE", 10))
# Напоминать, когда накопилось столько новых (не чаще раза в сутки). 0 = не напоминать.
REMIND_FROM = int(getattr(config, "REMIND_FROM", 50))

# Пауза между запросами к Telegram (resolve username + GetFullUser).
REQUEST_DELAY_MIN = 2.5
REQUEST_DELAY_MAX = 4.0

# Лимит поисков по username на один аккаунт в сутки. Когда он исчерпан,
# бот переключается на следующий аккаунт из ACCOUNTS (config.py).
# 0 = без лимита: аккаунт работает, пока Telegram не даст FloodWait.
ACCOUNT_DAILY_LIMIT = int(getattr(config, "ACCOUNT_DAILY_LIMIT", 0))


def limit_suffix() -> str:
    return f"/{ACCOUNT_DAILY_LIMIT}" if ACCOUNT_DAILY_LIMIT > 0 else ""

# FloodWait до этого значения (сек) просто пережидаем на том же аккаунте;
# больше — блокируем аккаунт и переключаемся на следующий.
MAX_SHORT_FLOOD = 60

# Максимальная очередь на проверку. При переполнении выбрасываем самых старых.
QUEUE_MAX = 500

# Через сколько секунд снова пробовать username, который не удалось проверить.
RETRY_AFTER = 6 * 3600
# Как часто смотреть, не освободился ли аккаунт, и пробовать поднять упавшие.
ACCOUNTS_BUSY_SLEEP = 30
ACCOUNT_RETRY_EVERY = 600
# Лента молчит столько секунд — считаем соединение мёртвым и переподключаемся.
WS_SILENCE_TIMEOUT = 600

DAY = 24 * 3600

DB_FILE = BASE_DIR / "results.db"
ACCOUNTS_STATE_FILE = BASE_DIR / "accounts_state.json"  # расход лимитов и блокировки

_DEFAULT_TARGET_GIFTS = [
    "B-day Candle", "Berry Box", "Big Year", "Bow Tie", "Bunny Muffin",
    "Candle Lamp", "Candy Cane", "Chill Flame",
    "Clover Pin", "Cookie Heart", "Crystal Ball", "Cupid Charm", "Desk Calendar",
    "Easter Egg", "Electric Skull", "Eternal Candle", "Eternal Rose",
    "Evil Eye", "Faith Amulet", "Fine Pen", "Fresh Socks",
    "Hanging Star", "Happy Brownie", "Hex Pot", "Holiday Drink",
    "Homemade Cake", "Hypno Lollipop", "I love you", "Ice Cream",
    "Ice Cream Scoops", "Input Key", "Instant Ramen", "Ionic Dryer",
    "Jack in the Box", "Jelly Bunny", "Jester Hat", "Jingle Bells",
    "Jolly Chimp", "Joyful Bundle", "Khabib's Papakha", "Kissed Frog",
    "Kitty Medallion", "Liberty Figure", "Light Sword", "Lol Pop",
    "Loot Bag", "Love Candle", "Love Potion",
    "Low Rider", "Lunar Snake", "Lush Bouquet", "Mad Pumpkin", "Mirage Lamp",
    "Money Pot", "Mood Pack", "Moon Pendant", "Mousse Cake", "Neko Helmet",
    "Pool Float", "Pretty Posy", "Rare Bird", "Record Player",
    "Restless Jar", "Roses", "Sakura Flower", "Santa Hat", "Sharp Tongue",
    "Skull Flower", "Sky Stilettos", "Sleigh Bell", "Snake Box",
    "Snoop Cigar", "Snoop Dogg", "Snow Globe", "Snow Mittens",
    "Spiced Wine", "Spring Basket", "Spy Agaric", "Star Notepad",
    "Stellar Rocket", "Surge Board", "Swag Bag",
]

TARGET_GIFTS = list(getattr(config, "TARGET_GIFTS", _DEFAULT_TARGET_GIFTS))


def normalize_collection(value: object) -> str:
    """'Lol Pop' и 'LolPop' -> 'lolpop'; "Khabib's Papakha" -> 'khabibspapakha'."""
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


# нормализованное имя -> красивое имя из списка
TARGET_NORMS: Dict[str, str] = {normalize_collection(g): g for g in TARGET_GIFTS}

# ============================================================
# LOGGING / CLIENTS
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

bot = Bot(token=config.BOT_TOKEN)
dp = Dispatcher()

# ============================================================
# STATE
# ============================================================

store: Storage  # открывается в main()

# Очередь на проверку: (username, url, gift_name)
candidates: "asyncio.Queue[Tuple[str, str, str]]" = asyncio.Queue(maxsize=QUEUE_MAX)

# Мониторинг работает, пока событие установлено; кнопка «Пауза» его снимает.
running = asyncio.Event()

# Актуальный ключ 0351 (обновляется с сайта, запасной вариант: config.py).
site_key: str = O351_KEY

# Кого больше не проверяем: уже найденные и отсеянные (копия из базы).
known_ids: Set[str] = set()    # Telegram ID
known_names: Set[str] = set()  # username в нижнем регистре

# Уже в очереди или недавно проверялись: username -> когда можно снова.
recent_usernames: Dict[str, float] = {}

stats: Counter = Counter()  # с момента запуска
started_at = time.time()
last_event_at = 0.0


def remember_name(key: str) -> None:
    known_names.add(key)
    store.add_known_name(key)


async def notify_chats(text: str, markup: Optional[InlineKeyboardMarkup] = None) -> bool:
    """True, если сообщение дошло хотя бы в один чат."""
    delivered = False
    for chat_id in MY_CHAT_IDS:
        try:
            await bot.send_message(chat_id, text, reply_markup=markup)
            delivered = True
        except Exception as exc:
            logger.error("Не удалось отправить уведомление в %s: %s", chat_id, exc)
    return delivered


# ============================================================
# ACCOUNTS (несколько юзерботов с переключением)
# ============================================================


def _today() -> str:
    return datetime.date.today().isoformat()


def _fmt_wait(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600} ч {seconds % 3600 // 60} мин"


class NeedLogin(Exception):
    """Сессия недействительна, нужен вход через login_accounts.py."""


class Account:
    def __init__(self, cfg: dict):
        session = cfg["session"]
        self.name: str = cfg.get("name") or session
        self.client = Client(
            session,
            api_id=cfg.get("api_id", config.API_ID),
            api_hash=cfg.get("api_hash", config.API_HASH),
            lang_code="ru",
            workdir=BASE_DIR,
            no_updates=True,  # входящие сообщения аккаунтов не нужны, не обрабатываем их круглосуточно
        )
        self.client.authorize = self._no_interactive_login
        self.started = False
        self.need_login = False
        self.error: Optional[str] = None
        self.used = 0
        self.used_date = _today()
        self.blocked_until = 0.0

    @staticmethod
    async def _no_interactive_login():
        # На сервере некому ввести код, поэтому не ждём ввода, а сообщаем об ошибке.
        raise NeedLogin("нужен вход: login_accounts.py")

    async def start(self) -> None:
        try:
            await self.client.start()
            self.started = True
            self.error = None
            logger.info("✅ Аккаунт %s подключён", self.name)
        except (NeedLogin, Unauthorized, AuthKeyDuplicated) as exc:
            self.mark_logged_out(exc)
        except Exception as exc:
            self.error = str(exc)[:100] or type(exc).__name__
            logger.error("❌ Аккаунт %s не запустился: %s", self.name, self.error)

    def mark_logged_out(self, exc: Exception) -> None:
        self.started = False
        self.need_login = True
        logger.error("❌ Аккаунт %s: нужен повторный вход (%s)", self.name, exc)

    def _roll_day(self) -> None:
        if self.used_date != _today():
            self.used_date = _today()
            self.used = 0

    def available(self) -> bool:
        self._roll_day()
        return (
            self.started
            and time.time() >= self.blocked_until
            and (ACCOUNT_DAILY_LIMIT <= 0 or self.used < ACCOUNT_DAILY_LIMIT)
        )

    def reason(self) -> str:
        self._roll_day()
        if self.need_login:
            return "нужен повторный вход"
        if not self.started:
            return f"не запущен ({self.error or 'подключается'})"
        if time.time() < self.blocked_until:
            return f"FloodWait, ещё {_fmt_wait(self.blocked_until - time.time())}"
        if ACCOUNT_DAILY_LIMIT > 0 and self.used >= ACCOUNT_DAILY_LIMIT:
            return f"дневной лимит {ACCOUNT_DAILY_LIMIT} исчерпан (сбросится в полночь)"
        return "доступен"

    def count_resolve(self) -> None:
        self._roll_day()
        self.used += 1
        save_accounts_state()

    def block(self, seconds: float) -> None:
        self.blocked_until = time.time() + seconds
        save_accounts_state()


def _accounts_config() -> List[dict]:
    raw_cfg = getattr(config, "ACCOUNTS", None)
    if raw_cfg:
        return list(raw_cfg)
    return [{"name": "main", "session": "nft_parser_session"}]


accounts: List[Account] = [Account(c) for c in _accounts_config()]
active_account: Optional[Account] = None


def load_accounts_state() -> None:
    if not ACCOUNTS_STATE_FILE.exists():
        return
    try:
        data = json.loads(ACCOUNTS_STATE_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.error("Не удалось прочитать %s: %s", ACCOUNTS_STATE_FILE, exc)
        return
    for acc in accounts:
        st = data.get(acc.name) or {}
        acc.used_date = st.get("date", _today())
        acc.used = int(st.get("used", 0))
        acc.blocked_until = float(st.get("blocked_until", 0.0))
        acc._roll_day()


def save_accounts_state() -> None:
    try:
        data = {
            a.name: {"date": a.used_date, "used": a.used, "blocked_until": a.blocked_until}
            for a in accounts
        }
        tmp = ACCOUNTS_STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(ACCOUNTS_STATE_FILE)
    except Exception as exc:
        logger.error("Ошибка сохранения %s: %s", ACCOUNTS_STATE_FILE, exc)


async def wait_for_account() -> Account:
    """Первый доступный аккаунт по порядку из ACCOUNTS. Если все заняты — ждёт."""
    global active_account
    waiting = False
    while True:
        for acc in accounts:
            if acc.available():
                if acc is not active_account:
                    logger.info("🔁 Работаю через аккаунт %s", acc.name)
                active_account = acc
                return acc
        if not waiting:
            waiting = True
            active_account = None
            logger.warning(
                "⏳ Свободных аккаунтов нет, жду: %s",
                "; ".join(f"{a.name}: {a.reason()}" for a in accounts),
            )
        await asyncio.sleep(ACCOUNTS_BUSY_SLEEP)


async def accounts_loop() -> None:
    """Поднимает аккаунты (не поднявшиеся — повторно) и сообщает о слетевшей сессии."""
    reported: Set[str] = set()
    while True:
        await asyncio.gather(
            *(a.start() for a in accounts if not a.started and not a.need_login)
        )
        for acc in accounts:
            if acc.need_login and acc.name not in reported:
                reported.add(acc.name)
                await notify_chats(
                    f"⚠️ Аккаунт {acc.name} вышел из Telegram. Чтобы он снова работал, "
                    "войди через login_accounts.py и перезапусти парсер."
                )
        await asyncio.sleep(ACCOUNT_RETRY_EVERY)


# ============================================================
# PROFILE FILTERS (из старого скрипта)
# ============================================================


def _is_cjk(char: str) -> bool:
    code = ord(char)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x2FA1F
    )


def _is_arabic(char: str) -> bool:
    code = ord(char)
    return (
        0x0600 <= code <= 0x06FF
        or 0x0750 <= code <= 0x077F
        or 0x0870 <= code <= 0x089F
        or 0x08A0 <= code <= 0x08FF
        or 0xFB50 <= code <= 0xFDFF
        or 0xFE70 <= code <= 0xFEFF
    )


def is_pure_cjk_or_arabic_name(first_name: object, last_name: object) -> bool:
    """True только если все буквы имени китайские/японские или все арабские."""
    name = f"{first_name or ''} {last_name or ''}".strip()
    letters = [c for c in name if c.isalpha()]
    if not letters:
        return False
    return all(_is_cjk(c) for c in letters) or all(_is_arabic(c) for c in letters)


def passes_profile_filters(user: object) -> Tuple[bool, Optional[str]]:
    """+888, покупные username, имя полностью CJK/арабское."""
    phone = getattr(user, "phone", None)
    if phone:
        digits = str(phone).replace(" ", "").replace("-", "").lstrip("+")
        if digits.startswith("888"):
            return False, "номер +888"

    extra = getattr(user, "usernames", None) or []
    if any(not bool(getattr(item, "editable", False)) for item in extra):
        return False, "покупной дополнительный username"

    if is_pure_cjk_or_arabic_name(
        getattr(user, "first_name", None), getattr(user, "last_name", None)
    ):
        return False, "имя полностью китайское/арабское"

    return True, None


# ============================================================
# TELEGRAM CHECK
# ============================================================


class Rejected(Exception):
    """Кандидат не подходит. persist=True — больше никогда не проверять."""

    def __init__(self, text: str, persist: bool = True):
        super().__init__(text)
        self.persist = persist


async def fetch_profile(acc: Account, username: str):
    """Поиск + GetFullUser ОДНИМ аккаунтом (access_hash у каждого аккаунта свой)."""
    acc.count_resolve()
    try:
        peer = await acc.client.resolve_peer(username)
    except (FloodWait, Unauthorized, AuthKeyDuplicated):
        raise
    except (UsernameNotOccupied, UsernameInvalid):
        raise Rejected("username не существует")
    except Exception as exc:
        raise Rejected(f"не удалось найти профиль ({exc})", persist=False)

    if not isinstance(peer, raw.types.InputPeerUser):
        raise Rejected("это не пользователь")

    user_id = peer.user_id
    if str(user_id) in known_ids:
        raise Rejected("уже был найден раньше")

    try:
        full = await acc.client.invoke(
            raw.functions.users.GetFullUser(
                id=raw.types.InputUser(user_id=peer.user_id, access_hash=peer.access_hash)
            )
        )
    except (FloodWait, Unauthorized, AuthKeyDuplicated):
        raise
    except Exception as exc:
        raise Rejected(f"GetFullUser не удался ({exc})", persist=False)

    user = next((u for u in (full.users or []) if getattr(u, "id", None) == user_id), None)
    if user is None:
        raise Rejected("профиль не вернулся", persist=False)
    return user_id, user, full


async def fetch_profile_any_account(username: str):
    """Проверяет профиль любым свободным аккаунтом, пережидая ограничения Telegram."""
    while True:
        acc = await wait_for_account()
        try:
            return await fetch_profile(acc, username)
        except FloodWait as exc:
            wait = int(exc.value) + 1
            if wait <= MAX_SHORT_FLOOD:
                logger.warning("[%s] FloodWait: жду %s сек.", acc.name, wait)
                await asyncio.sleep(wait)
            else:
                acc.block(wait)
                logger.warning("[%s] FloodWait: аккаунт занят на %s", acc.name, _fmt_wait(wait))
        except (Unauthorized, AuthKeyDuplicated) as exc:
            acc.mark_logged_out(exc)


def check_profile(user: object, full: object) -> int:
    """Возвращает Profile Level подходящего продавца, иначе Rejected."""
    ok, reason = passes_profile_filters(user)
    if not ok:
        raise Rejected(str(reason))

    rating = getattr(getattr(full, "full_user", None), "stars_rating", None)
    level = getattr(rating, "level", None)
    if level is None:
        raise Rejected("Profile Level не определён", persist=False)
    if int(level) > MAX_PROFILE_LEVEL:
        raise Rejected(f"Profile Level {level} > {MAX_PROFILE_LEVEL}")
    return int(level)


async def check_candidate(username: str, url: str, gift_name: str) -> None:
    key = username.lower()
    try:
        user_id, user, full = await fetch_profile_any_account(username)
        level = check_profile(user, full)
    except Rejected as rej:
        stats["rejected"] += 1
        logger.info("   ↪️ @%s пропущен: %s", username, rej)
        if rej.persist:
            remember_name(key)
        return

    store.add_seller(user_id, username, url, gift_name, level)
    known_ids.add(str(user_id))
    known_names.add(key)
    logger.info("🆕 %s -> @%s | level=%s | %s", gift_name, username, level, url or "?")


async def candidate_worker() -> None:
    while True:
        username, url, gift_name = await candidates.get()
        if username.lower() in known_names:
            continue
        try:
            await asyncio.sleep(random.uniform(REQUEST_DELAY_MIN, REQUEST_DELAY_MAX))
            stats["checked"] += 1
            await check_candidate(username, url, gift_name)
        except Exception as exc:
            logger.exception("Ошибка проверки @%s: %s", username, exc)


# ============================================================
# 0351 WEBSOCKET
# ============================================================


def recently_seen(key: str) -> bool:
    """True, если username уже в очереди или недавно проверялся; иначе запоминает его."""
    now = time.time()
    if recent_usernames.get(key, 0) > now:
        return True
    if len(recent_usernames) > 5000:
        for old in [k for k, until in recent_usernames.items() if until <= now]:
            del recent_usernames[old]
    recent_usernames[key] = now + RETRY_AFTER
    return False


def handle_event(payload: str) -> None:
    global last_event_at
    try:
        msg = json.loads(payload)
    except ValueError:
        return

    if msg.get("type") != "live":
        return

    card = msg.get("card") or {}
    event = msg.get("event") or {}
    listing = card.get("listing") or {}
    stats["events"] += 1
    last_event_at = time.time()

    if (event.get("market") or listing.get("market")) != "telegram":
        return

    gift_name = TARGET_NORMS.get(normalize_collection(card.get("collection")))
    if gift_name is None:
        return

    owner = card.get("owner") or {}
    username = owner.get("username")
    if owner.get("kind") != "user" or not username:
        stats["hidden"] += 1
        return

    key = username.lower()
    if key in known_names or recently_seen(key):
        return

    # Дешёвая предпроверка имени по данным 0351 (точная проверка потом по профилю).
    if is_pure_cjk_or_arabic_name(owner.get("name"), None):
        stats["rejected"] += 1
        remember_name(key)
        return

    slug = card.get("slug")
    url = listing.get("url") or (f"https://t.me/nft/{slug}" if slug else "")

    if candidates.full():  # свежие выставления важнее старых
        dropped = candidates.get_nowait()[0]
        recent_usernames.pop(dropped.lower(), None)
        stats["dropped"] += 1
    candidates.put_nowait((username, url, gift_name))


async def fetch_site_key() -> Optional[str]:
    """Достаёт актуальный siteKey из HTML страницы /live."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
        ),
        "Accept-Language": "ru,en;q=0.8",
    }
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get(KEY_PAGE_URL) as resp:
                if resp.status != 200:
                    logger.warning("Страница %s вернула %s", KEY_PAGE_URL, resp.status)
                    return None
                text = await resp.text()
        match = re.search(r"o351_site_[A-Za-z0-9]+", text)
        return match.group(0) if match else None
    except Exception as exc:
        logger.warning("Не удалось получить ключ с сайта: %r", exc)
        return None


async def ws_session() -> None:
    """Одно подключение к ленте; выходит только с исключением."""
    async with websockets.connect(
        WS_URL,
        origin="https://0351.app",
        ping_interval=20,
        ping_timeout=20,
        max_size=2**22,
    ) as ws:
        await ws.send(json.dumps({"op": "auth", "key": site_key}))
        hello = await asyncio.wait_for(ws.recv(), 30)
        try:
            ok = json.loads(hello).get("type") == "hello"
        except (ValueError, AttributeError):
            ok = False
        if not ok:
            raise PermissionError(f"авторизация отклонена: {str(hello)[:200]}")

        logger.info("📡 Подключено к ленте 0351")
        stats["ws_connects"] += 1
        await ws.send(json.dumps({"op": "live", "kinds": ["listed"], "markets": ["telegram"]}))
        while True:
            handle_event(await asyncio.wait_for(ws.recv(), WS_SILENCE_TIMEOUT))


async def ws_listener() -> None:
    """Держит подключение к ленте. Никогда не сдаётся, только увеличивает паузы."""
    global site_key
    delay = 2
    auth_failures = 0
    while True:
        connects = stats["ws_connects"]
        try:
            await ws_session()
        except PermissionError as exc:
            auth_failures += 1
            logger.warning("0351: %s (попытка %s)", exc, auth_failures)
            fresh = await fetch_site_key()
            if fresh and fresh != site_key:
                logger.info("Ключ 0351 обновлён с сайта")
                site_key = fresh
                delay = 2
            if auth_failures == 5:
                await notify_chats(
                    "❌ Лента 0351 не принимает ключ, новых находок пока не будет. "
                    "Продолжаю пробовать сам; если не пройдёт, проверь siteKey на 0351.app/live."
                )
        except Exception as exc:
            logger.warning("0351 WS: %r, переподключаюсь", exc)
        if stats["ws_connects"] > connects:  # подключение было рабочим
            delay = 2
            auth_failures = 0
        await asyncio.sleep(delay)
        delay = min(delay * 2, 300)


# ============================================================
# UI
# ============================================================

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
Screen = Tuple[str, InlineKeyboardMarkup]


def button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def keyboard(*rows: List[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[row for row in rows if row])


MENU_ROW = [button("🏠 Меню", "menu")]


def fmt_ago(timestamp: float) -> str:
    minutes = max(0, int(time.time() - timestamp)) // 60
    if minutes < 1:
        return "только что"
    if minutes < 60:
        return f"{minutes} мин назад"
    if minutes < 24 * 60:
        return f"{minutes // 60} ч назад"
    return f"{minutes // (24 * 60)} дн назад"


def seller_line(index: int, row) -> str:
    star = "⭐ " if row["starred"] else ""
    line = (
        f"{index}. {star}@{html.escape(row['username'])} · {html.escape(row['gift'])}"
        f" · lvl {row['level']} · {fmt_ago(row['found_at'])}"
    )
    if row["url"]:
        line += f"\n{html.escape(row['url'])}"
    return line


def sellers_text(rows) -> str:
    return "\n\n".join(seller_line(i, row) for i, row in enumerate(rows, start=1))


def star_rows(rows, context: str) -> List[List[InlineKeyboardButton]]:
    """Номера под списком: нажатие добавляет в избранное или убирает."""
    buttons = [
        button(f"⭐ {i}" if row["starred"] else str(i), f"star:{row['id']}:{context}")
        for i, row in enumerate(rows, start=1)
    ]
    return [buttons[i:i + 5] for i in range(0, len(buttons), 5)]


def state_line() -> str:
    if not running.is_set():
        return "⏸ На паузе"
    if not any(a.available() for a in accounts):
        return "⏳ Нет свободных аккаунтов, жду"
    return "🟢 Работает"


def menu_screen() -> Screen:
    new = store.count_new()
    text = (
        f"📥 Новых: <b>{new}</b>   ⭐ Избранных: {store.count_starred()}\n"
        f"{state_line()}, за сутки +{store.count_found_since(time.time() - DAY)}"
    )
    toggle = button("⏸ Пауза", "pause") if running.is_set() else button("▶️ Продолжить", "resume")
    return text, keyboard(
        [button(f"👀 Смотреть новых ({new})", "new")],
        [button("⭐ Избранные", "starred:0"), button("📊 Статус", "status")],
        [toggle],
    )


def new_screen() -> Screen:
    undo = [button("↩️ Вернуть прошлую пачку", "undo")] if store.has_closed_batch() else []
    batch_id = store.current_batch(BATCH_SIZE)
    if batch_id is None:
        return "✅ Новых пока нет.", keyboard(undo, MENU_ROW)

    rows = store.batch_items(batch_id)
    text = (
        f"👀 <b>Новые продавцы</b>, осталось {store.count_new()}\n\n"
        + sellers_text(rows)
        + "\n\nНажми номер, чтобы добавить в ⭐"
    )
    return text, keyboard(
        *star_rows(rows, "new"),
        [button("✅ Просмотрел, дальше", f"done:{batch_id}")],
        undo,
        MENU_ROW,
    )


def starred_screen(page: int) -> Screen:
    total = store.count_starred()
    if not total:
        return "⭐ В избранном пока никого нет.", keyboard(MENU_ROW)
    pages = (total + BATCH_SIZE - 1) // BATCH_SIZE
    page = max(0, min(page, pages - 1))
    rows = store.starred_page(page, BATCH_SIZE)
    text = (
        f"⭐ <b>Избранные</b>: {total} (стр. {page + 1}/{pages})\n\n"
        + sellers_text(rows)
        + "\n\nНажми номер, чтобы убрать из избранного"
    )
    nav = []
    if page > 0:
        nav.append(button("◀️", f"starred:{page - 1}"))
    if page < pages - 1:
        nav.append(button("▶️", f"starred:{page + 1}"))
    return text, keyboard(*star_rows(rows, str(page)), nav, MENU_ROW)


def status_screen() -> Screen:
    lines = []
    for a in accounts:
        mark = "✅" if a.available() else "⛔"
        if a is active_account and a.available():
            mark = "▶️"
        lines.append(
            f"{mark} {html.escape(a.name)}: {html.escape(a.reason())}, "
            f"проверок сегодня {a.used}{limit_suffix()}"
        )
    text = (
        f"📊 <b>{state_line()}</b>\n\n"
        f"🕐 Запущен: {fmt_ago(started_at)}\n"
        f"📡 Последнее событие: {fmt_ago(last_event_at) if last_event_at else 'ещё не было'}\n"
        f"📈 Событий с запуска: {stats['events']}\n"
        f"🙈 Скрытых владельцев: {stats['hidden']}\n"
        f"🔎 Проверено: {stats['checked']}, отсеяно: {stats['rejected']}\n"
        f"📋 В очереди: {candidates.qsize()}, не успели проверить: {stats['dropped']}\n\n"
        "👤 Аккаунты:\n" + "\n".join(lines)
    )
    return text, keyboard([button("🔄 Обновить", "status")], MENU_ROW)


# ============================================================
# RUN
# ============================================================


async def monitoring_loop() -> None:
    """Слушает ленту и проверяет профили, пока не нажали «Пауза»."""
    while True:
        await running.wait()
        logger.info("👀 Мониторинг запущен")
        tasks = [asyncio.create_task(ws_listener()), asyncio.create_task(candidate_worker())]
        try:
            while running.is_set():
                await asyncio.sleep(1)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        logger.info("⏸ Мониторинг на паузе")


async def remind_if_needed() -> None:
    new = store.count_new()
    if REMIND_FROM <= 0 or new < REMIND_FROM:
        return
    if time.time() - float(store.get_meta("reminded_at", "0")) < DAY:
        return
    if await notify_chats(f"📥 Накопилось новых: {new}", keyboard([button("👀 Смотреть", "new")])):
        store.set_meta("reminded_at", time.time())


async def reminder_loop() -> None:
    while True:
        try:
            await remind_if_needed()
        except Exception as exc:
            logger.exception("Ошибка напоминания: %s", exc)
        await asyncio.sleep(600)


# ============================================================
# BOT HANDLERS
# ============================================================


@dp.message(Command("start", "menu"))
async def cmd_start(message: types.Message):
    if message.from_user is None or message.from_user.id not in MY_CHAT_IDS:
        return
    text, markup = menu_screen()
    await message.answer(text, reply_markup=markup, parse_mode="HTML")


def handle_action(data: str) -> Tuple[Screen, Optional[str]]:
    """Выполняет нажатие кнопки: (что показать, всплывающая подсказка)."""
    action, _, arg = data.partition(":")
    if action == "new":
        return new_screen(), None
    if action == "done":
        closed = store.close_batch(int(arg))
        return new_screen(), None if closed else "Эта пачка уже просмотрена"
    if action == "undo":
        store.reopen_last_batch()
        return new_screen(), None
    if action == "star":
        seller_id, _, context = arg.partition(":")
        starred = store.toggle_star(int(seller_id))
        screen = new_screen() if context == "new" else starred_screen(int(context))
        return screen, "⭐ В избранном" if starred else "Убрано из избранного"
    if action == "starred":
        return starred_screen(int(arg)), None
    if action == "status":
        return status_screen(), None
    if action == "pause":
        running.clear()
        store.set_meta("paused", 1)
    elif action == "resume":
        running.set()
        store.set_meta("paused", 0)
    return menu_screen(), None  # сюда же попадают "menu" и кнопки старых версий


@dp.callback_query()
async def process_callback(callback: types.CallbackQuery):
    if callback.from_user.id not in MY_CHAT_IDS:
        await callback.answer("Нет доступа.", show_alert=True)
        return

    (text, markup), toast = handle_action(callback.data or "menu")
    try:
        await callback.answer(toast)
    except TelegramBadRequest:
        pass  # нажали, пока бот был выключен: подсказка устарела, но экран обновим

    options = dict(reply_markup=markup, parse_mode="HTML", link_preview_options=NO_PREVIEW)
    if isinstance(callback.message, types.Message):
        try:
            await callback.message.edit_text(text, **options)
            return
        except TelegramBadRequest as exc:
            if "not modified" in str(exc):
                return
            logger.warning("Не удалось обновить сообщение, шлю новое: %s", exc)
    await bot.send_message(callback.from_user.id, text, **options)


# ============================================================
# MAIN
# ============================================================


async def main():
    global site_key, store

    store = Storage(DB_FILE)
    store.import_legacy(BASE_DIR)
    known_ids.update(store.known_ids())
    known_names.update(store.known_names())
    load_accounts_state()
    logger.info(
        "В базе: %s ID, %s username, непросмотренных: %s",
        len(known_ids), len(known_names), store.count_new(),
    )

    site_key = await fetch_site_key() or site_key
    if store.get_meta("paused") != "1":
        running.set()

    tasks = [
        asyncio.create_task(accounts_loop()),
        asyncio.create_task(monitoring_loop()),
        asyncio.create_task(reminder_loop()),
    ]
    try:
        logger.info("✅ NFT Parser 3.0 запущен, отправь боту /start")
        await dp.start_polling(bot)  # сам корректно завершается по Ctrl+C и SIGTERM
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        save_accounts_state()
        for acc in accounts:
            if acc.started:
                try:
                    await acc.client.stop()
                except Exception:
                    pass
        store.close()
        logger.info("🛑 Остановлено")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("⚠️ Прерывание пользователем")
