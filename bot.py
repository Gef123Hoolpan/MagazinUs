
import json
import os
import re
import time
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

MOSCOW_TZ = ZoneInfo("Europe/Moscow")
FOOTER_PATTERN = re.compile(r"🛒 #(\d+)")
OLD_MARKER = "||FORTNITE_SHOP_BOT:"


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
            embed["footer"] = {"text": f"🛒 #{number}"}

        embeds.append(embed)

    return embeds


def get_message_date(message):
    timestamp = message.get("timestamp")

    if not timestamp:
        return None

    try:
        created = datetime.fromisoformat(
            timestamp.replace("Z", "+00:00")
        )
        return created.astimezone(MOSCOW_TZ).date()
    except (ValueError, TypeError):
        return None


def get_message_number(message):
    for embed in message.get("embeds", []):
        footer = embed.get("footer") or {}
        match = FOOTER_PATTERN.fullmatch(footer.get("text", ""))

        if match:
            return int(match.group(1))

    return None


def find_daily_message(token, channel_id):
    bot_user = discord_request(token, "/users/@me")
    bot_id = bot_user["id"]

    messages = discord_request(
        token,
        f"/channels/{channel_id}/messages?limit=100"
    )

    today = datetime.now(MOSCOW_TZ).date()
    daily_message = None
    highest_number = 0

    for message in messages or []:
        if message.get("author", {}).get("id") != bot_id:
            continue

        number = get_message_number(message)

        if number is not None:
            highest_number = max(highest_number, number)

        is_legacy_message = OLD_MARKER in message.get("content", "")
        is_numbered_message = number is not None

        if not (is_legacy_message or is_numbered_message):
            continue

        if get_message_date(message) == today:
            daily_message = message
            break

    if daily_message:
        number = get_message_number(daily_message)

        if number is None:
            number = highest_number + 1

        return daily_message, number

    return None, highest_number + 1


def shop_matches(message, date, count, images):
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

    return old_images == images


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


def update_shop(token, channel_id, date, count, images):
    existing, number = find_daily_message(token, channel_id)
    embeds = build_embeds(date, count, images, number)

    if existing:
        if shop_matches(existing, date, count, images):
            footer_ok = get_message_number(existing) == number
            old_format = OLD_MARKER in existing.get("content", "")

            if footer_ok and not old_format:
                print(f"Магазин не изменился. Публикация #{number} уже актуальна.")
                return

            new_content = "✨ **НОВЫЙ МАГАЗИН FORTNITE** ✨"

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

            print(f"Публикация переведена на новый формат: #{number}")
            return

        discord_request(
            token,
            f"/channels/{channel_id}/messages/{existing['id']}",
            method="PATCH",
            payload={
                "content": "🔄 **МАГАЗИН ОБНОВЛЁН**",
                "embeds": embeds,
                "allowed_mentions": {"parse": []}
            }
        )

        print(f"Публикация #{number} обновлена!")

    else:
        content = (
            f"||<@&{ROLE_ID}>||\n"
            "✨ **НОВЫЙ МАГАЗИН FORTNITE** ✨"
        )

        discord_request(
            token,
            f"/channels/{channel_id}/messages",
            method="POST",
            payload={
                "content": content,
                "embeds": embeds,
                "allowed_mentions": {"roles": [ROLE_ID]}
            }
        )

        print(f"Создана новая публикация #{number}!")

    print("Дата магазина:", date)
    print("Изображений:", len(images))


def main():
    token = os.environ["DISCORD_TOKEN"]
    channel_id = os.environ["DISCORD_CHANNEL_ID"]

    deadline = time.monotonic() + MONITOR_DURATION
    error_active = False

    print("Мониторинг магазина Fortnite запущен.")
    print("Проверка каждые 5 минут. Продолжительность: 1 час.")

    while time.monotonic() < deadline:
        try:
            date, count, images = get_shop()

            update_shop(
                token,
                channel_id,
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
