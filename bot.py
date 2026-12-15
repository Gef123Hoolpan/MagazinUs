
import json
import os
import time
import hashlib
import urllib.request
import urllib.error

SHOP_URL = "https://itemshop.gg/api/v1/shop/fortnite"
DISCORD_API = "https://discord.com/api/v10"

ROLE_ID = "1198422975054102649"
ADMIN_CHANNEL_ID = "1203829021054599258"

CHECK_INTERVAL = 300
MONITOR_DURATION = 3600

MARKER = "FORTNITE_SHOP_BOT"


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

    fingerprint_data = {
        "date": date,
        "count": count,
        "images": images
    }

    fingerprint = hashlib.sha256(
        json.dumps(
            fingerprint_data,
            sort_keys=True,
            ensure_ascii=False
        ).encode("utf-8")
    ).hexdigest()

    return date, count, images[:10], fingerprint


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

        embeds.append(embed)

    return embeds


def find_existing_message(token, channel_id):
    messages = discord_request(
        token,
        f"/channels/{channel_id}/messages?limit=100"
    )

    for message in messages or []:
        content = message.get("content", "")
        if f"||{MARKER}:" in content:
            return message

    return None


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


def update_shop(token, channel_id, date, count, images, fingerprint):
    existing = find_existing_message(token, channel_id)

    marker = f"||{MARKER}:{fingerprint}||"

    if existing:
        if marker in existing.get("content", ""):
            print("Магазин не изменился. Публикация не требуется.")
            return

        content = (
            f"{marker}\n"
            "🔄 **МАГАЗИН ОБНОВЛЁН**"
        )

        discord_request(
            token,
            f"/channels/{channel_id}/messages/{existing['id']}",
            method="PATCH",
            payload={
                "content": content,
                "embeds": build_embeds(date, count, images),
                "allowed_mentions": {"parse": []}
            }
        )

        print("Существующее сообщение магазина обновлено!")

    else:
        content = (
            f"||<@&{ROLE_ID}>||\n"
            f"{marker}\n"
            "✨ **НОВЫЙ МАГАЗИН FORTNITE** ✨"
        )

        discord_request(
            token,
            f"/channels/{channel_id}/messages",
            method="POST",
            payload={
                "content": content,
                "allowed_mentions": {"roles": [ROLE_ID]},
                "embeds": build_embeds(date, count, images)
            }
        )

        print("Первое сообщение магазина опубликовано!")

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
            date, count, images, fingerprint = get_shop()

            update_shop(
                token,
                channel_id,
                date,
                count,
                images,
                fingerprint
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
