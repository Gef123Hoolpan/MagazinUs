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

from bs4 import BeautifulSoup


# ============================================================
# CONFIGURATION
# ============================================================

DISCORD_API = "https://discord.com/api/v10"

TOKEN = os.environ.get("DISCORD_TOKEN", "").strip()
FORUM_ID = os.environ.get(
    "DISCORD_FORUM_ID",
    "1582450534122659972"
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
FORTNITE_SHOP_URL = "https://itemshop.gg/api/v1/shop/fortnite"

STATE_FILE = "state.json"
TZ = ZoneInfo("Europe/Moscow")

# Discord требует собственный формат User-Agent для API.
# Браузерный User-Agent при запросах к Discord API блокируется
# на границе сети (Cloudflare, код 40333).
DISCORD_USER_AGENT = (
    "DiscordBot "
    "(https://github.com/Gef123Hoolpan/fortnite-shop-bot, 2.0)"
)

# Браузерный User-Agent используется только для скрейпинга сайтов.
SCRAPE_USER_AGENT = (
    "Mozilla/5.0 (compatible; GameNewsBot/2.0; "
    "+https://github.com/Gef123Hoolpan/fortnite-shop-bot)"
)

TRANSLATION_DAILY_LIMIT = 45000
TRANSLATION_CHUNK_BYTES = 430
DESCRIPTION_TRANSLATE_LIMIT = 600
MAX_POSTS_PER_RUN = 30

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
    "giveaway": 0xE67E22,
    "rumor": 0x95A5A6,
}


# ============================================================
# NEWS SOURCES
# ============================================================

SOURCES = [
    {
        "game": "fortnite",
        "version": "Fortnite",
        "name": "Fortnite",
        "url": "https://www.fortnite.com/news",
        "kind": "html",
        "official": True,
    },
    {
        # Официальный сайт новостей, а не лента форума:
        # latest.rss содержит пользовательские обсуждения.
        "game": "war_thunder",
        "version": "War Thunder",
        "name": "War Thunder",
        "url": "https://warthunder.com/en/news",
        "kind": "html",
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
        # Страница новостей, а не главная страница сайта.
        "game": "pubg",
        "version": "PUBG Mobile",
        "name": "PUBG Mobile",
        "url": "https://www.pubgmobile.com/en-US/news.shtml",
        "kind": "html",
        "official": True,
    },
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
        "version": "World of Tanks Blitz",
        "name": "WoT Blitz",
        "url": "https://wotblitz.com/ru/news",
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
]

# Неофициальные источники используются только для слухов.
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


class DiscordBlockedError(RuntimeError):
    """
    Блокировка запросов к Discord API на границе сети
    (Cloudflare, код 40333 "internal network error").

    Это не ошибка разрешений Discord: повторные запросы
    бессмысленны, прогон должен быть остановлен.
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
):
    headers = {
        "User-Agent": (
            DISCORD_USER_AGENT
            if discord_auth
            else SCRAPE_USER_AGENT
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

    try:
        text = raw.decode("utf-8", errors="replace")
    except Exception:
        text = ""

    # Блокировка на границе сети (40333). Повторы бессмысленны:
    # вызывающий код прекращает весь прогон.
    if status == 403 and "40333" in text:
        raise DiscordBlockedError(
            f"Discord edge block 40333: "
            f"{method} {path}: {text[:200]!r}"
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
    Отсекает японские, китайские и корейские символы,
    чтобы не отправлять их переводчику как английский текст.
    """
    if not text:
        return False

    for char in text:
        code = ord(char)

        # Хирагана
        if 0x3040 <= code <= 0x309F:
            return True

        # Катакана
        if 0x30A0 <= code <= 0x30FF:
            return True

        # CJK-иероглифы
        if 0x4E00 <= code <= 0x9FFF:
            return True

        # Расширения CJK
        if 0x3400 <= code <= 0x4DBF:
            return True

        # Хангыль
        if 0xAC00 <= code <= 0xD7AF:
            return True

        # Полноразмерная пунктуация и символы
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

    # Отдельные английские названия допустимы, но в результате
    # должен быть осмысленный русский текст.
    return russian >= 3 and russian >= latin * 0.35


def is_safe_source_text(text):
    """
    Обрабатываются только английский и русский текст.
    Прочие языки помечаются просмотренными, чтобы не гонять
    их по кругу: MyMemory переводит только en|ru.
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
    Нарезка по границам предложений. Посимвольное деление
    применяется только к одному очень длинному предложению,
    чтобы стыки фрагментов не ломали грамматику.
    """
    result = []
    current = ""

    def append_token(token):
        nonlocal current

        if len((current + token).encode("utf-8")) <= limit:
            current += token
            return

        if current:
            result.append(current)
            current = ""

        if len(token.encode("utf-8")) <= limit:
            current = token
            return

        for char in token:
            if len((current + char).encode("utf-8")) > limit:
                if current:
                    result.append(current)
                current = char
            else:
                current += char

    sentences = re.split(r"(?<=[.!?])\s+", text)

    if len(sentences) <= 1:
        for token in re.findall(r"\S+|\s+", text):
            append_token(token)
    else:
        for sentence in sentences:
            append_token(
                " " + sentence if current else sentence
            )

    if current:
        result.append(current)

    return result or [text]


def translate_piece(text, state):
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

        # Не выдавать неизвестный язык за английский.
        print("Source language is not supported safely.")
        return None

    parts = []

    for part in chunks_by_utf8(text):
        result = translate_piece(part, state)

        if result is None:
            return None

        parts.append(result)
        time.sleep(0.12)

    translated = " ".join(
        item.strip() for item in parts
    ).strip()

    if not is_valid_russian_result(translated):
        return None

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


def entry_image(element, description):
    """
    Первая картинка из enclosure, media:content или описания.
    """
    for child in list(element):
        tag = child.tag

        if tag.endswith("}content") and child.attrib.get("url"):
            url = child.attrib["url"]

            if url.startswith("http"):
                return url

        if local_name(tag) == "enclosure":
            url = child.attrib.get("url", "")

            if url.startswith("http"):
                return url

    match = re.search(
        r"<img[^>]+src=[\"']([^\"']+)[\"']",
        description or "",
        re.IGNORECASE,
    )

    if match:
        url = html.unescape(match.group(1))

        if url.startswith("http"):
            return url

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
                "image": entry_image(item, description),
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

    # Удаление трекинговых параметров и фрагментов.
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


def card_image(anchor):
    """
    Первая картинка внутри карточки новости.
    """
    img = anchor.find("img")

    parent = anchor.parent

    for _ in range(3):
        if img is not None or parent is None:
            break

        img = parent.find("img")
        parent = parent.parent

    if img is None:
        return ""

    src = (
        img.get("src")
        or img.get("data-src")
        or img.get("data-lazy-src")
        or ""
    )

    if src.startswith("//"):
        src = "https:" + src

    if src.startswith("http"):
        return normalize_url(src)

    return ""


def is_news_card_anchor(anchor):
    """
    Принимать только ссылки внутри вероятной карточки новости.
    Не сканировать все ссылки сайта подряд.
    """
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


def accept_listing_link(
    anchor,
    base_url,
    base_host,
    seen,
    require_news_path=False,
):
    title = clean_text(
        anchor.get_text(" ", strip=True)
        or anchor.get("aria-label", "")
        or anchor.get("title", "")
    )

    if not title or len(title) < 14 or len(title) > 180:
        return None

    if title.lower().strip() in GENERIC_TITLES:
        return None

    href = normalize_url(
        urllib.parse.urljoin(
            base_url,
            anchor.get("href", "")
        )
    )

    if not href:
        return None

    parsed = urllib.parse.urlparse(href)

    if parsed.netloc != base_host:
        return None

    if href in seen:
        return None

    path_parts = [
        part.lower()
        for part in parsed.path.split("/")
        if part
    ]

    if not path_parts:
        return None

    if any(
        part in EXCLUDED_PATHS
        for part in path_parts
    ):
        return None

    if len(path_parts) < 2:
        return None

    if require_news_path:
        if "/news" not in parsed.path.lower():
            return None
    elif not is_news_card_anchor(anchor):
        return None

    seen.add(href)

    return {
        "title": title,
        "url": href,
        "description": "",
        "image": card_image(anchor),
    }


def parse_html_listing(raw, base_url):
    soup = BeautifulSoup(
        raw,
        "html.parser"
    )

    base = urllib.parse.urlparse(base_url)
    base_host = base.netloc.lower()

    found = []
    seen = set()

    # Удаление навигации и не-контентных блоков.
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

    # Сначала ссылки внутри карточек новостей.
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
        entry = accept_listing_link(
            anchor,
            base_url,
            base_host,
            seen,
        )

        if entry:
            found.append(entry)

    # JSON-LD как резервный источник, если карточек нет.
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
                        "image": "",
                    })

    # Последний резерв: ссылки с /news/ в пути.
    if not found:
        for anchor in soup.select("a[href]"):
            entry = accept_listing_link(
                anchor,
                base_url,
                base_host,
                seen,
                require_news_path=True,
            )

            if entry:
                found.append(entry)

    return found[:35]
