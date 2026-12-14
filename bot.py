
import json
import os
import urllib.request
import urllib.error

SHOP_URL = "https://itemshop.gg/api/v1/shop/fortnite"
DISCORD_API = "https://discord.com/api/v10"

ROLE_ID = "1198422975054102649"


def get_shop():
    request = urllib.request.Request(
        SHOP_URL,
        headers={"User-Agent": "FortniteShopDiscordBot/1.0"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def publish_shop():
    token = os.environ["DISCORD_TOKEN"]
    channel_id = os.environ["DISCORD_CHANNEL_ID"]

    result = get_shop()
    data = result["data"]
    meta = result.get("meta", {})

    images = data.get("images") or []
    if not images:
        raise RuntimeError("Изображения магазина пока недоступны.")

    attribution = meta.get(
        "attribution", {}
    ).get("url", "https://itemshop.gg")

    date = data.get("shopDate", "Неизвестно")
    count = data.get("itemCount", "Неизвестно")

    embeds = []

    for index, image_url in enumerate(images[:10]):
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

    message = {
        "content": (
            f"||<@&{ROLE_ID}>||\n"
            "✨ **НОВЫЙ МАГАЗИН FORTNITE** ✨\n"
            f"[Data from itemshop.gg]({attribution})"
        ),
        "allowed_mentions": {
            "roles": [ROLE_ID]
        },
        "embeds": embeds
    }

    body = json.dumps(message).encode("utf-8")

    request = urllib.request.Request(
        f"{DISCORD_API}/channels/{channel_id}/messages",
        data=body,
        headers={
            "Authorization": f"Bot {token}",
            "Content-Type": "application/json",
            "User-Agent": "FortniteShopDiscordBot/1.0"
        },
        method="POST"
    )

    with urllib.request.urlopen(request, timeout=60) as response:
        print("Магазин успешно опубликован!")
        print("Дата:", date)
        print("Изображений:", len(embeds))
        print("Упоминание роли добавлено.")


if __name__ == "__main__":
    publish_shop()
