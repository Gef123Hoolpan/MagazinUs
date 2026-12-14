
import json
import os
import urllib.request
import urllib.error

SHOP_URL = "https://itemshop.gg/api/v1/shop/fortnite"
DISCORD_API = "https://discord.com/api/v10"

def get_shop():
    request = urllib.request.Request(
        SHOP_URL,
        headers={"User-Agent": "FortniteShopDiscordBot/1.0"}
    )
    with urllib.request.urlopen(request, timeout=40) as response:
        return json.loads(response.read().decode("utf-8"))

def publish_shop():
    token = os.environ["DISCORD_TOKEN"]
    channel_id = os.environ["DISCORD_CHANNEL_ID"]

    result = get_shop()
    data = result["data"]
    meta = result.get("meta", {})

    images = data.get("images", [])
    if not images:
        raise RuntimeError("Изображения магазина пока недоступны.")

    attribution = meta.get("attribution", {}).get(
        "url", "https://itemshop.gg"
    )

    embeds = []

    for index, image_url in enumerate(images[:10]):
        embed = {
            "color": 0x7855FF,
            "image": {"url": image_url},
            "author": {
                "name": "FORTNITE ITEM SHOP",
                "url": attribution
            },
            "footer": {
                "text": "Данные предоставлены itemshop.gg"
            }
        }

        if index == 0:
            embed["title"] = "🛒 Магазин Fortnite"
            embed["description"] = (
                f"📅 Магазин от: {data.get('shopDate', 'Неизвестно')}\n"
                f"🎁 Всего предметов: {data.get('itemCount', 0)}\n"
                "🔄 Актуальная ротация магазина"
            )

        embeds.append(embed)

    message = {
        "content": "✨ **НОВЫЙ МАГАЗИН FORTNITE** ✨",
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

    with urllib.request.urlopen(request, timeout=40) as response:
        print("Магазин успешно опубликован!")
        print(response.read().decode("utf-8"))

if __name__ == "__main__":
    publish_shop()
