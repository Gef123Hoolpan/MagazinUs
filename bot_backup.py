
import json
import os
import re
import time
import subprocess
import urllib.request
import urllib.error

from datetime import datetime
from zoneinfo import ZoneInfo

SHOP_URL = "https://itemshop.gg/api/v1/shop/fortnite"
DISCORD_API = "https://discord.com/api/v10"

ROLE_ID = "1198422975054102649"
ADMIN_CHANNEL_ID = "1203829021054599258"

CHECK_INTERVAL = 300
MONITOR_DURATION = 3600

STATE_FILE = "state.json"
MOSCOW_TZ = ZoneInfo("Europe/Moscow")
FOOTER_PATTERN = re.compile(r"🛒 #(\d+)")
OLD_MARKER = "||FORTNITE_SHOP_BOT:"


def today_string():
    return datetime.now(MOSCOW_TZ).date().isoformat()


def discord_request(token, endpoint, method="GET", payload=None):
    body = None
    headers = {
        "Authorization": f"Bot {token}",
        "User-Agent": "FortniteShopDiscordBot/1.0"
    }

    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(
        f"{DISCORD_API}{endpoint}",
        data=body,
        headers=headers,
        method=method
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
            return json.loads(raw.decode("utf-8")) if raw else None
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Discord HTTP {error.code}: {detail[:1000]}"
        )


def get_shop():
    request = urllib.request.Request(
        SHOP_URL,
        headers={"User-Agent": "FortniteShopDiscordBot/1.0"}
    )

    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read().decode("utf-8"))

    data = result.get("data") or {}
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


def load_state():
    if not os.path.exists(STATE_FILE):
        return {
            "last_number": 0,
            "last_date": None,
            "message_id": None
        }

    with open(STATE_FILE, "r", encoding="utf-8") as file:
        state = json.load(file)

    return {
        "last_number": int(state.get("last_number", 0)),
        "last_date": state.get("last_date"),
        "message_id": state.get("message_id")
    }


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(
            state,
            file,
            ensure_ascii=False,
            indent=2
        )

    subprocess.run(
        ["git", "config", "user.name", "Fortnite Shop Bot"],
        check=True
    )
    subprocess.run(
        ["git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"],
        check=True
    )

    subprocess.run(["git", "add", STATE_FILE], check=True)

    changed = subprocess.run(
        ["git", "diff", "--cached", "--quiet", "--", STATE_FILE]
    )

    if changed.returncode == 0:
        print("Память уже сохранена, изменений нет.")
        return

    if changed.returncode != 1:
        raise RuntimeError("Не удалось проверить изменения state.json.")

    subprocess.run(
        ["git", "commit", "-m", "Обновление памяти Fortnite Shop Bot"],
        check=True
    )

    subprocess.run(["git", "push"], check=True)

    print("Память успешно сохранена в GitHub.")


def build_embeds(date, count, images, number):
    embeds = []

    for index, image_url in enumerate(images):
        embed = {
            "color": 0x7855FF,
            "image": {"url": image_url}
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


def get_message_number(message):
    for embed in message.get("embeds", []):
        footer = embed.get("footer") or {}
        match = FOOTER_PATTERN.fullmatch(footer.get("text", ""))

        if match:
            return int(match.group(1))

    return None


def get_message_date(message):
    timestamp = message.get("timestamp")

    if not timestamp:
        return None

    try:
        created = datetime.fromisoformat(
            timestamp.replace("Z", "+00:00")
        )
        return created.astimezone(MOSCOW_TZ).date().isoformat()
    except (ValueError, TypeError):
        return None


def find_today_message(token, channel_id):
    bot_user = discord_request(token, "/users/@me")
    bot_id = bot_user["id"]

    messages = discord_request(
        token,
        f"/channels/{channel_id}/messages?limit=100"
    )

    today = today_string()
    today_message = None
    highest_number = 0

    for message in messages or []:
        if message.get("author", {}).get("id") != bot_id:
            continue

        number = get_message_number(message)

        if number is not None:
            highest_number = max(highest_number, number)

        is_legacy = (
            OLD_MARKER in message.get("content", "")
            or any(
                (embed.get("footer") or {}).get("text") == "·"
                for embed in message.get("embeds", [])
            )
        )

        if number is None and not is_legacy:
            continue

        if get_message_date(message) == today:
            today_message = message

    return today_message, highest_number


def shop_matches(message, date, count, images, number):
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


def notify_admin(token, text):
    try:
        discord_request(
            token,
            f"/channels/{ADMIN_CHANNEL_ID}/messages",
            method="POST",
            payload={"content": text[:1900]}
        )
    except Exception as error:
        print("Не удалось отправить сообщение в админ-канал:", error)


def get_daily_publication(token, channel_id, state):
    today = today_string()

    if state["last_date"] == today and state["message_id"]:
        try:
            message = discord_request(
                token,
                f"/channels/{channel_id}/messages/{state['message_id']}"
            )

            bot_user = discord_request(token, "/users/@me")

            if (
                message.get("author", {}).get("id") == bot_user["id"]
                and get_message_date(message) == today
            ):
                return message, state["last_number"]

            print("Сохранённый ID не соответствует сегодняшней публикации.")

        except Exception as error:
            print("Не удалось найти сохранённое сообщение:", error)

    today_message, highest_number = find_today_message(
        token, channel_id
    )

    state["last_number"] = max(
        state["last_number"],
        highest_number
    )

    if today_message:
        number = get_message_number(today_message)

        if number is None:
            number = state["last_number"] + 1

        state["last_number"] = max(state["last_number"], number)
        state["last_date"] = today
        state["message_id"] = today_message["id"]

        save_state(state)

        return today_message, number

    number = state["last_number"] + 1

    return None, number


def update_shop(token, channel_id, state, date, count, images):
    existing, number = get_daily_publication(
        token, channel_id, state
    )

    embeds = build_embeds(date, count, images, number)
    today = today_string()

    if existing:
        if shop_matches(existing, date, count, images, number):
            print(f"Магазин не изменился. Публикация #{number} актуальна.")
            return

        old_format = OLD_MARKER in existing.get("content", "")

        if old_format:
            new_content = "✨ **НОВЫЙ МАГАЗИН FORTNITE** ✨"
        elif get_message_number(existing) == number:
            new_content = existing.get("content", "")
        else:
            new_content = "🔄 **МАГАЗИН ОБНОВЛЁН**"

        discord_request(
            token,
            f"/channels/{channel_id}/messages/{existing['id']}",
            method="PATCH",
            payload={
                "content": new_content,
                "embeds": embeds,
                "allowed_mentions": {"parse": []}
            }
        )

        print(f"Публикация #{number} обновлена!")
        return

    content = (
        f"||<@&{ROLE_ID}>||\n"
        "✨ **НОВЫЙ МАГАЗИН FORTNITE** ✨"
    )

    created = discord_request(
        token,
        f"/channels/{channel_id}/messages",
        method="POST",
        payload={
            "content": content,
            "embeds": embeds,
            "allowed_mentions": {"roles": [ROLE_ID]}
        }
    )

    state["last_number"] = number
    state["last_date"] = today
    state["message_id"] = created["id"]

    save_state(state)

    print(f"Создана новая публикация #{number}!")
    print("Дата магазина:", date)
    print("Изображений:", len(images))


def main():
    token = os.environ["DISCORD_TOKEN"]
    channel_id = os.environ["DISCORD_CHANNEL_ID"]

    state = load_state()

    deadline = time.monotonic() + MONITOR_DURATION
    error_active = False

    print("Мониторинг магазина Fortnite запущен.")
    print("Проверка каждые 5 минут. Продолжительность: 1 час.")
    print("Последний номер:", state["last_number"])

    while time.monotonic() < deadline:
        try:
            date, count, images = get_shop()

            update_shop(
                token,
                channel_id,
                state,
                date,
                count,
                images
            )

            if error_active:
                notify_admin(
                    token,
                    "✅ **API Fortnite восстановился.** "
                    "Проверка магазина снова проходит успешно."
                )
                error_active = False

        except Exception as error:
            print("Ошибка:", error)

            if not error_active:
                notify_admin(
                    token,
                    "⚠️ **Ошибка мониторинга магазина Fortnite**\n"
                    f"Описание: `{str(error)[:1200]}`\n"
                    "Бот продолжит повторные проверки."
                )
                error_active = True

        remaining = deadline - time.monotonic()

        if remaining > 0:
            time.sleep(min(CHECK_INTERVAL, remaining))

    print("Мониторинг завершён.")


if __name__ == "__main__":
    main()
