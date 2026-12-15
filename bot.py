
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


DISCORD_API = "https://discord.com/api/v10"
TOKEN = os.environ.get("DISCORD_TOKEN", "").strip()
FORUM_ID = os.environ.get(
    "DISCORD_FORUM_ID",
    "1582450534122659972"
)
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
USER_AGENT = "GameNewsBot/1.0 (GitHub Actions)"

TRANSLATION_DAILY_LIMIT = 45000
TRANSLATION_CHUNK_BYTES = 430
MAX_POSTS_PER_RUN = 30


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


# Official news sources.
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


# Community sources are used only for clearly labelled rumours.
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


def request(
    url,
    method="GET",
    payload=None,
    discord_auth=False,
    timeout=25,
):
    headers = {
        "User-Agent": USER_AGENT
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
        return error.code, error.read()

    except Exception as error:
        print(f"Request failed: {url}: {error}")
        return 0, b""


def discord(method, path, payload=None):
    status, raw = request(
        DISCORD_API + path,
        method,
        payload,
        discord_auth=True,
    )

    if status < 200 or status >= 300:
        raise RuntimeError(
            f"Discord API {method} {path}: "
            f"HTTP {status}: {raw[:400]!r}"
        )

    return json.loads(
        raw.decode("utf-8")
    ) if raw else {}


def get_bot_id():
    data = discord(
        "GET",
        "/users/@me"
    )

    bot_id = data.get("id")

    if not bot_id:
        raise RuntimeError(
            "Discord API did not return the bot ID."
        )

    return str(bot_id)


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

    os.replace(
        temporary_file,
        STATE_FILE
    )


def today():
    return datetime.now(TZ).date().isoformat()


def digest(value):
    return hashlib.sha256(
        value.encode("utf-8")
    ).hexdigest()


def usage_counter(state):
    usage = state.setdefault(
        "translation_usage",
        {}
    )

    if not isinstance(usage, dict):
        raise RuntimeError(
            "Invalid translation_usage in state.json."
        )

    if usage.get("date") != today():
        usage.update({
            "date": today(),
            "chars": 0,
        })

    return usage


def chunks_by_utf8(
    text,
    limit=TRANSLATION_CHUNK_BYTES
):
    result = []
    current = ""

    for token in re.findall(
        r"\S+|\s+",
        text
    ):
        if len(
            (current + token).encode("utf-8")
        ) <= limit:
            current += token
            continue

        if current:
            result.append(current)
            current = ""

        if len(token.encode("utf-8")) <= limit:
            current = token
        else:
            for char in token:
                if len(
                    (current + char).encode("utf-8")
                ) > limit:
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

    usage = usage_counter(state)
    char_count = len(text)

    if (
        usage["chars"] + char_count
        > TRANSLATION_DAILY_LIMIT
    ):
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
        timeout=20
    )

    if status != 200:
        print(f"MyMemory HTTP {status}")
        return None

    try:
        obj = json.loads(
            raw.decode("utf-8")
        )

        if not isinstance(obj, dict):
            return None

        if int(obj.get("responseStatus", 0)) != 200:
            print(
                "MyMemory response:",
                obj.get("responseDetails")
            )
            return None

        response_data = obj.get(
            "responseData",
            {}
        )

        if not isinstance(response_data, dict):
            return None

        translated = response_data.get(
            "translatedText",
            ""
        )

        if not translated:
            return None

        usage["chars"] += char_count

        return html.unescape(translated)

    except Exception as error:
        print(
            "MyMemory parse error:",
            error
        )
        return None


def translate(text, state):
    text = (text or "").strip()

    if not text:
        return ""

    english_count = len(
        re.findall(r"[A-Za-z]", text)
    )

    russian_count = len(
        re.findall(r"[А-Яа-яЁё]", text)
    )

    if russian_count > english_count:
        return text

    parts = []

    for part in chunks_by_utf8(text):
        result = translate_piece(
            part,
            state
        )

        if result is None:
            return None

        parts.append(result)

        time.sleep(0.12)

    return "".join(parts).strip()


def clean_text(value):
    return re.sub(
        r"\s+",
        " ",
        html.unescape(value or ""),
    ).strip()


def parse_rss(raw):
    root = ET.fromstring(raw)
    entries = []

    for item in root.findall(".//item"):
        title = clean_text(
            item.findtext("title", "")
        )

        link = clean_text(
            item.findtext("link", "")
        )

        description = clean_text(
            item.findtext("description", "")
        )

        if title and link:
            entries.append({
                "title": title,
                "url": link,
                "description": description,
            })

    namespaces = {
        "a": "http://www.w3.org/2005/Atom"
    }

    for item in root.findall(
        ".//a:entry",
        namespaces
    ):
        title = clean_text(
            item.findtext(
                "a:title",
                "",
                namespaces
            )
        )

        link_element = item.find(
            "a:link",
            namespaces
        )

        link = (
            link_element.attrib.get("href", "")
            if link_element is not None
            else ""
        )

        description = clean_text(
            item.findtext(
                "a:summary",
                "",
                namespaces
            )
        )

        if title and link:
            entries.append({
                "title": title,
                "url": link,
                "description": description,
            })

    return entries


def parse_html_listing(raw, base_url):
    soup = BeautifulSoup(
        raw,
        "html.parser"
    )

    base_host = urllib.parse.urlparse(
        base_url
    ).netloc

    found = []
    seen = set()

    for link_element in soup.select("a[href]"):
        title = clean_text(
            link_element.get_text(
                " ",
                strip=True
            )
            or link_element.get("aria-label")
            or link_element.get("title")
        )

        href = urllib.parse.urljoin(
            base_url,
            link_element.get("href", "")
        )

        parsed = urllib.parse.urlparse(href)

        if (
            not title
            or len(title) < 14
            or len(title) > 180
        ):
            continue

        if parsed.scheme not in ("http", "https"):
            continue

        if parsed.netloc != base_host:
            continue

        if href.rstrip("/") == base_url.rstrip("/"):
            continue

        if href in seen:
            continue

        if any(
            item in parsed.path.lower()
            for item in (
                "/login",
                "/register",
                "/search",
                "/tags/",
            )
        ):
            continue

        if title.lower() in {
            "news",
            "all news",
            "read more",
            "show more",
            "events",
            "updates",
            "media",
        }:
            continue

        seen.add(href)

        found.append({
            "title": title,
            "url": href,
            "description": "",
        })

    return found[:35]


def article_description(url):
    status, raw = request(
        url,
        timeout=20
    )

    if status != 200 or not raw:
        return ""

    soup = BeautifulSoup(
        raw,
        "html.parser"
    )

    for selector in (
        'meta[name="description"]',
        'meta[property="og:description"]',
    ):
        tag = soup.select_one(selector)

        if tag and tag.get("content"):
            return clean_text(
                tag["content"]
            )[:1400]

    for tag in soup([
        "script",
        "style",
        "nav",
        "footer",
        "header",
    ]):
        tag.decompose()

    paragraphs = [
        clean_text(
            p.get_text(" ", strip=True)
        )
        for p in soup.select(
            "article p, main p, .content p"
        )
    ]

    paragraphs = [
        paragraph
        for paragraph in paragraphs
        if len(paragraph) > 35
    ]

    return " ".join(
        paragraphs[:4]
    )[:1400]


def get_entries(source):
    status, raw = request(
        source["url"],
        timeout=30
    )

    if status != 200 or not raw:
        print(
            f"Source unavailable: {source['name']} "
            f"HTTP {status}"
        )
        return []

    try:
        if source["kind"] == "rss":
            return parse_rss(raw)[:25]

        return parse_html_listing(
            raw,
            source["url"]
        )

    except Exception as error:
        print(
            f"Parse error {source['name']}: {error}"
        )
        return []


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
        r"\b(event|tournament|competition|season|событи|турнир|ивент)\b",
        text,
    ):
        return "event"

    if re.search(
        r"\b(promo code|redeem code|код активации|промокод)\b",
        text,
    ):
        return "code"

    if (
        not source.get("official")
        and re.search(
            r"\b(leak|rumou?r|слух|утечк)\b",
            text,
        )
    ):
        return "rumor"

    return "news"


def publish_post(source, entry, kind, state):
    title_ru = translate(
        entry["title"],
        state
    )

    description_source = (
        entry.get("description")
        or article_description(entry["url"])
    )

    description_ru = (
        translate(
            description_source[:1000],
            state
        )
        if description_source
        else ""
    )

    if title_ru is None or description_ru is None:
        print(
            "Translation failed; leave item unseen for retry:",
            entry["url"],
        )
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

    body = (
        f"**{version}**\n\n"
        f"{clean_text(description_ru)[:1250] or 'Подробности — в первоисточнике.'}"
        f"\n\n**Источник:** [{source['name']}]({entry['url']})"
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


def run_news():
    state = load_state()

    seen = set(
        state.get("seen", [])
    )

    count = 0

    for source in SOURCES + RUMOUR_SOURCES:
        for entry in get_entries(source):
            key = digest(
                source["game"] + "|" + entry["url"]
            )

            if key in seen:
                continue

            if not entry.get("description"):
                entry["description"] = article_description(
                    entry["url"]
                )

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

            if publish_post(
                source,
                entry,
                kind,
                state
            ):
                seen.add(key)
                count += 1

                state["seen"] = list(seen)[-4000:]
                save_state(state)

                time.sleep(1.0)

            if count >= MAX_POSTS_PER_RUN:
                break

        if count >= MAX_POSTS_PER_RUN:
            break

    state["seen"] = list(seen)[-4000:]
    save_state(state)

    print(
        f"News run finished. Published: {count}"
    )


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

    # Получаем ID нашего бота для проверки автора сообщения.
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
                # Сообщение принадлежит нашему боту.
                # Его можно редактировать.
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
                # Чужое сообщение редактировать нельзя.
                # Создаём новое сообщение в той же теме.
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
            # Тема существует, но сообщений в ней нет.
            # Создаём сообщение в этой же теме.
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

    # Создаём новую тему:
    # - если сегодня ещё не было публикации;
    # - если старая тема удалена;
    # - если сохранённая тема относится к другому форуму.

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
