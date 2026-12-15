
import json
import os
import time
import urllib.request
import urllib.error

SHOP_URL = "https://itemshop.gg/api/v1/shop/fortnite"
DISCORD_API = "https://discord.com/api/v10"

ROLE_ID = "1198422975054102649"
ADMIN_CHANNEL_ID = "1203829021054599258"

CHECK_INTERVAL = 300
MONITOR_DURATION = 3600

FOOTER_MARKER = "🛒 #1"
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


def build_embeds(date, count, images):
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
            embed["footer"] = {"text": FOOTER_MARKER}

        embeds.append(embed)

    return embeds


def find_existing_message(token, channel_id):
    messages = discord_request(
        token,
        f"/channels/{channel_id}/messages?limit=100"
    )

    for message in messages or []:
        content = message.get("content", "")

        # Поддержка старого технического маркера
        if OLD_MARKER in content:
            return message

        # Поиск новой публикации по Footer
        for embed in message.get("embeds", []):
            footer = embed.get("footer") or {}

            if footer.get("text") == FOOTER_MARKER:
                return message

    return None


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
    existing = find_existing_message(token, channel_id)
    embeds = build_embeds(date, count, images)

    if existing:
        content = existing.get("content", "")
        is_old_format = OLD_MARKER in content

        footer_found = any(
            (embed.get("footer") or {}).get("text") == FOOTER_MARKER
            for embed in existing.get("embeds", [])
        )

        unchanged = shop_matches(existing, date, count, images)

        if unchanged and footer_found and not is_old_format:
            print("Магазин не изменился. Публикация не требуется.")
            return

        if unchanged:
            # Перенос старой публикации на новый формат
            new_content = (
                f"||<@&{ROLE_ID}>||\n"
                "✨ **НОВЫЙ МАГАЗИН FORTNITE** ✨"
            )
            print("Старая публикация переведена на новый формат.")
        else:
            new_content = "🔄 **МАГАЗИН ОБНОВЛЁН**"
            print("Обнаружены изменения магазина.")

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

        print("Существующее сообщение обновлено!")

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

        print("Первая публикация #1 создана!")

    print("Дата:", date)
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
