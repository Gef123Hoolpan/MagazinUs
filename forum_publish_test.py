import json
import os
import urllib.request
import urllib.error

API = "https://discord.com/api/v10"

TOKEN = os.environ["DISCORD_TOKEN"]
FORUM_ID = os.environ["DISCORD_FORUM_ID"]

FORTNITE_TAG = "1582492568292167711"
NEWS_TAG = "1582497410419003476"


def discord_request(endpoint, method="GET", payload=None):
    body = None
    headers = {
        "Authorization": f"Bot {TOKEN}",
        "User-Agent": "GameNewsBot/1.0"
    }

    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(
        API + endpoint,
        data=body,
        headers=headers,
        method=method
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read()
        return json.loads(raw.decode("utf-8")) if raw else None


try:
    result = discord_request(
        f"/channels/{FORUM_ID}/threads",
        method="POST",
        payload={
            "name": "🤖 ТЕСТ БОТА — Fortnite",
            "message": {
                "content": (
                    "🤖 **Тестовая публикация Game News Bot**\n\n"
                    "Если ты видишь это сообщение, бот успешно "
                    "создал публикацию в форуме!"
                )
            },
            "applied_tags": [FORTNITE_TAG, NEWS_TAG]
        }
    )

    print("✅ Публикация успешно создана!")
    print("Название:", result.get("name"))
    print("ID публикации:", result.get("id"))
    print(
        "Ссылка:",
        f"https://discord.com/channels/{result.get('guild_id')}/{result.get('id')}"
    )

except urllib.error.HTTPError as error:
    print("❌ Ошибка Discord:", error.code)
    print(error.read().decode("utf-8", errors="replace"))
