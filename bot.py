# -*- coding: utf-8 -*-
"""
Магазинус — Discord-бот игровых новостей
Сбор официальных игровых новостей, перевод на русский,
публикация в Discord Forum. Плюс магазин Fortnite.

Режимы:
    python bot.py news        - обычный прогон новостей
    python bot.py news-init   - пометить текущие новости как просмотренные (без публикации)
    python bot.py shop        - магазин Fortnite (карточки itemshop.gg)
    python bot.py codes       - промокоды Roblox, «Мира танков» и Tanks Blitz
    python bot.py purge       - удалить все треды форума, созданные ботом
"""

import os
import re
import json
import time
import hashlib
import html
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET

from datetime import datetime
from zoneinfo import ZoneInfo
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

# предупреждение «строка похожа на URL» - косметика, шумит лог
import warnings
from bs4 import MarkupResemblesLocatorWarning

warnings.filterwarnings(
    "ignore",
    category=MarkupResemblesLocatorWarning,
)


# ============================================================
# CONFIGURATION
# ============================================================

DISCORD_API = "https://discord.com/api/v10"

TOKEN = os.environ.get("DISCORD_TOKEN", "").strip()
FORUM_ID = os.environ.get(
    "DISCORD_FORUM_ID",
    "1582450534122659972"
).strip()

# Опционально: канал для алертов о сбоях источников.
# Если пусто - алерты уходят только в лог Actions.
ALERT_CHANNEL_ID = os.environ.get(
    "DISCORD_ALERT_CHANNEL_ID",
    ""
).strip()

MYMEMORY_EMAIL = os.environ.get(
    "MYMEMORY_EMAIL",
    ""
).strip()

if not TOKEN:
    raise RuntimeError(
        "DISCORD_TOKEN is not set. "
        "Add it to GitHub Actions Secrets and workflow env."
    )

FORTNITE_ROLE_ID = "1198422975054102649"

STATE_FILE = "state.json"
TZ = ZoneInfo("Europe/Moscow")

# Discord требует User-Agent формата DiscordBot (URL, version).
# Браузерные UA для API Discord блокируются на границе сети
# (ошибка 40333 "internal network error").
DISCORD_USER_AGENT = (
    "DiscordBot "
    "(https://github.com/Gef123Hoolpan/fortnite-shop-bot, 2.0)"
)

# Браузерный UA - только для скрейпинга внешних сайтов.
SCRAPE_USER_AGENT = (
    "Mozilla/5.0 (compatible; MagazinUs/2.0; "
    "+https://github.com/Gef123Hoolpan/fortnite-shop-bot)"
)

# Полноценный браузерный UA - только для запросов к
# переводчикам: ботовые UA они режут почти сразу.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# Дневной лимит для резерва MyMemory: основные
# переводчики - Яндекс и Google (без ключей и лимитов).
TRANSLATION_DAILY_LIMIT = 45000
TRANSLATION_CHUNK_BYTES = 430
DESCRIPTION_TRANSLATE_LIMIT = 1400
MAX_POSTS_PER_RUN = 500

# Сколько хэшей seen держим в state.json. Старое всё равно
# отсекается фильтром свежести, балласт не нужен.
SEEN_LIMIT = 2500

# Размер кэша переводов (hash -> готовый русский текст).
TRANSLATION_CACHE_LIMIT = 500

# Отсев старых записей: всё старше N суток не публикуется
# и помечается просмотренным. Защита от бэклога.
MAX_ENTRY_AGE_DAYS = 3

# Сколько последних нормализованных заголовков держим
# для дедупликации по смыслу.
DEDUP_TITLE_HISTORY = 200

REQUEST_RETRIES = 3
REQUEST_RETRY_DELAY = 2

GAME_TAGS = {
    "fortnite": "1582492568292167711",
    "war_thunder": "1582492595223797854",
    "pubg": "1582492613687386244",
    "lesta": "1582492638299430963",
    "roblox": "1582492659077877961",
}

TYPE_TAGS = {
    "news": "1582497410419003476",
    "code": "1582497449296134244",
    "event": "1582497462827090082",
    "giveaway": "1582497480795357254",
    "shop": "1582497494204682260",
    "rumor": "1582497520813080586",
}

KIND_COLORS = {
    "news": 0x5865F2,
    "event": 0xF1C40F,
    "code": 0x2ECC71,
    "giveaway": 0xE91E63,
    "rumor": 0x95A5A6,
}

STEAM_NEWS_API = (
    "https://api.steampowered.com/"
    "ISteamNews/GetNewsForApp/v2/"
)

# AppID в Steam: War Thunder 236390, PUBG 578080.
STEAM_APPIDS = {
    "war_thunder": 236390,
    "pubg": 578080,
}

ROBLOX_REDEEM_URL = "https://www.roblox.com/redeem"

LESTA_REDEEM_URL = "https://lesta.ru/shop/redeem/"

# Вечнозелёные коды «Мира танков». Инвайт-коды работают
# только для новых аккаунтов (при регистрации или в течение
# 7 дней после неё). Перед заливкой проверь актуальность
# на официальной странице Лесты.
LESTA_EVERGREEN_CODES = {
    "MTSTART": (
        "Инвайт-код для новых аккаунтов: стартовые бонусы, "
        "купон со скидкой 15% в Премиум магазине"
    ),
    "IGRAIVMIRTANKOV": (
        "Инвайт-код: боевая задача «Золотой стандарт» "
        "(награда до 1000 золота), 7 дней премиум-аккаунта, "
        "250 000 серебра"
    ),
}

# Вечнозелёные коды Tanks Blitz. Постоянных кодов с
# подтверждённым сроком у Blitz сейчас нет - добавляй сюда
# вручную по мере появления, бот опубликует каждый один раз.
TANKS_BLITZ_EVERGREEN_CODES = {}


# ============================================================
# NEWS SOURCES
# ============================================================
# kind: "rss" | "html" | "steam" | "fapi" | "wt" | "tg"
# steam-источники - резерв: API Steam отдаёт новости игры
# без Cloudflare.
# fapi - официальный JSON-фид Epic (fortnite-api.com),
# без ключа и без защиты: fortnite.com отдаёт 403 на
# датацентровые IP, API - нет.
# tg - публичное превью официального Telegram-канала
# (t.me/s/<канал>): статичный HTML без защиты. Поле hosts
# перечисляет сайты, ссылки на которые считаются статьями.
# Русскоязычные источники идут первыми: их перевод не нужен,
# лимит MyMemory остаётся на импортные новости.
#
# Игры Лесты: «Мир танков» и Tanks Blitz (ру-издание).
# Издателя Wargaming (wotblitz.com, Steam Blitz) в источниках нет.

SOURCES = [
    {
        "game": "lesta",
        "version": "Мир танков",
        "name": "Форум «Мир танков»",
        "url": (
            "https://forum.tanki.su/forum/47-"
            "%D0%BD%D0%BE%D0%B2%D0%BE%D1%81%D1%82%D0%B8/"
        ),
        "kind": "html",
        "official": True,
    },
    {
        "game": "lesta",
        "version": "Мир танков",
        "name": "Мир танков (сайт)",
        "url": "https://tanki.su/ru/news/",
        "kind": "html",
        "official": True,
    },
    {
        "game": "lesta",
        "version": "Мир танков",
        "name": "Мир танков (Telegram)",
        "url": "https://t.me/s/official_mirtankovru",
        "kind": "tg",
        "hosts": [
            "tanki.su",
            "www.tanki.su",
            "forum.tanki.su",
            "lesta.ru",
            "www.lesta.ru",
        ],
        "official": True,
    },
    {
        "game": "lesta",
        "version": "Tanks Blitz",
        "name": "Tanks Blitz",
        "url": "https://tanksblitz.ru/ru/news/",
        "kind": "html",
        "official": True,
    },
    {
        "game": "lesta",
        "version": "Tanks Blitz",
        "name": "Tanks Blitz (Telegram)",
        "url": "https://t.me/s/tanks_blitz_official",
        "kind": "tg",
        "hosts": [
            "tanksblitz.ru",
            "www.tanksblitz.ru",
            "lesta.ru",
            "www.lesta.ru",
        ],
        "official": True,
    },
    {
        "game": "fortnite",
        "version": "Fortnite",
        "name": "Fortnite (Epic)",
        "url": "https://fortnite-api.com/v2/news",
        "kind": "fapi",
        "official": True,
    },
    {
        "game": "war_thunder",
        "version": "War Thunder",
        "name": "War Thunder (СНГ)",
        "url": "https://warthunder.ru/ru/news",
        "kind": "wt",
        "official": True,
    },
    {
        "game": "war_thunder",
        "version": "War Thunder",
        "name": "War Thunder (Telegram)",
        "url": "https://t.me/s/warthunderru",
        "kind": "tg",
        "hosts": [
            "warthunder.ru",
            "www.warthunder.ru",
            "warthunder.com",
            "www.warthunder.com",
        ],
        "official": True,
    },
    {
        "game": "war_thunder",
        "version": "War Thunder",
        "name": "War Thunder (Steam)",
        "url": "",
        "kind": "steam",
        "appid": STEAM_APPIDS["war_thunder"],
        "official": True,
    },
    {
        "game": "pubg",
        "version": "PUBG: BATTLEGROUNDS (PC/Console)",
        "name": "PUBG",
        "url": "https://pubg.com/en/news",
        "kind": "html",
        "official": True,
    },
    {
        "game": "pubg",
        "version": "PUBG: BATTLEGROUNDS (PC/Console)",
        "name": "PUBG (Steam)",
        "url": "",
        "kind": "steam",
        "appid": STEAM_APPIDS["pubg"],
        "official": True,
    },
    {
        "game": "pubg",
        "version": "PUBG Mobile",
        "name": "PUBG Mobile",
        "url": "https://www.pubgmobile.com/en-US/news.shtml",
        "kind": "html",
        "official": True,
    },
    {
        "game": "roblox",
        "version": "Roblox",
        "name": "Roblox DevForum",
        "url": "https://devforum.roblox.com/c/updates/45.rss",
        "kind": "rss",
        "official": True,
    },
    {
        "game": "roblox",
        "version": "Roblox",
        "name": "Roblox Announcements",
        "url": "https://devforum.roblox.com/c/updates/announcements/36.rss",
        "kind": "rss",
        "official": True,
    },
]

RUMOUR_SOURCES = [
    {
        "game": "fortnite",
        "version": "Fortnite",
        "name": "Fortnite.GG Community",
        "url": "https://fortnite.gg/community",
        "kind": "html",
        "official": False,
    },
]


# ============================================================
# ERRORS
# ============================================================

class TranslationUnsupportedError(RuntimeError):
    """
    Детерминированный отказ: язык источника не поддерживается
    (не en/ru, неподдерживаемая письменность). Повторы
    бессмысленны - такой элемент можно помечать просмотренным.
    """
    pass


class DiscordBlockedError(RuntimeError):
    """
    Блокировка на границе сети Discord/Cloudflare (код 40333).
    Не путать с обычной ошибкой разрешений Discord: повторные
    запросы при 40333 бессмысленны и только усугубляют блок.
    """
    pass


# ============================================================
# HTTP
# ============================================================

def request(
    url,
    method="GET",
    payload=None,
    discord_auth=False,
    timeout=25,
    retries=REQUEST_RETRIES,
    user_agent=None,
):
    headers = {
        "User-Agent": (
            user_agent
            or (
                DISCORD_USER_AGENT
                if discord_auth
                else SCRAPE_USER_AGENT
            )
        ),
        "Accept": (
            "application/json, application/xml, "
            "text/xml, text/html, */*"
        ),
        "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
    }

    data = None

    if payload is not None:
        data = json.dumps(
            payload,
            ensure_ascii=False
        ).encode("utf-8")

        headers["Content-Type"] = "application/json"

    if discord_auth:
        headers["Authorization"] = f"Bot {TOKEN}"

    last_status = 0
    last_body = b""

    for attempt in range(retries + 1):
        req = urllib.request.Request(
            url,
            data=data,
            headers=headers,
            method=method,
        )

        try:
            with urllib.request.urlopen(
                req,
                timeout=timeout
            ) as response:
                return response.status, response.read()

        except urllib.error.HTTPError as error:
            last_status = error.code
            last_body = error.read()

            if error.code not in (408, 425, 429, 500, 502, 503, 504):
                return last_status, last_body

            retry_after = error.headers.get("Retry-After", "")

            try:
                delay = min(float(retry_after), 30)
            except (TypeError, ValueError):
                delay = REQUEST_RETRY_DELAY * (attempt + 1)

            if attempt < retries:
                print(
                    f"HTTP {error.code}; retry "
                    f"{attempt + 1}/{retries} in {delay}s: {url}"
                )
                time.sleep(delay)

        except (
            urllib.error.URLError,
            TimeoutError,
            OSError
        ) as error:
            last_status = 0
            last_body = b""

            if attempt < retries:
                delay = REQUEST_RETRY_DELAY * (attempt + 1)
                print(
                    f"Network error; retry "
                    f"{attempt + 1}/{retries}: {error}"
                )
                time.sleep(delay)
            else:
                print(f"Request failed: {url}: {error}")

    return last_status, last_body


def discord(method, path, payload=None):
    status, raw = request(
        DISCORD_API + path,
        method,
        payload,
        discord_auth=True,
        retries=1,
    )

    text = ""

    try:
        text = raw.decode("utf-8", errors="replace")
    except Exception:
        text = ""

    # Блок на границе сети Discord: прогон прекращается.
    if status == 403 and "40333" in text:
        raise DiscordBlockedError(
            f"Discord edge block 40333: {method} {path}: {text[:200]!r}"
        )

    if status < 200 or status >= 300:
        raise RuntimeError(
            f"Discord API {method} {path}: "
            f"HTTP {status}: {text[:400]!r}"
        )

    if not raw:
        return {}

    return json.loads(text)


def get_bot_id():
    data = discord("GET", "/users/@me")
    bot_id = data.get("id")

    if not bot_id:
        raise RuntimeError(
            "Discord API did not return the bot ID."
        )

    return str(bot_id)


def send_admin_alert(text):
    """
    Отправляет сообщение о сбое в канал администратора,
    если DISCORD_ALERT_CHANNEL_ID задан. Не бросает исключений.
    """
    if not ALERT_CHANNEL_ID:
        return

    try:
        discord(
            "POST",
            f"/channels/{ALERT_CHANNEL_ID}/messages",
            {
                "content": text[:1900],
                "allowed_mentions": {"parse": []},
            },
        )

    except Exception as error:
        print(f"Admin alert failed: {error}")


# ============================================================
# STATE
# ============================================================

def load_state():
    try:
        with open(
            STATE_FILE,
            encoding="utf-8"
        ) as file:
            value = json.load(file)

        return value if isinstance(value, dict) else {}

    except (OSError, ValueError):
        return {}


def save_state(state):
    temporary_file = STATE_FILE + ".tmp"

    with open(
        temporary_file,
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(
            state,
            file,
            ensure_ascii=False,
            indent=2
        )

    os.replace(temporary_file, STATE_FILE)


def today():
    return datetime.now(TZ).date().isoformat()


def digest(value):
    return hashlib.sha256(
        value.encode("utf-8")
    ).hexdigest()


def ordered_seen(state):
    value = state.get("seen", [])

    if not isinstance(value, list):
        return []

    return list(dict.fromkeys(
        str(item) for item in value
    ))


def recent_titles(state):
    value = state.get("recent_titles", [])

    if not isinstance(value, list):
        return []

    return list(value[-DEDUP_TITLE_HISTORY:])


def append_recent_title(state, game, title):
    history = recent_titles(state)
    history.append([game, title])
    state["recent_titles"] = history[-DEDUP_TITLE_HISTORY:]


# ============================================================
# TEXT CLEANING AND LANGUAGE SAFETY
# ============================================================

def clean_text(value):
    if value is None:
        return ""

    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")

    value = html.unescape(str(value))

    soup = BeautifulSoup(value, "html.parser")

    for tag in soup([
        "script",
        "style",
        "noscript",
        "svg",
        "iframe",
    ]):
        tag.decompose()

    value = soup.get_text(" ", strip=True)
    value = re.sub(r"\s+", " ", value)

    return value.strip()


def contains_unsupported_script(text):
    """
    Отсекает японский, китайский и корейский текст:
    такие языки нельзя отправлять в MyMemory как английские.
    """
    if not text:
        return False

    for char in text:
        code = ord(char)

        if 0x3040 <= code <= 0x309F:
            return True

        if 0x30A0 <= code <= 0x30FF:
            return True

        if 0x4E00 <= code <= 0x9FFF:
            return True

        if 0x3400 <= code <= 0x4DBF:
            return True

        if 0xAC00 <= code <= 0xD7AF:
            return True

        if 0xFF00 <= code <= 0xFFEF:
            return True

    return False


def is_mostly_english(text):
    letters = [
        char for char in text
        if char.isalpha()
    ]

    if not letters:
        return False

    english = sum(
        1 for char in letters
        if "A" <= char <= "Z"
        or "a" <= char <= "z"
    )

    russian = sum(
        1 for char in letters
        if "\u0400" <= char <= "\u04FF"
    )

    return english > russian and english / len(letters) >= 0.45


def is_valid_russian_result(text):
    if not text or contains_unsupported_script(text):
        return False

    letters = [
        char for char in text
        if char.isalpha()
    ]

    if not letters:
        return False

    russian = sum(
        1 for char in letters
        if "\u0400" <= char <= "\u04FF"
    )

    latin = sum(
        1 for char in letters
        if "A" <= char <= "Z"
        or "a" <= char <= "z"
    )

    return russian >= 3 and russian >= latin * 0.35


def is_safe_source_text(text):
    """
    Обрабатываем только английский и русский. Прочие языки
    (немецкий, испанский, французский, португальский, польский)
    MyMemory en|ru не переведёт - их помечаем просмотренными,
    чтобы не гонять по кругу при каждом запуске.
    """
    if contains_unsupported_script(text):
        return False

    if is_mostly_english(text):
        return True

    russian_count = len(
        re.findall(r"[А-Яа-яЁё]", text)
    )
    latin_count = len(
        re.findall(r"[A-Za-z]", text)
    )

    return russian_count >= 3 and russian_count >= latin_count


# ============================================================
# TRANSLATION CACHE
# ============================================================

def translation_cache_get(state, text):
    """
    Возвращает сохранённый перевод, если он уже делался.
    Повторная новость не тратит символы MyMemory.
    """
    cache = state.get("translation_cache")

    if not isinstance(cache, dict):
        return None

    value = cache.get(digest(text))

    return value if isinstance(value, str) and value else None


def translation_cache_put(state, text, translated):
    cache = state.get("translation_cache")

    if not isinstance(cache, dict):
        cache = {}

    cache[digest(text)] = translated

    # Не даём кэшу расти бесконечно.
    overflow = len(cache) - TRANSLATION_CACHE_LIMIT

    if overflow > 0:
        for key in list(cache.keys())[:overflow]:
            del cache[key]

    state["translation_cache"] = cache


# ============================================================
# TRANSLATION
# ============================================================

def usage_counter(state):
    usage = state.setdefault(
        "translation_usage",
        {}
    )

    if not isinstance(usage, dict):
        usage = {}
        state["translation_usage"] = usage

    if usage.get("date") != today():
        usage.update({
            "date": today(),
            "chars": 0,
        })

    usage.setdefault("chars", 0)

    return usage


def chunks_by_utf8(
    text,
    limit=TRANSLATION_CHUNK_BYTES
):
    """
    Нарезка по предложениям: стыки чанков не рвут
    слова и грамматику. Очень длинные предложения
    делятся по словам.
    """
    result = []
    current = ""

    sentences = re.findall(r"[^.!?]+[.!?]+\s*|[^.!?]+$", text)

    for sentence in sentences:
        if len((current + sentence).encode("utf-8")) <= limit:
            current += sentence
            continue

        if current.strip():
            result.append(current.strip())

        if len(sentence.encode("utf-8")) <= limit:
            current = sentence
            continue

        # Предложение длиннее лимита - режем по словам.
        current = ""

        for token in re.findall(r"\S+|\s+", sentence):
            if len((current + token).encode("utf-8")) <= limit:
                current += token
                continue

            if current:
                result.append(current.strip())

            if len(token.encode("utf-8")) <= limit:
                current = token
            else:
                current = ""

                for char in token:
                    if len((current + char).encode("utf-8")) > limit:
                        if current:
                            result.append(current)
                        current = char
                    else:
                        current += char

    if current.strip():
        result.append(current.strip())

    return result or [text]


def translation_check(translated, provider):
    """
    Общая валидация результата перевода. Возвращает чистый
    текст или None - вызывающий код идёт к следующему
    переводчику цепочки.
    """
    translated = clean_text(translated)

    if not translated:
        print(f"{provider} rejected: empty result.")
        return None

    if contains_unsupported_script(translated):
        print(f"{provider} rejected: CJK characters detected.")
        return None

    if is_mostly_english(translated):
        print(
            f"{provider} rejected: result is still mostly English."
        )
        return None

    if not is_valid_russian_result(translated):
        print(f"{provider} rejected: result is not valid Russian.")
        return None

    return translated


def yandex_piece(text, state):
    """
    Яндекс.Переводчик: неофициальный веб-эндпоинт
    (translate.yandex.net), тот же, что использует
    translate.yandex.com. Без ключей и дневных лимитов,
    дружелюбен к датацентровым IP. Первый в цепочке.
    """
    query = urllib.parse.urlencode({
        "srv": "tr-text",
        "lang": "en-ru",
        "format": "text",
        "text": text,
    })

    url = (
        "https://translate.yandex.net/"
        "api/v1/tr.json/translate?"
        + query
    )

    status, raw = request(
        url,
        timeout=20,
        retries=1,
        user_agent=BROWSER_USER_AGENT,
    )

    if status != 200:
        print(f"Yandex translate HTTP {status}")
        return None

    try:
        obj = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception as error:
        print("Yandex translate parse error:", error)
        return None

    if not isinstance(obj, dict):
        print("Yandex translate: unexpected response shape.")
        return None

    text_list = obj.get("text")

    if not isinstance(text_list, list) or not text_list:
        print("Yandex translate: unexpected response shape.")
        return None

    return translation_check(
        "".join(str(item) for item in text_list),
        "Yandex translate",
    )


def google_parse_list(raw):
    """
    Разбор ответа Google формата [[["перевод","оригинал"],...], ...].
    Возвращает склеенный текст или None.
    """
    try:
        obj = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception as error:
        print("Google translate parse error:", error)
        return None

    if not isinstance(obj, list) or not obj:
        print("Google translate: unexpected response shape.")
        return None

    segments = obj[0]

    if not isinstance(segments, list):
        print("Google translate: unexpected response shape.")
        return None

    parts = []

    for segment in segments:
        if isinstance(segment, list) and segment:
            parts.append(str(segment[0]))

    return "".join(parts)


def google_gtx_piece(text, state):
    """
    Публичный эндпоинт Google Translate (клиент gtx).
    Второй в цепочке.
    """
    query = urllib.parse.urlencode({
        "client": "gtx",
        "sl": "auto",
        "tl": "ru",
        "dt": "t",
        "q": text,
    })

    url = (
        "https://translate.googleapis.com/"
        "translate_a/single?"
        + query
    )

    status, raw = request(
        url,
        timeout=20,
        retries=1,
        user_agent=BROWSER_USER_AGENT,
    )

    if status != 200:
        print(f"Google translate HTTP {status}")
        return None

    return translation_check(
        google_parse_list(raw) or "",
        "Google translate",
    )


def google_alt_piece(text, state):
    """
    Альтернативный эндпоинт Google (client=dict-chrome-ex):
    датацентровые IP ограничивает реже. Третий в цепочке.
    """
    query = urllib.parse.urlencode({
        "client": "dict-chrome-ex",
        "sl": "auto",
        "tl": "ru",
        "dt": "t",
        "q": text,
    })

    url = (
        "https://clients5.google.com/"
        "translate_a/single?"
        + query
    )

    status, raw = request(
        url,
        timeout=20,
        retries=1,
        user_agent=BROWSER_USER_AGENT,
    )

    if status != 200:
        print(f"Google translate alt HTTP {status}")
        return None

    return translation_check(
        google_parse_list(raw) or "",
        "Google translate alt",
    )


def google_alt2_piece(text, state):
    """
    Второй альтернативный эндпоинт Google: тот же gtx,
    но хост translate.google.com. Блокировки датацентровых IP
    у хостов Google не всегда совпадают. Четвёртый в цепочке.
    """
    query = urllib.parse.urlencode({
        "client": "gtx",
        "sl": "auto",
        "tl": "ru",
        "dt": "t",
        "q": text,
    })

    url = (
        "https://translate.google.com/"
        "translate_a/single?"
        + query
    )

    status, raw = request(
        url,
        timeout=20,
        retries=1,
        user_agent=BROWSER_USER_AGENT,
    )

    if status != 200:
        print(f"Google translate alt2 HTTP {status}")
        return None

    return translation_check(
        google_parse_list(raw) or "",
        "Google translate alt2",
    )


def translate_piece(text, state):
    """
    Цепочка переводчиков: Яндекс -> Google (gtx) ->
    Google (dict-chrome-ex) -> MyMemory (резерв
    с дневным лимитом).
    """
    for provider, name in (
        (yandex_piece, "yandex"),
        (google_gtx_piece, "google_gtx"),
        (google_alt_piece, "google_alt"),
        (google_alt2_piece, "google_alt2"),
    ):
        result = provider(text, state)

        if result is not None:
            print(
                f"Translated via {name} "
                f"({len(result)} chars)."
            )
            return result

        time.sleep(0.3)

    if not MYMEMORY_EMAIL:
        return None

    if contains_unsupported_script(text):
        print("Translation rejected: unsupported writing system.")
        return None

    usage = usage_counter(state)
    char_count = len(text)

    if usage["chars"] + char_count > TRANSLATION_DAILY_LIMIT:
        print("Translation safety cap reached.")
        return None

    query = urllib.parse.urlencode({
        "q": text,
        "langpair": "en|ru",
        "de": MYMEMORY_EMAIL,
    })

    url = (
        "https://api.mymemory.translated.net/get?"
        + query
    )

    status, raw = request(
        url,
        timeout=20,
        retries=2,
    )

    if status != 200:
        print(f"MyMemory HTTP {status}")
        return None

    try:
        obj = json.loads(raw.decode("utf-8"))

        if not isinstance(obj, dict):
            return None

        if int(obj.get("responseStatus", 0)) != 200:
            print(
                "MyMemory response:",
                obj.get("responseDetails")
            )
            return None

        response_data = obj.get("responseData", {})

        if not isinstance(response_data, dict):
            return None

        translated = clean_text(
            response_data.get("translatedText", "")
        )

        if not translated:
            return None

        if contains_unsupported_script(translated):
            print("Translation rejected: Japanese/CJK characters detected.")
            return None

        if is_mostly_english(translated):
            print("Translation rejected: result is still mostly English.")
            return None

        if not is_valid_russian_result(translated):
            print("Translation rejected: result is not valid Russian.")
            return None

        usage["chars"] += char_count

        return translated

    except Exception as error:
        print("MyMemory parse error:", error)
        return None


def translate(text, state):
    text = clean_text(text)

    if not text:
        return ""

    if contains_unsupported_script(text):
        print("Source text rejected: Japanese/CJK characters detected.")
        return None

    if not is_mostly_english(text):
        russian_count = len(
            re.findall(r"[А-Яа-яЁё]", text)
        )
        latin_count = len(
            re.findall(r"[A-Za-z]", text)
        )

        if russian_count >= 3 and russian_count >= latin_count:
            return text

        raise TranslationUnsupportedError(
            "Source language is not supported safely."
        )

    cached = translation_cache_get(state, text)

    if cached is not None:
        print("Translation served from cache.")
        return cached

    parts = []

    for part in chunks_by_utf8(text):
        result = translate_piece(part, state)

        if result is None:
            return None

        parts.append(result)
        time.sleep(0.35)

    translated = " ".join(
        item.strip() for item in parts
    ).strip()

    if not is_valid_russian_result(translated):
        return None

    translation_cache_put(state, text, translated)

    return translated


# ============================================================
# RSS / ATOM
# ============================================================

def local_name(tag):
    return tag.rsplit("}", 1)[-1].lower()


def child_text(element, names):
    for child in list(element):
        if local_name(child.tag) in names:
            return "".join(child.itertext()).strip()

    return ""


def entry_published_ts(item):
    """
    Достаёт дату публикации из RSS/Atom.
    Возвращает unix-время или 0, если даты нет.
    """
    raw_date = child_text(
        item,
        {
            "pubdate",
            "published",
            "updated",
            "date",
            "issued",
            "modified",
        }
    )

    if not raw_date:
        return 0

    try:
        moment = parsedate_to_datetime(raw_date)

    except (TypeError, ValueError):
        try:
            moment = datetime.fromisoformat(
                raw_date.replace("Z", "+00:00")
            )

        except (TypeError, ValueError):
            return 0

    if moment is None:
        return 0

    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo("UTC"))

    return int(moment.timestamp())


def entry_image(item):
    """
    Картинка из RSS: enclosure, media:content
    или первый <img> из описания.
    """
    for child in list(item):
        name = local_name(child.tag)

        if name in ("enclosure", "content"):
            url = child.attrib.get("url", "")
            media_type = child.attrib.get("type", "")

            if url.startswith("http") and (
                not media_type
                or media_type.startswith("image")
            ):
                return url

    description = child_text(
        item,
        {
            "description",
            "summary",
            "encoded",
            "content",
        }
    )

    if description:
        match = re.search(
            r"<img[^>]+src=[\"\']([^\s\"\']+)",
            description
        )

        if match:
            src = match.group(1)

            if src.startswith("http"):
                return src

    return ""


def parse_rss(raw):
    root = ET.fromstring(raw)
    entries = []

    for item in root.iter():
        if local_name(item.tag) not in ("item", "entry"):
            continue

        title = clean_text(
            child_text(item, {"title"})
        )

        link = ""

        for child in list(item):
            if local_name(child.tag) == "link":
                link = (
                    child.attrib.get("href", "")
                    or (child.text or "").strip()
                )
                if link:
                    break

        description = child_text(
            item,
            {
                "description",
                "summary",
                "encoded",
                "content",
            }
        )

        description = clean_text(description)

        if title and link:
            entries.append({
                "title": title,
                "url": link,
                "description": description,
                "published_ts": entry_published_ts(item),
                "image": entry_image(item),
            })

    unique = []
    seen = set()

    for entry in entries:
        url = entry["url"]

        if url in seen:
            continue

        seen.add(url)
        unique.append(entry)

    return unique


# ============================================================
# STEAM NEWS
# ============================================================

def parse_steam(raw):
    """
    ISteamNews/GetNewsForApp/v2 возвращает JSON:
    appnews.newsitems[] с полями title, url, contents, date.
    """
    obj = json.loads(raw.decode("utf-8"))

    if not isinstance(obj, dict):
        return []

    appnews = obj.get("appnews", {})

    if not isinstance(appnews, dict):
        return []

    items = appnews.get("newsitems", [])

    if not isinstance(items, list):
        return []

    entries = []

    for item in items:
        if not isinstance(item, dict):
            continue

        title = clean_text(item.get("title", ""))
        url = clean_text(str(item.get("url", "")))

        if not title or not url.startswith("http"):
            continue

        contents = clean_text(item.get("contents", ""))

        try:
            published_ts = int(item.get("date", 0))

        except (TypeError, ValueError):
            published_ts = 0

        entries.append({
            "title": title,
            "url": url,
            "description": contents[:1500],
            "published_ts": published_ts,
            "image": "",
        })

    return entries


# ============================================================
# FORTNITE API (Epic news feed)
# ============================================================

def collect_fortnite_items(node, out):
    """
    Рекурсивный обход JSON: собирает любой объект, у которого
    есть строковые title и body. Структура фида Epic от версии
    к версии меняется - парсер не должен зависеть от глубины
    вложенности.
    """
    if isinstance(node, dict):
        title = node.get("title")
        body = node.get("body")

        if isinstance(title, str) and isinstance(body, str):
            image = node.get("image")

            out.append({
                "title": clean_text(title),
                "body": clean_text(body),
                "image": (
                    image
                    if isinstance(image, str)
                    and image.startswith("http")
                    else ""
                ),
            })

        for value in node.values():
            collect_fortnite_items(value, out)

    elif isinstance(node, list):
        for value in node:
            collect_fortnite_items(value, out)


def parse_fortnite_api(raw):
    """
    Сначала читаем известные пути (data.br.news и т.п.),
    при пустом результате - рекурсивный обход всего ответа.
    """
    obj = json.loads(raw.decode("utf-8"))

    if not isinstance(obj, dict):
        return []

    data = obj.get("data", {})
    items = []

    if isinstance(data, dict):
        for section_name in ("br", "currentMap", "stw", "creative"):
            section = data.get(section_name)

            if not isinstance(section, dict):
                continue

            news = section.get("news")

            if not isinstance(news, list):
                continue

            for item in news:
                if not isinstance(item, dict):
                    continue

                title = clean_text(str(item.get("title", "")))
                body = clean_text(str(item.get("body", "")))

                if not title or not body:
                    continue

                image = str(item.get("image", ""))

                items.append({
                    "title": title,
                    "body": body,
                    "image": (
                        image if image.startswith("http") else ""
                    ),
                })

        if not items:
            collect_fortnite_items(obj, items)

    else:
        collect_fortnite_items(obj, items)

    entries = []
    seen_titles = set()

    for item in items:
        title = item["title"]
        body = item["body"]

        if len(title) < 8 or title in seen_titles:
            continue

        seen_titles.add(title)

        # Синтетический URL: у игрового фида нет
        # постраничных ссылок, а дедупликации нужен
        # уникальный адрес на каждую новость.
        item_key = digest(title)[:12]

        entries.append({
            "title": title,
            "url": (
                "https://www.fortnite.com/news"
                f"?item={item_key}"
            ),
            "description": body[:1500],
            "published_ts": 0,
            "image": item.get("image", ""),
        })

    return entries[:35]


# ============================================================
# HTML NEWS LISTING
# ============================================================

GENERIC_TITLES = {
    "news",
    "all news",
    "read more",
    "show more",
    "events",
    "updates",
    "media",
    "home",
    "homepage",
    "главная",
    "новости",
    "все новости",
    "pubg",
    "pubg battlegrounds",
    "pubg: battlegrounds",
}

EXCLUDED_PATHS = {
    "login",
    "register",
    "registration",
    "redeem",
    "account",
    "profile",
    "search",
    "support",
    "privacy",
    "terms",
    "contact",
    "download",
    "shop",
    "store",
    "media",
    "videos",
    "tags",
    "community",
    "forum",
    "category",
    "categories",
    "about",
    "faq",
}


def normalize_url(url):
    parsed = urllib.parse.urlparse(url)

    if parsed.scheme not in ("http", "https"):
        return ""

    query_items = urllib.parse.parse_qsl(
        parsed.query,
        keep_blank_values=True
    )

    query_items = [
        (key, value)
        for key, value in query_items
        if not key.lower().startswith("utm_")
        and key.lower() not in ("fbclid", "gclid")
    ]

    return urllib.parse.urlunparse((
        parsed.scheme,
        parsed.netloc.lower(),
        parsed.path.rstrip("/") or "/",
        "",
        urllib.parse.urlencode(query_items),
        "",
    ))


def is_news_card_anchor(anchor):
    current = anchor

    for _ in range(5):
        if current is None:
            break

        classes = " ".join(
            current.get("class", [])
        ).lower()

        identifier = str(
            current.get("id", "")
        ).lower()

        marker = classes + " " + identifier

        if any(word in marker for word in (
            "news",
            "article",
            "post",
            "story",
            "card",
            "item",
            "entry",
            "update",
            "publication",
        )):
            return True

        if current.name in ("article",):
            return True

        current = current.parent

    return False


def parse_html_listing(raw, base_url):
    soup = BeautifulSoup(
        raw,
        "html.parser"
    )

    base = urllib.parse.urlparse(base_url)
    base_host = base.netloc.lower()

    found = []
    seen = set()

    for tag in soup([
        "nav",
        "footer",
        "header",
        "script",
        "style",
        "noscript",
        "svg",
        "form",
    ]):
        tag.decompose()

    candidates = soup.select(
        "article a[href], "
        "[class*='news'] a[href], "
        "[class*='article'] a[href], "
        "[class*='post'] a[href], "
        "[class*='card'] a[href], "
        "[class*='story'] a[href], "
        "[class*='update'] a[href]"
    )

    for anchor in candidates:
        title = clean_text(
            anchor.get_text(" ", strip=True)
            or anchor.get("aria-label", "")
            or anchor.get("title", "")
        )

        if not title or len(title) < 14 or len(title) > 180:
            continue

        if title.lower().strip() in GENERIC_TITLES:
            continue

        href = urllib.parse.urljoin(
            base_url,
            anchor.get("href", "")
        )

        href = normalize_url(href)

        if not href:
            continue

        parsed = urllib.parse.urlparse(href)

        if parsed.netloc != base_host:
            continue

        if href in seen:
            continue

        path_parts = [
            part.lower()
            for part in parsed.path.split("/")
            if part
        ]

        if not path_parts:
            continue

        if any(
            part in EXCLUDED_PATHS
            for part in path_parts
        ):
            continue

        if len(path_parts) < 2:
            continue

        if not is_news_card_anchor(anchor):
            continue

        seen.add(href)

        found.append({
            "title": title,
            "url": href,
            "description": "",
            "published_ts": 0,
            "image": "",
        })

    # Fallback: если карточек нет, берём ссылки с /news/
    # в пути - сайта без разметки они всё же News.
    if not found:
        for anchor in soup.select("a[href]"):
            title = clean_text(
                anchor.get_text(" ", strip=True)
                or anchor.get("aria-label", "")
                or anchor.get("title", "")
            )

            if not title or len(title) < 14 or len(title) > 180:
                continue

            if title.lower().strip() in GENERIC_TITLES:
                continue

            href = normalize_url(
                urllib.parse.urljoin(
                    base_url,
                    anchor.get("href", "")
                )
            )

            if not href:
                continue

            parsed = urllib.parse.urlparse(href)

            if parsed.netloc != base_host:
                continue

            if href in seen:
                continue

            path = parsed.path.lower()

            if "/news" not in path:
                continue

            if len(parsed.path.strip("/").split("/")) < 2:
                continue

            if any(
                part in EXCLUDED_PATHS
                for part in parsed.path.lower().split("/")
                if part
            ):
                continue

            seen.add(href)

            found.append({
                "title": title,
                "url": href,
                "description": "",
                "published_ts": 0,
                "image": "",
            })

    # JSON-LD как запасной источник, когда карточек нет.
    if not found:
        for script in soup.select(
            'script[type="application/ld+json"]'
        ):
            try:
                data = json.loads(script.string or script.get_text())
            except (ValueError, TypeError):
                continue

            objects = data if isinstance(data, list) else [data]

            for obj in objects:
                if not isinstance(obj, dict):
                    continue

                candidates_json = []

                if isinstance(obj.get("itemListElement"), list):
                    candidates_json.extend(obj["itemListElement"])

                if obj.get("@type") in (
                    "NewsArticle",
                    "Article",
                    "BlogPosting",
                ):
                    candidates_json.append(obj)

                for item in candidates_json:
                    if not isinstance(item, dict):
                        continue

                    nested = item.get("item", item)

                    if not isinstance(nested, dict):
                        continue

                    title = clean_text(
                        nested.get("headline")
                        or nested.get("name")
                        or ""
                    )

                    url = nested.get("url", "")

                    if isinstance(url, dict):
                        url = url.get("@id", "")

                    url = normalize_url(
                        urllib.parse.urljoin(base_url, str(url))
                    )

                    if (
                        not title
                        or len(title) < 14
                        or not url
                        or urllib.parse.urlparse(url).netloc != base_host
                        or url in seen
                    ):
                        continue

                    seen.add(url)

                    found.append({
                        "title": title,
                        "url": url,
                        "description": "",
                        "published_ts": 0,
                        "image": "",
                    })

    return found[:35]


# ============================================================
# ARTICLE EXTRACTION
# ============================================================

ARTICLE_SELECTORS = [
    '[itemprop="articleBody"]',
    "article",
    ".article-content",
    ".article-body",
    ".news-content",
    ".news-article",
    ".post-content",
    ".post-body",
    ".entry-content",
    ".content-article",
    "[class*='article-content']",
    "[class*='news-detail']",
    "[class*='post-content']",
]


def title_similarity(first, second):
    first_words = set(
        re.findall(r"[a-zа-яё0-9]+", first.lower())
    )
    second_words = set(
        re.findall(r"[a-zа-яё0-9]+", second.lower())
    )

    if not first_words or not second_words:
        return 0.0

    return len(first_words & second_words) / len(first_words)



# ============================================================
# DATES ON THE ARTICLE PAGE
# ============================================================

RU_MONTH_PREFIXES = {
    "янв": 1, "фев": 2, "мар": 3, "апр": 4,
    "ма": 5, "июн": 6, "июл": 7, "авг": 8,
    "сен": 9, "окт": 10, "ноя": 11, "дек": 12,
}

EN_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11,
    "december": 12,
}


def parse_page_date_string(value):
    """
    Разбирает дату со страницы статьи: ISO со сдвигом,
    ISO с Z, дата без времени, DD.MM.YYYY.
    Возвращает datetime (UTC, если без пояса) или None.
    """
    if not value:
        return None

    value = value.strip()

    try:
        moment = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

    except (TypeError, ValueError):
        try:
            moment = datetime.strptime(value, "%d.%m.%Y")

        except (TypeError, ValueError):
            return None

    if moment is None:
        return None

    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo("UTC"))

    return moment


def month_from_ru_word(word):
    """
    Номер месяца по русскому названию (любой падеж).
    Ищет по префиксам: «января» -> янв, «мая» -> ма.
    """
    lowered = word.lower()

    for size in (4, 3, 2):
        prefix = lowered[:size]

        if prefix in RU_MONTH_PREFIXES:
            return RU_MONTH_PREFIXES[prefix]

    return None


def resolve_partial_date(day, month, year_token, today_date):
    """
    Разрешает дату без года к ближайшей к сегодня.
    «до 20 декабря» в декабре - этот год (активно),
    «до 1 декабря» в декабре - прошедшая дата (отсеять),
    «до 3 января» в декабре - следующий год.
    """
    year = None

    if year_token:
        year = int(year_token)

        if year < 100:
            year += 2000

    if year:
        try:
            return datetime(year, month, day).date()

        except ValueError:
            return None

    candidates = []

    for offset in (0, 1, -1):
        try:
            candidates.append(
                datetime(today_date.year + offset, month, day).date()
            )

        except ValueError:
            continue

    if not candidates:
        return None

    return min(
        candidates,
        key=lambda value: abs(
            (value - today_date).days
        ),
    )


DATE_MENTION_PATTERNS = [
    # «до 20 декабря», «по 3 января 2027», «завершится 25 декабря»
    r"(?:до|по|заверш\w*|оконча\w*)\s+(\d{1,2})\s+([а-яё]{2,10})"
    r"(?:\s+(\d{4}))?",
    # «до 20.12», «по 20.12.2026»
    r"(?:до|по)\s+(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?",
    # «until 20 December», «ends on 20 December 2026»
    r"(?:until|till|through|ends?\s+on|available\s+until)\s+"
    r"(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+"
    r"(January|February|March|April|May|June|July|August"
    r"|September|October|November|December)"
    r"(?:,?\s+(\d{4}))?",
    # «until December 20», «ends on December 20, 2026»
    r"(?:until|till|through|ends?\s+on|available\s+until)\s+"
    r"(January|February|March|April|May|June|July|August"
    r"|September|October|November|December)\s+"
    r"(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?",
]

DATE_MENTION_RE = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in DATE_MENTION_PATTERNS
]


def parse_date_mentions(text, today_date):
    """
    Ищет в тексте окончания акций и событий и возвращает
    список дат окончания. Явные даты: «до 20 декабря»,
    «по 3 января 2027», «до 20.12», «завершится 25 декабря»,
    «until December 20». Догадки по слову «событие» запрещены.
    """
    if not text or len(text) < 6:
        return []

    found = []

    for regex in DATE_MENTION_RE:
        for match in regex.finditer(text):
            groups = match.groups()

            if regex is DATE_MENTION_RE[0]:
                day = int(groups[0])
                month = month_from_ru_word(groups[1])

                if not month:
                    continue

                resolved = resolve_partial_date(
                    day,
                    month,
                    groups[2],
                    today_date,
                )

            elif regex is DATE_MENTION_RE[1]:
                resolved = resolve_partial_date(
                    int(groups[0]),
                    int(groups[1]),
                    groups[2],
                    today_date,
                )

            elif regex is DATE_MENTION_RE[2]:
                day = int(groups[0])
                month = EN_MONTHS.get(
                    groups[1].lower()
                )

                if not month:
                    continue

                resolved = resolve_partial_date(
                    day,
                    month,
                    groups[2],
                    today_date,
                )

            else:
                day = int(groups[1])
                month = EN_MONTHS.get(
                    groups[0].lower()
                )

                if not month:
                    continue

                resolved = resolve_partial_date(
                    day,
                    month,
                    groups[2],
                    today_date,
                )

            if resolved:
                found.append(resolved)

    return found


def collect_page_dates(soup, jsonld_records):
    """
    Дата публикации со страницы статьи. Порядок приоритета:
    JSON-LD datePublished -> мета-теги published -> <time datetime>.
    Даты из блоков комментариев игнорируются.
    """
    # JSON-LD: datePublished у NewsArticle/Article.
    for record in jsonld_records:
        for field in ("datePublished", "dateCreated", "uploadDate"):
            moment = parse_page_date_string(
                str(record.get(field, ""))
            )

            if moment:
                return moment

    meta_selectors = [
        'meta[property="article:published_time"]',
        'meta[itemprop="datePublished"]',
        'meta[name="pubdate"]',
        'meta[name="publish-date"]',
        'meta[name="dcterms.date"]',
        'meta[name="date"]',
        'meta[property="article:modified_time"]',
    ]

    for selector in meta_selectors:
        tag = soup.select_one(selector)

        if not tag or not tag.get("content"):
            continue

        moment = parse_page_date_string(tag["content"])

        if moment:
            return moment

    # <time datetime="...">: пропускаем даты из комментариев.
    for time_tag in soup.select("time[datetime]"):
        inside_comments = False
        parent = time_tag.parent

        while parent is not None:
            marker = " ".join(
                (parent.get("class") or [])
                + (parent.get("id") or [])
            ).lower()

            if "comment" in marker:
                inside_comments = True
                break

            parent = parent.parent

        if inside_comments:
            continue

        moment = parse_page_date_string(time_tag["datetime"])

        if moment:
            return moment

    return None


def article_extract(url, expected_title=None):
    """
    Возвращает (описание, картинка) для страницы статьи.
    Одна загрузка страницы вместо двух.
    """
    status, raw = request(
        url,
        timeout=25,
        retries=2,
    )

    if status != 200 or not raw:
        return "", "", None, False

    soup = BeautifulSoup(
        raw,
        "html.parser"
    )

    page_title_tag = soup.find("title")
    page_title = clean_text(
        page_title_tag.get_text(" ", strip=True)
        if page_title_tag else ""
    )

    if expected_title and page_title:
        similarity = title_similarity(
            expected_title,
            page_title
        )

        if similarity < 0.12 and len(expected_title.split()) >= 3:
            print(
                "Article title mismatch:",
                expected_title,
                "| page:",
                page_title
            )
            return "", "", None, True

    # JSON-LD вынимаем до очистки дерева: decompose
    # удалит script-теги вместе с разметкой.
    jsonld_records = []

    for script_tag in soup.select('script[type="application/ld+json"]'):
        payload_text = script_tag.string or script_tag.get_text()

        try:
            parsed = json.loads(payload_text or "{}")
        except Exception:
            continue

        if isinstance(parsed, dict):
            jsonld_records.append(parsed)
        elif isinstance(parsed, list):
            jsonld_records.extend(
                item
                for item in parsed
                if isinstance(item, dict)
            )

    for tag in soup([
        "script",
        "style",
        "nav",
        "footer",
        "header",
        "noscript",
        "iframe",
        "svg",
        "form",
        "aside",
    ]):
        tag.decompose()

    description = ""

    for selector in ARTICLE_SELECTORS:
        for container in soup.select(selector):
            paragraphs = [
                clean_text(p.get_text(" ", strip=True))
                for p in container.select("p")
            ]

            paragraphs = [
                paragraph
                for paragraph in paragraphs
                if len(paragraph) > 45
            ]

            unique_paragraphs = []
            paragraph_seen = set()

            for paragraph in paragraphs:
                key = paragraph.lower()

                if key in paragraph_seen:
                    continue

                if contains_unsupported_script(paragraph):
                    continue

                paragraph_seen.add(key)
                unique_paragraphs.append(paragraph)

            if unique_paragraphs:
                result = " ".join(
                    unique_paragraphs[:9]
                ).strip()

                if len(result) > 100:
                    description = result[:1600]
                    break

        if description:
            break

    # Мета-теги: требование og:type=article снято —
    # SPA-сайты (tanki.su) его не выставляют, из-за этого
    # у части новостей описание терялось и выходила заглушка.
    # Плюс общий отсев маркетинговых фраз со всего сайта
    # и проверка на связь описания с заголовком статьи.
    if not description:
        meta_selectors = [
            'meta[property="og:description"]',
            'meta[name="description"]',
            'meta[name="twitter:description"]',
        ]

        title_tokens = set()

        if expected_title:
            title_tokens = {
                token
                for token in normalize_title(expected_title).split()
                if len(token) >= 5
            }

        for selector in meta_selectors:
            tag = soup.select_one(selector)

            if not tag or not tag.get("content"):
                continue

            candidate = clean_text(tag["content"])

            if len(candidate) < 60:
                continue

            if contains_unsupported_script(candidate):
                continue

            if matches_generic_phrases(candidate):
                continue

            if title_tokens:
                description_tokens = set(
                    normalize_title(candidate).split()
                )

                if not (title_tokens & description_tokens):
                    print(
                        "Meta description rejected: unrelated to title."
                    )
                    continue

            description = candidate[:1600]
            break

    # JSON-LD как запасной путь (NewsArticle.description).
    if not description:
        for record in jsonld_records:
            if "description" not in record:
                continue

            candidate = clean_text(str(record.get("description", "")))

            if len(candidate) < 60:
                continue

            if contains_unsupported_script(candidate):
                continue

            description = candidate[:1600]
            break

    # Дата публикации статьи: JSON-LD, мета-теги, <time>.
    page_date = collect_page_dates(soup, jsonld_records)

    image = ""

    og_image = (
        soup.select_one('meta[property="og:image"]')
        or soup.select_one('meta[name="twitter:image"]')
    )

    if og_image and og_image.get("content"):
        src = clean_text(og_image["content"])

        if src.startswith("http"):
            image = src

    return description, image, page_date, True


# ============================================================
# WAR THUNDER (СНГ) — разбор списка новостей
# ============================================================

def parse_wt_ru(raw, base_url):
    """
    warthunder.ru: серверный HTML без JS. Смотрим все ссылки;
    карточка новости = ссылка с читаемым текстом и путём со
    словом news. Хост не строго проверяем: статьи СНГ-сайта
    могут вести на warthunder.com. Диагностика в логе покажет
    разметку, если снова 0.
    """
    soup = BeautifulSoup(raw, "html.parser")
    found = []
    seen = set()

    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    all_anchors = soup.select("a[href]")
    news_path_count = 0

    for anchor in all_anchors:
        href = anchor.get("href", "")

        if not href:
            continue

        absolute = urllib.parse.urljoin(base_url, href)
        parsed = urllib.parse.urlparse(absolute)

        if parsed.scheme not in ("http", "https"):
            continue

        path = parsed.path.lower()

        if "/news" not in path:
            continue

        news_path_count += 1

        # Страницу-раздел /ru/news не считаем новостью.
        if path.rstrip("/").endswith("/news"):
            continue

        title = clean_text(
            anchor.get_text(" ", strip=True)
            or anchor.get("aria-label", "")
            or anchor.get("title", "")
        )

        if not title or len(title) < 12:
            continue

        if title.lower().strip() in GENERIC_TITLES:
            continue

        absolute = normalize_url(absolute)

        if absolute in seen:
            continue

        seen.add(absolute)
        found.append({
            "title": title,
            "url": absolute,
            "description": "",
            "published_ts": 0,
            "image": "",
        })

    print(
        f"[wt-ru] anchors total: {len(all_anchors)}, "
        f"news-path links: {news_path_count}, "
        f"accepted: {len(found)}"
    )

    return found[:35]


# ============================================================
# TELEGRAM (официальные каналы) — общая логика
# ============================================================

# Служебные кнопки-ссылки в подписи постов («Сайт:», «Twitch:»)
# нельзя принимать за ссылку на статью.
TG_SOCIAL_LABELS = {
    "сайт", "twitch", "telegram", "x",
    "форум", "vk", "youtube", "вк",
}

# Посты-мемы и ролики: не новости.
TG_NOISE_MARKERS = ("#shorts", "#мем", "#вара")


def tg_channel_name(source):
    parsed = urllib.parse.urlparse(source["url"])
    parts = [
        part for part in parsed.path.split("/")
        if part
    ]

    return parts[-1] if parts else ""


def parse_telegram(raw, source):
    """
    t.me/s/<канал> - публичное превью официального Telegram-
    канала. Статичный HTML без защиты. Берём только посты
    со ссылкой на разрешённые сайты (source["hosts"]);
    мемы и видеоролики без ссылок пропускаем.
    """
    channel = re.escape(tg_channel_name(source))

    if not channel:
        return []

    permalink_re = re.compile(
        rf"https://t\.me/{channel}/\d+"
    )

    hosts = set(
        host.lower() for host in source.get("hosts", [])
    )

    if not hosts:
        return []

    soup = BeautifulSoup(raw, "html.parser")
    entries = []
    seen = set()

    for text_div in soup.select(
        '[class*="tgme_widget_message_text"]'
    ):
        text = clean_text(
            text_div.get_text(" ", strip=True)
        )

        if len(text) < 40:
            continue

        lowered = text.lower()

        if any(marker in lowered for marker in TG_NOISE_MARKERS):
            continue

        # Только посты со ссылкой на разрешённые сайты,
        # не считая служебных кнопок подписи.
        article_url = ""

        for anchor in text_div.find_all("a", href=True):
            href = anchor["href"]
            parsed = urllib.parse.urlparse(href)

            if parsed.scheme not in ("http", "https"):
                continue

            if parsed.netloc.lower() not in hosts:
                continue

            label = clean_text(
                anchor.get_text(" ", strip=True)
            ).lower()

            if label in TG_SOCIAL_LABELS:
                continue

            article_url = href
            break

        if not article_url:
            continue

        # Обрезаем служебные подписи поста.
        for marker in ("🔘", "📱", "⤵️"):
            index = text.find(marker)

            if index > 0:
                text = text[:index].strip()

        if len(text) < 40:
            continue

        # Блок сообщения: permalink и дата.
        block = text_div

        for _ in range(8):
            if block is None:
                break

            if block.find("time") is not None:
                break

            block = block.parent

        permalink = ""
        published_ts = 0
        image = ""

        if block is not None:
            permalink_anchor = block.find(
                "a", href=permalink_re
            )

            if permalink_anchor:
                permalink = permalink_anchor.get("href", "")

            time_tag = block.find("time")

            if time_tag and time_tag.get("datetime"):
                try:
                    moment = datetime.fromisoformat(
                        time_tag["datetime"].replace("Z", "+00:00")
                    )
                    published_ts = int(moment.timestamp())
                except (TypeError, ValueError):
                    published_ts = 0

            photo = block.select_one(
                '[class*="tgme_widget_message_photo_wrap"]'
            )

            if photo:
                style = photo.get("style", "")
                match = re.search(r"url\('([^']+)'\)", style)

                if match and match.group(1).startswith("http"):
                    image = match.group(1)

        if not permalink:
            continue

        permalink = normalize_url(permalink)

        if permalink in seen:
            continue

        seen.add(permalink)

        # Заголовок: первые 110 символов поста.
        if len(text) > 110:
            title = text[:110].rsplit(" ", 1)[0] + "…"
        else:
            title = text

        entries.append({
            "title": title,
            "url": permalink,
            "description": text[:1500],
            "published_ts": published_ts,
            "image": image,
        })

    return entries[:35]


# ============================================================
# SOURCE COLLECTION
# ============================================================

def get_entries(source):
    if source["kind"] == "steam":
        url = (
            STEAM_NEWS_API
            + f"?appid={source['appid']}"
            + "&l=russian&count=20&maxlength=1200"
        )
    else:
        url = source["url"]

    status, raw = request(
        url,
        timeout=30,
        retries=2,
    )

    if status != 200 or not raw:
        print(
            f"Source unavailable: {source['name']} "
            f"HTTP {status}"
        )
        return []

    try:
        if source["kind"] == "rss":
            entries = parse_rss(raw)

        elif source["kind"] == "steam":
            entries = parse_steam(raw)

        elif source["kind"] == "fapi":
            entries = parse_fortnite_api(raw)

        elif source["kind"] == "wt":
            entries = parse_wt_ru(raw, source["url"])

        elif source["kind"] == "tg":
            entries = parse_telegram(raw, source)

        else:
            entries = parse_html_listing(
                raw,
                source["url"]
            )

        print(
            f"{source['name']}: found {len(entries)} candidates."
        )

        return entries[:35]

    except Exception as error:
        print(
            f"Parse error {source['name']}: {error}"
        )
        return []


# ============================================================
# DEDUPLICATION BY TITLE
# ============================================================

def normalize_title(text):
    value = text.lower()
    value = re.sub(r"[^a-zа-яё0-9]+", " ", value)

    return " ".join(value.split())


def find_title_duplicate(state, game, title):
    """
    Одна и та же новость может прийти из нескольких
    источников (официальный сайт и Steam) с разными URL.
    Сравниваем нормализованный заголовок с историей:
    совпадение слов 60%+ считается дубликатом.
    """
    normalized = normalize_title(title)

    if len(normalized) < 10:
        return False

    tokens = set(normalized.split())

    if not tokens:
        return False

    for other_game, other_title in recent_titles(state):
        if other_game != game:
            continue

        other_tokens = set(
            normalize_title(other_title).split()
        )

        if not other_tokens:
            continue

        overlap = len(
            tokens & other_tokens
        ) / min(len(tokens), len(other_tokens))

        if overlap >= 0.6:
            return True

    return False


# ============================================================
# CLASSIFICATION
# ============================================================

def classify(title, description, source):
    text = (
        title + " " + description
    ).lower()

    if (
        re.search(r"\b(giveaway|give away|win prizes)\b", text)
        or re.search(r"раздач|розыгрыш", text)
    ):
        return "giveaway"

    if (
        re.search(r"\b(promo ?code|redeem code)\b", text)
        or re.search(r"промокод|код активации|инвайт", text)
    ):
        return "code"

    # "season" и одиночное "event" убраны: они встречаются
    # в половине новостей и делали всё подряд событием.
    # Кириллические основы без \b: он с русскими
    # окончаниями не работает.
    if (
        re.search(
            r"\b(tournament|championship|esports|competitive)\b",
            text,
        )
        or re.search(r"турнир|чемпионат|киберспорт|соревнован", text)
    ):
        return "event"

    if not source.get("official"):
        if (
            re.search(r"\b(leak|rumou?r)\b", text)
            or re.search(r"слух|утечк", text)
        ):
            return "rumor"

    return "news"


# ============================================================
# DISCORD NEWS PUBLICATION
# ============================================================

KIND_EMOJI = {
    "news": "📰",
    "event": "🏆",
    "code": "🎁",
    "giveaway": "🎉",
    "rumor": "👀",
}

KIND_LABEL = {
    "news": "Новость",
    "event": "Событие",
    "code": "Промокод",
    "giveaway": "Раздача",
    "rumor": "Слух — не подтверждено",
}


# Общие фразы-заглушки, которые сайты подставляют вместо
# описания конкретной новости (SEO-тексты со всего сайта).
GENERIC_DESCRIPTION_PHRASES = [
    "play free now",
    "battle royale that pits 100 players",
    "become the lone survivor",
    "free-to-play battle royale",
    "играйте бесплатно прямо сейчас",
    "станьте единственным выжившим",
    "высокий урон за выстрел",
]


def matches_generic_phrases(text):
    """
    True, если текст содержит маркетинговую заглушку
    вместо описания новости.
    """
    if not text:
        return False

    lowered = text.lower()

    return any(
        phrase in lowered
        for phrase in GENERIC_DESCRIPTION_PHRASES
    )


def is_unrelated_to_title(text, expected_title):
    """
    True, если описание не пересекается с заголовком статьи
    ни по одному значимому слову (описание «со всего сайта»).
    """
    if not expected_title:
        return False

    title_tokens = {
        token
        for token in normalize_title(expected_title).split()
        if len(token) >= 5
    }

    if not title_tokens:
        return False

    description_tokens = set(
        normalize_title(text).split()
    )

    return not (title_tokens & description_tokens)


def publish_post(source, entry, kind, state):
    title_source = clean_text(entry.get("title", ""))

    if not title_source:
        print("Rejected entry: empty title.")
        return False

    if contains_unsupported_script(title_source):
        print(
            "Rejected entry: unsupported script in title:",
            entry.get("url")
        )
        return False

    image = entry.get("image", "")

    # Страница статьи тянется всегда: список новостей отдаёт
    # обрывок, а полноценный текст живёт на самой странице.
    # Обрывок из списка используется только как запаска.
    article_text, fetched_image, page_date, page_loaded = article_extract(
        entry["url"],
        title_source
    )

    if fetched_image and not image:
        image = fetched_image

    now_dt = datetime.now(TZ)
    has_list_date = False

    try:
        has_list_date = int(entry.get("published_ts", 0)) > 0

    except (TypeError, ValueError):
        has_list_date = False

    # Проверка свежести по дате со страницы статьи:
    # старше MAX_ENTRY_AGE_DAYS - запись прошла, отсеиваем.
    if page_loaded and page_date is not None:
        age_seconds = (now_dt - page_date).total_seconds()

        if age_seconds > MAX_ENTRY_AGE_DAYS * 86400:
            print(
                f"Skipped stale article "
                f"(page date {page_date.date().isoformat()}): "
                f"{title_source[:70]}"
            )

            return "stale"

    # Работает ли акция-новость: окончания в тексте.
    # «до 20 декабря» - активно, «до 1 декабря» - прошло.
    if article_text:
        end_dates = parse_date_mentions(
            article_text,
            now_dt.date(),
        )

        if end_dates:
            latest_end = max(end_dates)

            if latest_end < now_dt.date():
                print(
                    f"Skipped ended promo "
                    f"(activity ended {latest_end.isoformat()}): "
                    f"{title_source[:70]}"
                )

                return "stale"

    # Страница без даты живёт по тексту: нет даты ни в списке,
    # ни на странице - публикуется только при наличии реального
    # текста статьи (от 400 знаков). Пустые разделы-хабы сайта
    # («Танковая школа», «Кубок Чемпионов» и подобные) отсекаются
    # этим правилом без всяких списков.
    if (
        page_loaded
        and page_date is None
        and not has_list_date
        and len(article_text) < 400
    ):
        print(
            "Skipped undated page without article text:",
            title_source[:70]
        )

        return "stale"

    description_source = ""

    # Полный текст со страницы статьи: отсев только маркетинговых
    # заглушек (тело статьи и так связано с заголовком).
    if article_text and not matches_generic_phrases(article_text):
        description_source = article_text

    # Запаска: обрывок из списка новостей, если страница статьи
    # не дала текста. Строгий фильтр: заглушки и «описания
    # со всего сайта» отбрасываются.
    if not description_source:
        snippet = clean_text(entry.get("description", ""))

        if snippet and not matches_generic_phrases(snippet) and not is_unrelated_to_title(snippet, title_source):
            description_source = snippet

    try:
        title_ru = translate(
            title_source,
            state
        )

    except TranslationUnsupportedError:
        print(
            "Source language unsupported; item marked seen:",
            entry["url"]
        )
        return "unsupported"

    if title_ru is None:
        if (
            usage_counter(state).get("chars", 0)
            >= TRANSLATION_DAILY_LIMIT - 1000
        ):
            return publish_original_language_post(
                source,
                entry,
                kind,
                state,
                title_source,
                title_source,
                description_source,
                image,
                False,
            )

        print(
            "Title translation failed; item left unseen:",
            entry["url"]
        )
        return False

    if description_source:
        description_ru = translate(
            description_source[:DESCRIPTION_TRANSLATE_LIMIT],
            state
        )

        if description_ru is None:
            if (
                usage_counter(state).get("chars", 0)
                >= TRANSLATION_DAILY_LIMIT - 1000
            ):
                return publish_original_language_post(
                    source,
                    entry,
                    kind,
                    state,
                    title_ru,
                    title_source,
                    description_source,
                    image,
                    True,
                )

            print(
                "Description translation failed; item left unseen:",
                entry["url"]
            )
            return False
    else:
        description_ru = (
            "Краткое описание недоступно — вся суть в заголовке. "
            "Подробности в первоисточнике по ссылке ниже."
        )

    if not is_valid_russian_result(title_ru):
        print("Rejected post: title is not valid Russian.")
        return False

    if contains_unsupported_script(description_ru):
        print("Rejected post: unsupported script in description.")
        return False

    version = source["version"]
    title = clean_text(title_ru)[:250]

    description_text = clean_text(description_ru)[:3900]

    # Оригинальный заголовок блок-цитатой в конце описания:
    # переводы патчей и слухов иногда искажают названия,
    # читатель сможет загуглить первоисточник.
    if normalize_title(title_ru) != normalize_title(title_source):
        description_text += (
            "\n\n> " + clean_text(title_source)[:200]
        )

    embed = {
        "title": title,
        "url": entry["url"],
        "description": description_text[:4096],
        "color": KIND_COLORS.get(kind, 0x5865F2),
        "footer": {
            "text": (
                f"{source['name']} • {version} • "
                f"{KIND_LABEL[kind]}"
            )[:250]
        },
    }

    if image:
        embed["image"] = {"url": image}

    # URL только внутри embed: без ссылки в тексте сообщения
    # Discord не рисует дубль-превью под постом.
    payload = {
        "name": (
            f"{KIND_EMOJI[kind]} {version}: {title}"
        )[:100],
        "auto_archive_duration": 1440,
        "message": {
            "content": "",
            "embeds": [embed],
            "allowed_mentions": {"parse": []},
        },
        "applied_tags": [
            GAME_TAGS[source["game"]],
            TYPE_TAGS[kind],
        ],
    }

    discord(
        "POST",
        f"/channels/{FORUM_ID}/threads",
        payload,
    )

    return True


# ============================================================
# PROMO CODE EXTRACTION
# ============================================================

CODE_KEYWORD_RE = re.compile(
    r"промокод|подарочн|инвайт|бонус[- ]?код|код активации"
    r"|invite code|promo code|bonus code|redeem code",
    re.IGNORECASE,
)

CODE_TOKEN_RE = re.compile(r"\b[A-Z][A-Z0-9]{5,19}\b")

# Слова, которые похожи на код, но им не являются.
CODE_STOPWORDS = {
    "STEAM", "FREE", "NEW", "UPDATE", "PATCH", "GAME",
    "EVENT", "SHOP", "NEWS", "BONUS", "CODE", "PROMO",
    "ROBLOX", "PUBG", "MOBILE", "TANKS", "BLITZ",
    "THUNDER", "FORTNITE", "LESTA", "GIVEAWAY", "REDEEM",
    "DISCORD", "TWITCH", "YOUTUBE", "STREAM", "SEASON",
    "BATTLE", "ROYALE", "ROUNDS", "DEATHMATCH",
}



PENDING_DELIVER_PER_RUN = 100


def publish_original_language_post(
    source,
    entry,
    kind,
    state,
    title_text,
    title_orig,
    description_source,
    image,
    title_ru_done,
):
    """
    Лимит переводчика исчерпан: пост выходит на языке
    оригинала, русский перевод доставляется в этот же
    тред на следующем прогоне.
    """
    key = digest(source["game"] + "|" + entry.get("url", ""))

    note = (
        "🌐 Публикация на языке оригинала: дневной лимит "
        "переводчика исчерпан. Русский перевод появится "
        "в этом треде при следующем прогоне."
    )

    body = clean_text(description_source or "")[:3400]

    if body:
        body = body + "\n\n" + note
    else:
        body = note

    embed = {
        "title": title_text[:250],
        "url": entry.get("url", ""),
        "description": body[:4096],
        "color": KIND_COLORS.get(kind, KIND_COLORS["news"]),
        "footer": {
            "text": (
                f"{source['name']} • {source['version']} • "
                f"{KIND_LABEL.get(kind, 'Новость')} • перевод ожидается"
            )[:250]
        },
    }

    if image:
        embed["image"] = {"url": image}

    response = discord(
        "POST",
        f"/channels/{FORUM_ID}/threads",
        {
            "name": (
                f"{KIND_EMOJI[kind]} {source['version']}: "
                f"{title_text}"
            )[:100],
            "auto_archive_duration": 1440,
            "message": {
                "content": "",
                "embeds": [embed],
                "allowed_mentions": {"parse": []},
            },
            "applied_tags": [
                GAME_TAGS[source["game"]],
                TYPE_TAGS[kind],
            ],
        },
    )

    thread_id = response.get("id", "")

    if thread_id:
        pending = state.get("pending_translation")

        if not isinstance(pending, dict):
            pending = {}
            state["pending_translation"] = pending

        pending[key] = {
            "thread_id": thread_id,
            "date": today(),
            "kind": kind,
            "url": entry.get("url", ""),
            "title_orig": title_orig[:250],
            "description_orig": (
                description_source or ""
            )[:DESCRIPTION_TRANSLATE_LIMIT],
            "title_ru_done": bool(title_ru_done),
            "attempts": 0,
        }

    print(
        "Published in original language (translation pending):",
        entry.get("url")
    )

    return True


def deliver_pending_translations(state):
    """
    Доставляет русские переводы в треды, опубликованные
    на языке оригинала в предыдущие прогоны.
    """
    pending = state.get("pending_translation")

    if not isinstance(pending, dict) or not pending:
        return

    keep = {}
    delivered = 0

    for key, record in pending.items():
        if not isinstance(record, dict):
            continue

        if not record.get("thread_id"):
            continue

        # Сегодняшние публикации ждут завтрашнего дня:
        # лимит ещё не обновился.
        if record.get("date") == today():
            keep[key] = record
            continue

        attempts = int(record.get("attempts", 0))

        if attempts >= 3:
            continue

        if delivered >= PENDING_DELIVER_PER_RUN:
            keep[key] = record
            continue

        description_ru = ""

        description_orig = record.get("description_orig", "")

        if description_orig:
            description_ru = translate(description_orig, state) or ""

        title_ru_done = record.get("title_ru_done")

        if title_ru_done and not description_ru:
            continue

        if not title_ru_done:
            title_ru = translate(
                record.get("title_orig", ""),
                state
            )

            if not title_ru:
                # Перевод недоступен (переводчики заблокированы)
                # - попытка не сжигается, запись ждёт следующего
                # прогона. Счётчик растёт только при ошибках
                # доставки в Discord.
                keep[key] = record
                continue
        else:
            title_ru = ""

        if not title_ru_done and description_ru:
            text = (
                f"**{title_ru}**\n\n{description_ru}"
            )
        elif description_ru:
            text = description_ru
        else:
            text = title_ru

        embed = {
            "title": "🌐 Русский перевод"[:250],
            "url": record.get("url", ""),
            "description": text[:4000],
            "color": KIND_COLORS.get(
                record.get("kind", "news"),
                KIND_COLORS["news"],
            ),
            "footer": {"text": "Русский перевод"},
        }

        try:
            discord(
                "POST",
                f"/channels/{record['thread_id']}/messages",
                {
                    "content": "🌐 **Русский перевод:**",
                    "embeds": [embed],
                    "allowed_mentions": {"parse": []},
                },
            )

            delivered += 1

        except Exception as error:
            record["attempts"] = attempts + 1
            keep[key] = record
            print(f"Pending translation delivery failed: {error}")

    state["pending_translation"] = keep


def extract_promo_codes(text):
    """
    Ищет коды рядом со словами «промокод», «инвайт» и т.п.
    Код = слово капсом из 6-20 латинских символов/цифр
    в одном предложении с ключевым словом.
    """
    if not text:
        return []

    found = []

    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if not CODE_KEYWORD_RE.search(sentence):
            continue

        for token in CODE_TOKEN_RE.findall(sentence):
            if token in CODE_STOPWORDS:
                continue

            if token not in found:
                found.append(token)

    return found


def code_registry_key(code):
    return digest("code|" + code.upper())


def code_registry(state):
    posted = state.get("posted_codes")

    if not isinstance(posted, dict):
        posted = {}
        state["posted_codes"] = posted

    return posted


# ============================================================
# NEWS RUNNER
# ============================================================

def stale_marker(state, seen_list, key):
    seen_list.append(key)
    state["seen"] = seen_list[-SEEN_LIMIT:]
    save_state(state)


def cleanup_translation_failures(state):
    """
    Записи сбоев перевода имеют смысл только в день сбоя:
    на следующий день счётчик попыток начинается заново.
    """
    failures = state.get("translation_failures")

    if isinstance(failures, dict) and failures:
        state["translation_failures"] = {
            key: record
            for key, record in failures.items()
            if isinstance(record, dict)
            and record.get("date") == today()
        }


def run_news():
    state = load_state()

    cleanup_translation_failures(state)
    deliver_pending_translations(state)

    seen_list = ordered_seen(state)
    seen = set(seen_list)

    count = 0
    blocked = False
    failed_sources = 0

    now_ts = int(time.time())
    age_limit = MAX_ENTRY_AGE_DAYS * 86400

    for source in SOURCES + RUMOUR_SOURCES:
        if blocked:
            break

        entries = get_entries(source)

        if not entries:
            failed_sources += 1

        for entry in entries:
            url = normalize_url(entry.get("url", ""))

            if not url:
                continue

            entry["url"] = url

            key = digest(
                source["game"] + "|" + url
            )

            if key in seen:
                continue

            # Фильтр по дате: бэклог старше N суток
            # помечается просмотренным и не публикуется.
            published_ts = entry.get("published_ts", 0)

            try:
                published_ts = int(published_ts)

            except (TypeError, ValueError):
                published_ts = 0

            if published_ts > 0 and (now_ts - published_ts) > age_limit:
                print(
                    f"Skipped stale entry ({MAX_ENTRY_AGE_DAYS}d+): "
                    f"{entry['title'][:80]}"
                )

                seen.add(key)
                stale_marker(state, seen_list, key)
                continue

            if not entry.get("title"):
                continue

            if contains_unsupported_script(entry["title"]):
                print(
                    "Skipped unsupported-language title:",
                    entry["title"]
                )
                continue

            # Незнакомые языки помечаются просмотренными,
            # чтобы не гонять их по кругу при каждом запуске.
            if not is_safe_source_text(entry["title"]):
                print(
                    "Skipped unsupported-language item (marked seen):",
                    url
                )

                seen.add(key)
                stale_marker(state, seen_list, key)
                continue

            # Дедупликация: одна новость из разных источников
            # (официальный сайт и Steam) публикуется один раз.
            if find_title_duplicate(state, source["game"], entry["title"]):
                print(
                    "Skipped duplicate headline (marked seen):",
                    url
                )

                seen.add(key)
                stale_marker(state, seen_list, key)
                continue

            kind = classify(
                entry["title"],
                entry.get("description", ""),
                source,
            )

            if kind == "rumor" and source.get("official"):
                kind = "news"

            if (
                kind != "rumor"
                and not source.get("official")
            ):
                continue

            # Временные коды: если все коды этой новости
            # уже публиковались - новость не повторяем.
            posted_codes = code_registry(state)

            if kind == "code":
                found_codes = extract_promo_codes(
                    entry["title"]
                    + " "
                    + entry.get("description", "")
                )

                if found_codes and all(
                    code_registry_key(code) in posted_codes
                    for code in found_codes
                ):
                    print(
                        "Skipped news: all promo codes already posted:",
                        url
                    )

                    seen.add(key)
                    stale_marker(state, seen_list, key)
                    continue

            # Лимит Roblox-промокодов: пять за прогон.
            if (
                source["game"] == "roblox"
                and kind == "code"
            ):
                roblox_code_count = state.get(
                    "_roblox_codes_this_run",
                    0
                )

                if roblox_code_count >= CODES_LIMIT_PER_RUN:
                    print(
                        "Roblox code limit reached for this run."
                    )
                    continue

            try:
                published = publish_post(
                    source,
                    entry,
                    kind,
                    state
                )

            except DiscordBlockedError as error:
                print(
                    "Discord blocked API requests (40333). "
                    "Stopping the news run to avoid repeated failures."
                )
                print(str(error))
                blocked = True
                break

            except Exception as error:
                print(
                    f"Publication failed for {url}: {error}"
                )
                continue

            # Устаревшая запись (дата на странице старше лимита,
            # окончившаяся акция или пустая страница без даты):
            # помечается просмотренной без попыток перевода.
            if published == "stale":
                seen.add(key)
                stale_marker(state, seen_list, key)
                continue

            # URL, чей перевод детерминированно невозможен
            # (испанский, немецкий...), помечается просмотренным.
            if published == "unsupported":
                seen.add(key)
                stale_marker(state, seen_list, key)
                continue

            # Перевод не удался (сеть/лимит): после двух
            # неудачных прогонов URL больше не гоняем.
            if not published:
                failures = state.setdefault(
                    "translation_failures",
                    {}
                )

                if not isinstance(failures, dict):
                    failures = {}
                    state["translation_failures"] = failures

                record = failures.get(key)

                if not isinstance(record, dict):
                    record = {"runs": 0, "date": today()}
                    failures[key] = record

                record["runs"] = int(
                    record.get("runs", 0)
                ) + 1
                record["date"] = today()

                if record["runs"] >= 2:
                    print(
                        "Translation failed twice; item marked seen:",
                        url
                    )

                    seen.add(key)
                    stale_marker(state, seen_list, key)
                    save_state(state)
                    continue

            if published:
                seen.add(key)
                seen_list.append(key)
                count += 1

                # Временные коды из опубликованной новости
                # попадают в реестр: этот код больше никогда
                # не повторится ни в новостях, ни в codes.
                if kind == "code":
                    for code in extract_promo_codes(
                        entry["title"]
                        + " "
                        + entry.get("description", "")
                    ):
                        posted_codes[code_registry_key(code)] = today()

                # Запоминаем нормализованный заголовок
                # для дедупликации в будущих прогонах.
                append_recent_title(
                    state,
                    source["game"],
                    normalize_title(entry["title"])
                )

                if (
                    source["game"] == "roblox"
                    and kind == "code"
                ):
                    state["_roblox_codes_this_run"] = (
                        state.get("_roblox_codes_this_run", 0) + 1
                    )

                state["seen"] = seen_list[-SEEN_LIMIT:]

                save_state(state)

                print(
                    f"Published: {source['name']} — "
                    f"{entry['title']}"
                )

                time.sleep(1.0)

            if count >= MAX_POSTS_PER_RUN:
                break

        if count >= MAX_POSTS_PER_RUN:
            break

    state["seen"] = seen_list[-SEEN_LIMIT:]
    state.pop("_roblox_codes_this_run", None)
    save_state(state)

    if blocked:
        print(
            f"News run aborted after Discord block. "
            f"Published before block: {count}"
        )

        send_admin_alert(
            "⚠️ Бот новостей остановлен: Discord блокирует запросы "
            "(40333). Проверьте User-Agent и статус Actions."
        )

    else:
        print(
            f"News run finished. Published: {count}"
        )

        # Алерт о массовой недоступности источников:
        # если не опубликовано ничего и больше половины
        # источников вернули пусто или ошибку.
        total_sources = len(SOURCES) + len(RUMOUR_SOURCES)

        if (
            count == 0
            and failed_sources > total_sources // 2
        ):
            send_admin_alert(
                "⚠️ Бот новостей: ни одна публикация за прогон, "
                f"источников недоступно: {failed_sources}/{total_sources}. "
                "Проверьте лог GitHub Actions."
            )


# ============================================================
# NEWS INIT
# ============================================================

def news_init():
    """
    Помечает текущие публикации всех источников как
    просмотренные, ничего не публикуя. Данные магазина,
    счётчик публикаций и прочие поля state.json не трогаются.
    """
    state = load_state()

    seen_list = ordered_seen(state)
    seen = set(seen_list)

    before = len(seen_list)
    added = 0
    total = 0

    for source in SOURCES + RUMOUR_SOURCES:
        entries = get_entries(source)

        source_new = 0

        for entry in entries:
            url = normalize_url(entry.get("url", ""))

            if not url:
                continue

            total += 1

            key = digest(
                source["game"] + "|" + url
            )

            if key in seen:
                continue

            seen.add(key)
            seen_list.append(key)
            added += 1
            source_new += 1

            if entry.get("title"):
                append_recent_title(
                    state,
                    source["game"],
                    normalize_title(entry["title"])
                )

        print(
            f"[init] {source['name']}: "
            f"{len(entries)} entries, {source_new} newly marked."
        )

    state["seen"] = seen_list[-SEEN_LIMIT:]
    save_state(state)

    print(
        f"News init finished. Found {total} entries, "
        f"marked {added} as seen. "
        f"Seen list size: {before} -> {len(state['seen'])}."
    )
    print(
        "Shop data untouched: "
        f"shop={'shop' in state}, "
        f"number_marker_migrated="
        f"{state.get('number_marker_migrated')}"
    )
# ============================================================
# FORTNITE SHOP
# ============================================================



ITEMSHOP_API_URL = "https://itemshop.gg/api/v1/shop/fortnite"


def shop_fetch():
    """
    Данные магазина из API itemshop.gg: дата, число предметов
    и до 10 готовых картинок-коллажей с ценами.
    """
    status, raw = request(
        ITEMSHOP_API_URL,
        timeout=60,
        retries=2,
    )

    if status != 200 or not raw:
        raise RuntimeError(
            f"ItemShop API unavailable: HTTP {status}"
        )

    try:
        obj = json.loads(raw.decode("utf-8"))

    except ValueError as error:
        raise RuntimeError(f"ItemShop JSON parse error: {error}")

    data = obj.get("data") or {}
    images = data.get("images") or []

    if not images:
        raise RuntimeError("API не вернул изображения магазина.")

    if not all(
        isinstance(url, str) and url.startswith(("https://", "http://"))
        for url in images
    ):
        raise RuntimeError("API вернул некорректные ссылки на изображения.")

    date = data.get("shopDate")
    count = data.get("itemCount")

    if date is None or count is None:
        raise RuntimeError("API вернул неполные данные магазина.")

    return date, count, images[:10]


def build_shop_embeds(date, count, images, number):
    """
    Картинки магазина в embed'ы Discord. Первый embed - шапка
    с датой и числом предметов, последний - счётчик публикаций.
    """
    embeds = []

    for index, image_url in enumerate(images):
        embed = {
            "color": 0x7855FF,
            "image": {"url": image_url},
        }

        if index == 0:
            embed["title"] = "🛒 МАГАЗИН FORTNITE"
            embed["description"] = (
                f"📅 Дата магазина: **{date}**\n"
                f"🎁 Всего предметов: **{count}**"
            )

        if index == len(images) - 1:
            embed["footer"] = {"text": f"🛒 #{number}"}

        embeds.append(embed)

    return embeds


def shop_message_matches(message, date, count, images, number):
    """
    Проверка: пост в треде уже показывает ровно этот магазин
    с этим номером публикации. Экономит патчи и пинги.
    """
    embeds = message.get("embeds", [])

    if len(embeds) != len(images) or not embeds:
        return False

    expected_description = (
        f"📅 Дата магазина: **{date}**\n"
        f"🎁 Всего предметов: **{count}**"
    )

    if embeds[0].get("description") != expected_description:
        return False

    old_images = [
        (embed.get("image") or {}).get("url")
        for embed in embeds
    ]

    if old_images != images:
        return False

    expected_footer = f"🛒 #{number}"

    if (embeds[-1].get("footer") or {}).get("text") != expected_footer:
        return False

    for embed in embeds[:-1]:
        if embed.get("footer"):
            return False

    return True


def shop_number_from_embeds(message):
    """
    Номер публикации из футера «🛒 #N» в embed'ах сообщения.
    """
    for embed in message.get("embeds", []):
        footer = (embed.get("footer") or {}).get("text", "")

        match = re.fullmatch(r"🛒 #(\d+)", footer)

        if match:
            return int(match.group(1))

    return None


def get_guild_id():
    """
    ID гильдии берём у самого канала форума: он всегда отвечает
    с полем guild_id. Кэшируем на один вызов функции.
    """
    data = discord(
        "GET",
        f"/channels/{FORUM_ID}",
    )

    guild_id = str((data or {}).get("guild_id", ""))

    if not guild_id:
        raise RuntimeError("Не удалось определить guild_id форума.")

    return guild_id


def shop_thread_info(thread, bot_id):
    """
    Из треда достаём первое сообщение бота и вычитываем номер
    публикации и дату магазина. Возвращает (thread_id, number,
    shop_date) или None, если это не тред магазина бота.
    """
    if str(thread.get("owner_id", "")) != bot_id:
        return None

    if thread.get("name", "") != "🛒 МАГАЗИН FORTNITE":
        return None

    thread_id = str(thread.get("id", ""))

    if not thread_id:
        return None

    try:
        messages = discord(
            "GET",
            f"/channels/{thread_id}/messages?limit=3",
        )

    except Exception:
        return None

    for message in messages or []:
        if message.get("author", {}).get("id") != bot_id:
            continue

        number = shop_number_from_embeds(message)

        if number is None:
            continue

        description = ""

        for embed in message.get("embeds", []):
            if embed.get("title") == "🛒 МАГАЗИН FORTNITE":
                description = embed.get("description", "") or ""
                break

        date_match = re.search(
            r"Дата магазина: \*\*(\d{4}-\d{2}-\d{2})\*\*",
            description,
        )
        shop_date = date_match.group(1) if date_match else None

        return (thread_id, number, shop_date)

    return None


def find_shop_thread(bot_id):
    """
    Fallback-поиск треда магазина. Эндпоинт
    /channels/{id}/threads/active Discord удалил - активные
    треды берём через /guilds/{guild_id}/threads/active,
    а архивированные добираем через /threads/archived/public
    самого форума. Возвращает (thread_id, number, shop_date)
    с наибольшим номером публикации или (None, 0, None).
    """
    candidates = []

    try:
        guild_id = get_guild_id()

        data = discord(
            "GET",
            f"/guilds/{guild_id}/threads/active",
        )

        candidates.extend((data or {}).get("threads") or [])

    except Exception as error:
        print("Не удалось получить активные треды гильдии:", error)

    try:
        data = discord(
            "GET",
            f"/channels/{FORUM_ID}/threads/archived/public",
        )

        candidates.extend((data or {}).get("threads") or [])

    except Exception as error:
        print("Не удалось получить архивные треды форума:", error)

    best = None
    highest_number = 0

    for thread in candidates:
        info = shop_thread_info(thread, bot_id)

        if info and info[1] > highest_number:
            highest_number = info[1]
            best = info

    if best:
        print(
            f"Найден существующий тред магазина: "
            f"{best[0]} (#{best[1]}, дата {best[2]})."
        )

    return best or (None, 0, None)


def run_shop():
    """
    Магазин Fortnite в картинном формате: сетка изображений
    из itemshop.gg с ценами, шапка с датой и числом предметов,
    счётчик публикаций «🛒 #N». Пост живёт в форуме отдельным
    тредом с тегами «Fortnite» и «Магазин», пинг роли под
    спойлером.

    Если state потерян (сброшен или не сохранился), бот ищет
    сегодняшний тред магазина среди активных тредов форума
    и подхватывает его вместо создания дубля.
    """
    state = load_state()

    shop_state = state.get("shop")

    if not isinstance(shop_state, dict):
        shop_state = {}

    last_number = int(shop_state.get("last_number", 0))
    posted_date = shop_state.get("posted_date")
    thread_id = shop_state.get("thread_id")

    today_string = today()

    existing_message = None
    number = last_number + 1

    if posted_date == today_string and thread_id:
        try:
            existing_message = discord(
                "GET",
                f"/channels/{thread_id}/messages/{thread_id}",
            )
            number = last_number or 1

        except Exception as error:
            print("Сохранённый тред магазина недоступен:", error)
            existing_message = None

    date, count, images = shop_fetch()

    # State молчит - ищем сегодняшний тред в форуме, чтобы
    # не плодить дубли.
    if existing_message is None:
        bot_id = get_bot_id()
        found_id, found_number, found_date = find_shop_thread(bot_id)

        if found_id:
            if found_date == today_string:
                try:
                    existing_message = discord(
                        "GET",
                        f"/channels/{found_id}/messages/{found_id}",
                    )
                    number = found_number or last_number + 1
                    thread_id = found_id

                    state["shop"] = {
                        "last_number": number,
                        "posted_date": today_string,
                        "thread_id": found_id,
                    }
                    save_state(state)

                    print(
                        "Тред магазина подхвачен из форума, "
                        "state восстановлен."
                    )

                except Exception as error:
                    print("Найденный тред недоступен:", error)
                    existing_message = None

            else:
                # Вчерашний тред: номер продолжаем, но пост новый.
                last_number = max(last_number, found_number)
                number = last_number + 1

    embeds = build_shop_embeds(date, count, images, number)

    if existing_message:
        if shop_message_matches(
            existing_message, date, count, images, number
        ):
            print(
                f"Магазин не изменился. "
                f"Публикация #{number} актуальна."
            )
            return

        if number == last_number:
            new_content = existing_message.get("content", "")

        else:
            new_content = "🔄 **МАГАЗИН ОБНОВЛЁН**"

        try:
            discord(
                "PATCH",
                f"/channels/{thread_id}/messages/{thread_id}",
                {
                    "content": new_content,
                    "embeds": embeds,
                    "allowed_mentions": {"parse": []},
                },
            )

            print(f"Публикация #{number} обновлена!")
            return

        except Exception as error:
            print("Не удалось обновить пост, создаю новый:", error)
            existing_message = None
            number = last_number + 1
            embeds = build_shop_embeds(date, count, images, number)

    content = (
        f"||<@&{FORTNITE_ROLE_ID}>||\n"
        "✨ **НОВЫЙ МАГАЗИН FORTNITE** ✨"
    )

    created = discord(
        "POST",
        f"/channels/{FORUM_ID}/threads",
        {
            "name": "🛒 МАГАЗИН FORTNITE",
            "auto_archive_duration": 1440,
            "message": {
                "content": content,
                "embeds": embeds,
                "allowed_mentions": {"parse": ["roles"]},
            },
            "applied_tags": [
                GAME_TAGS["fortnite"],
                TYPE_TAGS["shop"],
            ],
        },
    )

    new_thread_id = created.get("id")

    if not new_thread_id:
        raise RuntimeError("Discord не вернул ID созданного треда.")

    state["shop"] = {
        "last_number": number,
        "posted_date": today_string,
        "thread_id": new_thread_id,
    }
    save_state(state)

    print(f"Создана новая публикация #{number}!")
    print("Дата магазина:", date)
    print("Изображений:", len(images))


def shop_safe():
    """
    Обёртка: при сбое itemshop.gg алерт в админ-канал
    и ошибка в лог, чтобы прогон был помечен как упавший.
    """
    try:
        run_shop()

    except Exception as error:
        print("Shop error:", error)
        send_admin_alert(
            "⚠️ **Ошибка публикации магазина Fortnite**\n"
            f"Описание: `{str(error)[:1200]}`"
        )
        raise


# ============================================================
# PROMO CODES (все игры)
# ============================================================
# Код публикуется ровно один раз навсегда: реестр posted_codes
# в state.json (game|code). Источник — живые страницы с
# актуальными кодами; для Лесты дополнительно вечнозелёные
# словари выше. War Thunder в списке нет: открытых промокодов
# у Gaijin нет, коды приходят только в новостях (run_news
# классифицирует их в тег code автоматически).
# Новый источник: добавить словарь с game/version/name/url —
# и он подхватится без правки логики.

CODES_LIMIT_PER_RUN = 8

CODE_SOURCES = [
    {
        "game": "roblox",
        "version": "Roblox",
        "name": "Roblox Wiki (Fandom)",
        "url": "https://roblox.fandom.com/wiki/Promo_code",
        "official": False,
    },
    {
        "game": "lesta",
        "version": "Мир танков",
        "name": "tanki.su (официальные коды)",
        "url": "https://tanki.su/ru/content/guide/bonus_codes/",
        "official": True,
    },
    {
        "game": "lesta",
        "version": "Tanks Blitz",
        "name": "WARGM Tanks Blitz коды",
        "url": "https://wargm.ru/blog/76291/promokody_tanki_blic",
        "official": False,
    },
    {
        "game": "fortnite",
        "version": "Fortnite",
        "name": "WARGM промокоды Fortnite",
        "url": "https://wargm.ru/promocodes/fortnite",
        "official": False,
    },
    {
        "game": "pubg",
        "version": "PUBG Mobile",
        "name": "Esports.ru промокоды PUBG Mobile",
        "url": (
            "https://esports.ru/pubg-mobile/articles/"
            "promokody-pubg-mobile-2026/"
        ),
        "official": False,
    },
]

ACTIVATION_HINTS = {
    "roblox": (
        "Активировать: roblox.com/redeem или в игре "
        "(меню подарочных карт)."
    ),
    "lesta": (
        "Активировать: личный кабинет tanki.su / lesta.ru "
        "→ «Активировать код Lesta». Инвайт-код — только при "
        "регистрации нового аккаунта."
    ),
    "fortnite": (
        "Активировать: epicgames.com/fortnite/ru/redeem "
        "после входа в аккаунт Epic."
    ),
    "pubg": (
        "Активировать: pubgmobile.com/redeem — код и ваш "
        "Character ID. Каждый код срабатывает один раз."
    ),
    "war_thunder": (
        "Активировать: warthunder.com, личный кабинет → "
        "«Активировать промокод»."
    ),
}

CODE_SHAPE_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-_]{2,28}[A-Z0-9]$")

CODE_TOKEN_STOPWORDS = {
    "CODE", "CODES", "PROMO", "PROMOCODE", "REWARD", "REWARDS",
    "STATUS", "ACTIVE", "EXPIRED", "WORKING", "GIFT", "ROBLOX",
    "FORTNITE", "PUBG", "BLITZ", "FREE", "NEW", "GAME", "GAMES",
    "NEWS", "STEAM", "DISCORD", "TELEGRAM", "TOTAL", "NONE",
    "TRUE", "FALSE", "GIVEAWAY", "ITEM", "ITEMS", "SHOP", "GET",
    "NOW", "GOLD", "SILVER", "VBUCKS", "DAILY", "EVENT",
}

EXPIRED_TEXT_RE = re.compile(
    r"истёк|истек|устарев|expired|не действ|не работает|недоступен",
    re.I,
)


def normalize_code_token(value):
    """
    Код = капс-токен 4-30 символов из латиницы/цифр (плюс - и _).
    Чистые числа, слова-шапки таблиц и короткие слова без цифр
    отсеиваются.
    """
    token = clean_text(value).upper().strip()
    token = token.strip("\"'\"` ")

    if not (4 <= len(token) <= 30):
        return ""

    if not CODE_SHAPE_RE.match(token):
        return ""

    if token in CODE_TOKEN_STOPWORDS:
        return ""

    if token.isdigit():
        return ""

    if not re.search(r"\d", token) and len(token) < 6:
        return ""

    return token


def heading_expired(element):
    heading = element.find_previous(["h2", "h3", "h4"])

    if heading:
        text = clean_text(heading.get_text(" ", strip=True))

        if EXPIRED_TEXT_RE.search(text):
            return True

    return False


def extract_code_items(raw):
    """
    Достаёт промокоды из HTML-страниц источников: таблицы
    (код + награда) и отдельно выделенные теги code/strong/b.
    Секции и таблицы с пометками об истечении срока
    пропускаются.
    """
    soup = BeautifulSoup(raw, "html.parser")

    for tag in soup(["script", "style", "noscript", "svg", "footer"]):
        tag.decompose()

    items = []

    for table in soup.select("table"):
        if heading_expired(table):
            continue

        for row in table.select("tr"):
            cells = [
                clean_text(cell.get_text(" ", strip=True))
                for cell in row.select("td, th")
            ]
            cells = [cell for cell in cells if cell]

            if len(cells) < 2:
                continue

            if EXPIRED_TEXT_RE.search(" ".join(cells)):
                continue

            for index, cell in enumerate(cells):
                code = normalize_code_token(cell)

                if not code:
                    continue

                reward_parts = cells[:index] + cells[index + 1:]
                reward = " — ".join(reward_parts)[:300]

                items.append({
                    "code": code,
                    "reward": (
                        reward
                        or "Награда указана на странице источника."
                    ),
                })
                break

    for tag in soup.select("code, strong, b"):
        if heading_expired(tag):
            continue

        code = normalize_code_token(
            tag.get_text(" ", strip=True)
        )

        if not code:
            continue

        parent = tag.parent
        reward = ""

        if parent:
            reward = clean_text(
                parent.get_text(" ", strip=True)
            )[:300]

        items.append({
            "code": code,
            "reward": (
                reward or "Награда указана на странице источника."
            ),
        })

    unique_items = []
    seen_codes = set()

    for item in items:
        if item["code"] in seen_codes:
            continue

        seen_codes.add(item["code"])
        unique_items.append(item)

    return unique_items[:30]


def publish_code_post(source, item, state):
    """
    Публикация промокода в форум: теги игры + тег code.
    Публикация без обязательного перевода: страница кодов
    на русском отдаёт русский текст; английский текст
    переводится, при сбое публикуется с пометкой.
    """
    code = item["code"]
    reward = clean_text(item["reward"])

    if not reward:
        reward = "Награда указана на странице источника."

    if is_mostly_english(reward):
        try:
            translated = translate(reward, state)
        except TranslationUnsupportedError:
            translated = None

        if translated:
            reward = translated
        else:
            reward = (
                reward
                + "\n\n(описание на английском — подробности "
                "по ссылке ниже)"
            )

    version = source["version"]
    hint = ACTIVATION_HINTS.get(source["game"], "")

    description = (
        f"**Код:** `{code}`\n\n"
        f"{reward}"
    )

    if hint:
        description = description + f"\n\n{hint}"

    embed = {
        "title": f"🎁 {version}: промокод {code}"[:250],
        "url": source["url"],
        "description": description[:4096],
        "color": KIND_COLORS["code"],
        "footer": {
            "text": (
                f"{source['name']} • {version} • "
                f"{KIND_LABEL['code']}"
            )[:250]
        },
    }

    payload = {
        "name": f"🎁 {version}: промокод {code}"[:100],
        "auto_archive_duration": 1440,
        "message": {
            "content": "",
            "embeds": [embed],
            "allowed_mentions": {"parse": []},
        },
        "applied_tags": [
            GAME_TAGS[source["game"]],
            TYPE_TAGS["code"],
        ],
    }

    discord(
        "POST",
        f"/channels/{FORUM_ID}/threads",
        payload,
    )

    print(f"Published code: {version} — {code}")

    return True


def run_codes():
    """
    Режим codes: сбор промокодов по всем играм и публикация
    каждого кода ровно один раз навсегда.
    """
    state = load_state()

    posted = state.get("posted_codes")

    if not isinstance(posted, dict):
        posted = {}

    state["posted_codes"] = posted

    evergreen = []

    for code, description in LESTA_EVERGREEN_CODES.items():
        evergreen.append({
            "game": "lesta",
            "version": "Мир танков",
            "name": "Вечнозелёный код Лесты",
            "url": LESTA_REDEEM_URL,
            "code": code,
            "reward": description,
        })

    for code, description in TANKS_BLITZ_EVERGREEN_CODES.items():
        evergreen.append({
            "game": "lesta",
            "version": "Tanks Blitz",
            "name": "Вечнозелёный код Лесты",
            "url": LESTA_REDEEM_URL,
            "code": code,
            "reward": description,
        })

    published = 0
    blocked = False
    dead_sources = 0

    def publish_one(source, item):
        nonlocal published

        key = code_registry_key(item["code"])

        if key in posted:
            return

        try:
            publish_code_post(source, item, state)

        except DiscordBlockedError:
            nonlocal blocked
            blocked = True
            return

        except Exception as error:
            print(f"Code publish failed: {error}")
            return

        posted[key] = today()
        published = published + 1
        save_state(state)
        time.sleep(1.0)

    for source in CODE_SOURCES:
        if blocked or published >= CODES_LIMIT_PER_RUN:
            break

        status, raw = request(source["url"], timeout=30, retries=2)

        if status != 200 or not raw:
            print(
                f"Code source unavailable: {source['name']} "
                f"HTTP {status}"
            )
            dead_sources = dead_sources + 1
            continue

        try:
            items = extract_code_items(raw)

        except Exception as error:
            print(
                f"Code parse error {source['name']}: {error}"
            )
            dead_sources = dead_sources + 1
            continue

        print(
            f"{source['name']}: found {len(items)} code candidates."
        )

        for item in items:
            if blocked or published >= CODES_LIMIT_PER_RUN:
                break

            publish_one(source, item)

    if not blocked and published < CODES_LIMIT_PER_RUN:
        for item in evergreen:
            if blocked or published >= CODES_LIMIT_PER_RUN:
                break

            publish_one(item, item)

    if blocked:
        print("Codes run aborted after Discord block.")
        send_admin_alert(
            "⚠️ Бот промокодов остановлен: Discord блокирует "
            "запросы (40333). Проверьте User-Agent."
        )
    else:
        print(f"Codes run finished. Published: {published}")

        if published == 0 and dead_sources >= len(CODE_SOURCES):
            send_admin_alert(
                "⚠️ Бот промокодов: ни один источник кодов не "
                "ответил. Проверьте лог GitHub Actions."
            )



# ============================================================
# ENTRY POINT
# ============================================================


def purge_forum():
    """
    Очистка форума: удаляет все треды, созданные ботом
    (owner_id совпадает с ID бота), в активных и архивных
    разделах форума FORUM_ID. Используется перед полным
    сбросом state, чтобы новые посты не дублировались
    со старыми. Удаляет по одному с паузами: Discord
    не прощает очередей DELETE без задержек.
    """
    bot_id = get_bot_id()
    print(f"Purge: bot id {bot_id}. Collecting threads...")

    threads = []

    data = discord(
        "GET",
        f"/channels/{FORUM_ID}/threads/active",
    )

    threads.extend(data.get("threads", []))

    has_more = True
    before = None

    while has_more:
        path = f"/channels/{FORUM_ID}/threads/archived"

        if before:
            path += f"?before={before}"

        data = discord("GET", path)
        batch = data.get("threads", [])
        threads.extend(batch)

        has_more = bool(data.get("has_more")) and batch

        if batch:
            before = batch[-1].get("archive_timestamp")

    owned = [
        thread for thread in threads
        if str(thread.get("owner_id", "")) == bot_id
    ]

    print(
        f"Purge: {len(threads)} threads found, "
        f"{len(owned)} owned by bot."
    )

    deleted = 0
    failed = 0

    for thread in owned:
        try:
            discord(
                "DELETE",
                f"/channels/{thread['id']}",
            )

            deleted += 1
            print(f"Purge: deleted {thread['id']}")

        except Exception as error:
            failed += 1
            print(f"Purge: failed {thread['id']}: {error}")

        time.sleep(0.5)

    print(
        f"Purge finished. Deleted: {deleted}, failed: {failed}."
    )


def main():
    import sys

    mode = (
        sys.argv[1].strip().lower()
        if len(sys.argv) > 1
        else "news"
    )

    if mode == "news":
        run_news()

    elif mode == "news-init":
        news_init()

    elif mode == "shop":
        shop_safe()

    elif mode == "codes":
        run_codes()

    elif mode == "purge":
        purge_forum()

    else:
        raise SystemExit(
            f"Unknown mode: {mode!r}. "
            "Use news | news-init | shop | codes | purge."
        )


if __name__ == "__main__":
    main()
