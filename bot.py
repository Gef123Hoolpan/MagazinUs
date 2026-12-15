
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

USER_AGENT = (
    "Mozilla/5.0 (compatible; GameNewsBot/2.0; "
    "+https://github.com/Gef123Hoolpan/fortnite-shop-bot)"
)

TRANSLATION_DAILY_LIMIT = 45000
TRANSLATION_CHUNK_BYTES = 430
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
        "game": "war_thunder",
        "version": "War Thunder",
        "name": "War Thunder",
        "url": "https://forum.warthunder.com/latest.rss",
        "kind": "rss",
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
        "version": "PUBG Mobile",
        "name": "PUBG Mobile",
        "url": "https://www.pubgmobile.com/",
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
        "User-Agent": USER_AGENT,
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
        retries=2,
    )

    if status < 200 or status >= 300:
        raise RuntimeError(
            f"Discord API {method} {path}: "
            f"HTTP {status}: {raw[:400]!r}"
        )

    if not raw:
        return {}

    return json.loads(raw.decode("utf-8"))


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
    Reject Japanese, Chinese and Korean characters.
    This prevents these languages from being sent to
    MyMemory as if they were English.
    """
    if not text:
        return False

    for char in text:
        code = ord(char)

        # Hiragana
        if 0x3040 <= code <= 0x309F:
            return True

        # Katakana
        if 0x30A0 <= code <= 0x30FF:
            return True

        # CJK unified ideographs
        if 0x4E00 <= code <= 0x9FFF:
            return True

        # CJK extensions
        if 0x3400 <= code <= 0x4DBF:
            return True

        # Hangul
        if 0xAC00 <= code <= 0xD7AF:
            return True

        # Full-width Japanese punctuation and symbols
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

    # A few English names are acceptable, but the result
    # must contain meaningful Russian text.
    return russian >= 3 and russian >= latin * 0.35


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
    result = []
    current = ""

    for token in re.findall(r"\S+|\s+", text):
        if len((current + token).encode("utf-8")) <= limit:
            current += token
            continue

        if current:
            result.append(current)
            current = ""

        if len(token.encode("utf-8")) <= limit:
            current = token
        else:
            for char in token:
                if len((current + char).encode("utf-8")) > limit:
                    if current:
                        result.append(current)
                    current = char
                else:
                    current += char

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

        # Do not pretend unknown languages are English.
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

    # Remove tracking parameters and fragments.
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
    """
    Only accept links that belong to a probable news/article card.
    Do not scan every link on the entire site as a news item.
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


def parse_html_listing(raw, base_url):
    soup = BeautifulSoup(
        raw,
        "html.parser"
    )

    base = urllib.parse.urlparse(base_url)
    base_host = base.netloc.lower()

    found = []
    seen = set()

    # Remove navigation and non-content blocks.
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

    # Prefer links inside actual article/card containers.
    candidates = soup.select(
        "article a[href], "
        "[class*='news'] a[href], "
        "[class*='article'] a[href], "
        "[class*='post'] a[href], "
        "[class*='card'] a[href], "
        "[class*='story'] a[href], "
        "[class*='update'] a[href]"
    )

    # Do not fall back to every link on the page.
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
        })

    # JSON-LD is a secondary source when cards are unavailable.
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


def article_description(url, expected_title=None):
    status, raw = request(
        url,
        timeout=25,
        retries=2,
    )

    if status != 200 or not raw:
        return ""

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

        # A clearly unrelated page is not a valid article.
        if similarity < 0.12 and len(expected_title.split()) >= 3:
            print(
                "Article title mismatch:",
                expected_title,
                "| page:",
                page_title
            )
            return ""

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

            # Remove repeated and generic text.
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
                    unique_paragraphs[:7]
                ).strip()

                if len(result) > 100:
                    return result[:1400]

    # Structured article metadata is only accepted when the
    # page declares itself to be an article.
    og_type = soup.select_one(
        'meta[property="og:type"]'
    )

    is_article = (
        og_type
        and og_type.get("content", "").lower() == "article"
    )

    if is_article:
        meta_selectors = [
            'meta[property="og:description"]',
            'meta[name="description"]',
        ]

        for selector in meta_selectors:
            tag = soup.select_one(selector)

            if not tag or not tag.get("content"):
                continue

            description = clean_text(
                tag["content"]
            )

            if len(description) < 60:
                continue

            if contains_unsupported_script(description):
                continue

            lowered = description.lower()

            generic_phrases = [
                "play free now",
                "battle royale that pits 100 players",
                "become the lone survivor",
                "играйте бесплатно прямо сейчас",
                "станьте единственным выжившим",
                "free-to-play battle royale",
            ]

            if any(
                phrase in lowered
                for phrase in generic_phrases
            ):
                continue

            if expected_title and title_similarity(
                expected_title,
                description
            ) < 0.03:
                # A description need not repeat the title,
                # so this is not a strict rejection.
                pass

            return description[:1400]

    return ""


# ============================================================
# SOURCE COLLECTION
# ============================================================

def get_entries(source):
    status, raw = request(
        source["url"],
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
# CLASSIFICATION
# ============================================================

def classify(title, description, source):
    text = (
        title + " " + description
    ).lower()

    if re.search(
        r"\b(giveaway|give away|win prizes|раздач|розыгрыш)\b",
        text,
    ):
        return "giveaway"

    if re.search(
        r"\b(promo code|redeem code|код активации|промокод)\b",
        text,
    ):
        return "code"

    if re.search(
        r"\b(event|tournament|competition|season|событи|турнир|ивент)\b",
        text,
    ):
        return "event"

    if (
        not source.get("official")
        and re.search(
            r"\b(leak|rumou?r|слух|утечк)\b",
            text,
        )
    ):
        return "rumor"

    return "news"


# ============================================================
# DISCORD NEWS PUBLICATION
# ============================================================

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

    description_source = clean_text(
        entry.get("description", "")
    )

    if not description_source:
        description_source = article_description(
            entry["url"],
            title_source
        )

    # Do not publish generic site descriptions or empty pages.
    if description_source:
        lowered = description_source.lower()

        generic_phrases = [
            "play free now",
            "battle royale that pits 100 players",
            "become the lone survivor",
            "играйте бесплатно прямо сейчас",
            "станьте единственным выжившим",
        ]

        if any(
            phrase in lowered
            for phrase in generic_phrases
        ):
            description_source = ""

    title_ru = translate(
        title_source,
        state
    )

    if title_ru is None:
        print(
            "Title translation failed; item left unseen:",
            entry["url"]
        )
        return False

    if description_source:
        description_ru = translate(
            description_source[:1000],
            state
        )

        if description_ru is None:
            print(
                "Description translation failed; item left unseen:",
                entry["url"]
            )
            return False
    else:
        description_ru = (
            "Описание публикации не удалось безопасно получить. "
            "Откройте первоисточник, чтобы прочитать подробности."
        )

    if not is_valid_russian_result(title_ru):
        print("Rejected post: title is not valid Russian.")
        return False

    if contains_unsupported_script(description_ru):
        print("Rejected post: unsupported script in description.")
        return False

    labels = {
        "news": "📰 НОВОСТЬ",
        "event": "🏆 СОБЫТИЕ",
        "code": "🎁 ПРОМОКОД",
        "giveaway": "🎉 РАЗДАЧА",
        "rumor": "👀 СЛУХ — НЕ ПОДТВЕРЖДЕНО",
    }

    version = source["version"]
    title = clean_text(title_ru)[:160]

    description_text = clean_text(
        description_ru
    )[:1250]

    body = (
        f"**{version}**\n\n"
        f"{description_text}\n\n"
        f"**Источник:** [{source['name']}]({entry['url']})"
    )

    payload = {
        "name": (
            f"{labels[kind]} | {version}: {title}"
        )[:100],
        "auto_archive_duration": 1440,
        "message": {
            "content": body[:1900],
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
# NEWS RUNNER
# ============================================================

def run_news():
    state = load_state()

    seen_list = ordered_seen(state)
    seen = set(seen_list)

    count = 0

    for source in SOURCES + RUMOUR_SOURCES:
        entries = get_entries(source)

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

            # Never publish a listing link or an empty title.
            if not entry.get("title"):
                continue

            if contains_unsupported_script(entry["title"]):
                print(
                    "Skipped unsupported-language title:",
                    entry["title"]
                )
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

            # Limit Roblox promo-code posts to five per run.
            # Other Roblox news is not subject to this limit.
            if (
                source["game"] == "roblox"
                and kind == "code"
            ):
                roblox_code_count = state.get(
                    "_roblox_codes_this_run",
                    0
                )

                if roblox_code_count >= 5:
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

            except Exception as error:
                print(
                    f"Publication failed for {url}: {error}"
                )
                continue

            if published:
                seen.add(key)
                seen_list.append(key)
                count += 1

                if (
                    source["game"] == "roblox"
                    and kind == "code"
                ):
                    state["_roblox_codes_this_run"] = (
                        state.get("_roblox_codes_this_run", 0) + 1
                    )

                # Preserve insertion order and newest 4000 entries.
                seen_list = seen_list[-4000:]
                state["seen"] = seen_list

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

    state["seen"] = seen_list[-4000:]
    state.pop("_roblox_codes_this_run", None)
    save_state(state)

    print(
        f"News run finished. Published: {count}"
    )


# ============================================================
# FORTNITE SHOP
# Existing publication logic retained.
# ============================================================

def run_shop():
    state = load_state()

    status, raw = request(
        FORTNITE_SHOP_URL,
        timeout=30,
    )

    if status != 200:
        raise RuntimeError(
            f"Fortnite shop API HTTP {status}"
        )

    try:
        response_data = json.loads(
            raw.decode("utf-8")
        )
    except (
        UnicodeDecodeError,
        json.JSONDecodeError
    ) as error:
        raise RuntimeError(
            f"Invalid Fortnite shop API response: {error}"
        ) from error

    if not isinstance(response_data, dict):
        raise RuntimeError(
            "Fortnite shop API returned invalid JSON structure."
        )

    data = response_data.get("data", {})

    if not isinstance(data, dict):
        raise RuntimeError(
            "Fortnite shop API returned invalid data."
        )

    shop_date = str(
        data.get("shopDate") or today()
    )

    today_date = today()

    images_data = data.get("images") or []

    if not isinstance(images_data, list):
        raise RuntimeError(
            "Fortnite shop API returned invalid images."
        )

    images = [
        item
        for item in images_data
        if isinstance(item, str)
        and item.startswith(("https://", "http://"))
    ][:4]

    if not images:
        raise RuntimeError(
            "Shop API returned no usable images."
        )

    item_count = data.get(
        "itemCount",
        "неизвестно"
    )

    shop = state.setdefault(
        "shop",
        {}
    )

    if not isinstance(shop, dict):
        raise RuntimeError(
            "Invalid shop data in state.json. "
            "The state file was not modified."
        )

    try:
        last_number = max(
            int(shop.get("last_number", 0) or 0),
            int(state.get("last_number", 0) or 0),
        )
    except (TypeError, ValueError):
        raise RuntimeError(
            "Invalid shop counter in state.json. "
            "The counter was not reset."
        )

    existing_today = (
        shop.get("date") == today_date
    )

    if existing_today:
        number = max(last_number, 1)
    else:
        number = last_number + 1

    sparkle_url = (
        "https://discord.com/assets/"
        "10cfdf082083ea92.svg?utm_source=chatgpt.com"
    )

    shop_title = (
        f"**[✨]({sparkle_url}) НОВЫЙ МАГАЗИН FORTNITE "
        f"[✨]({sparkle_url})**"
    )

    embeds = []

    for index, image_url in enumerate(images):
        embed = {
            "color": 0x7855FF,
            "image": {
                "url": image_url
            },
        }

        if index == 0:
            embed["description"] = (
                f"{shop_title}\n\n"
                f"**Дата магазина:** {shop_date}\n"
                f"**Предметов в магазине:** {item_count}"
            )

        if index == len(images) - 1:
            embed["footer"] = {
                "text": f"#{number}"
            }

        embeds.append(embed)

    message_content = (
        "🛒 МАГАЗИН FORTNITE\n"
        f"||<@&{FORTNITE_ROLE_ID}>||"
    )

    allowed_mentions = {
        "roles": [FORTNITE_ROLE_ID]
    }

    bot_id = get_bot_id()

    thread_id = (
        str(shop.get("thread_id", ""))
        if existing_today
        else ""
    )

    same_forum = (
        str(shop.get("forum_id", FORUM_ID))
        == str(FORUM_ID)
    )

    create_replacement = bool(
        thread_id and same_forum
    )

    if thread_id and same_forum:
        try:
            messages = discord(
                "GET",
                f"/channels/{thread_id}/messages?limit=1",
            )

        except RuntimeError as error:
            if not re.search(
                r"HTTP 404\b",
                str(error)
            ):
                raise

            print(
                "Existing Fortnite shop thread not found. "
                f"Creating replacement #{number}."
            )

            messages = None

        if messages:
            message = messages[0]

            message_id = str(
                message.get("id", "")
            )

            author_id = str(
                message.get(
                    "author",
                    {}
                ).get("id", "")
            )

            if not message_id:
                raise RuntimeError(
                    "Discord returned a message without ID."
                )

            if author_id == bot_id:
                discord(
                    "PATCH",
                    f"/channels/{thread_id}",
                    {
                        "name": (
                            f"🛒 МАГАЗИН FORTNITE — "
                            f"{today_date}"
                        )
                    },
                )

                discord(
                    "PATCH",
                    (
                        f"/channels/{thread_id}/messages/"
                        f"{message_id}"
                    ),
                    {
                        "content": message_content,
                        "embeds": embeds,
                        "allowed_mentions": allowed_mentions,
                    },
                )

                action = "Updated existing bot message"

            else:
                print(
                    "Existing message belongs to another author. "
                    "Posting a new bot message in the same thread."
                )

                discord(
                    "POST",
                    f"/channels/{thread_id}/messages",
                    {
                        "content": message_content,
                        "embeds": embeds,
                        "allowed_mentions": allowed_mentions,
                    },
                )

                discord(
                    "PATCH",
                    f"/channels/{thread_id}",
                    {
                        "name": (
                            f"🛒 МАГАЗИН FORTNITE — "
                            f"{today_date}"
                        )
                    },
                )

                action = "Posted new message in existing thread"

            shop.update({
                "date": today_date,
                "thread_id": thread_id,
                "forum_id": str(FORUM_ID),
                "last_number": number,
            })

            state["last_number"] = max(
                last_number,
                number,
            )

            save_state(state)

            print(
                f"{action}: Fortnite shop #{number}."
            )

            return

        elif messages == []:
            print(
                "Existing Fortnite shop thread has no messages. "
                "Restoring the post in the same thread."
            )

            discord(
                "POST",
                f"/channels/{thread_id}/messages",
                {
                    "content": message_content,
                    "embeds": embeds,
                    "allowed_mentions": allowed_mentions,
                },
            )

            discord(
                "PATCH",
                f"/channels/{thread_id}",
                {
                    "name": (
                        f"🛒 МАГАЗИН FORTNITE — "
                        f"{today_date}"
                    )
                },
            )

            shop.update({
                "date": today_date,
                "thread_id": thread_id,
                "forum_id": str(FORUM_ID),
                "last_number": number,
            })

            state["last_number"] = max(
                last_number,
                number,
            )

            save_state(state)

            print(
                f"Restored Fortnite shop #{number}."
            )

            return

    # Create a new thread:
    # - no publication exists today;
    # - previous thread was deleted;
    # - saved thread belongs to another forum.

    post = discord(
        "POST",
        f"/channels/{FORUM_ID}/threads",
        {
            "name": (
                f"🛒 МАГАЗИН FORTNITE — {today_date}"
            ),
            "auto_archive_duration": 1440,
            "message": {
                "content": message_content,
                "embeds": embeds,
                "allowed_mentions": allowed_mentions,
            },
            "applied_tags": [
                GAME_TAGS["fortnite"],
                TYPE_TAGS["shop"],
            ],
        },
    )

    shop.update({
        "date": today_date,
        "thread_id": str(post["id"]),
        "forum_id": str(FORUM_ID),
        "last_number": number,
    })

    state["last_number"] = max(
        last_number,
        number,
    )

    save_state(state)

    action = (
        "replacement"
        if create_replacement
        else "new post"
    )

    print(
        f"Created Fortnite shop {action} #{number}."
    )


# ============================================================
# ENTRY POINT
# ============================================================

def main():
    import sys

    mode = os.environ.get(
        "BOT_MODE",
        ""
    ).lower()

    if not mode:
        mode = (
            sys.argv[1].lower().lstrip("-")
            if len(sys.argv) > 1
            else "news"
        )

    if mode == "shop":
        run_shop()

    elif mode == "news":
        run_news()

    else:
        raise SystemExit(
            "Usage: python bot.py shop|news"
        )


if __name__ == "__main__":
    main()
