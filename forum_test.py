import json
import os
import urllib.request
import urllib.error

API = "https://discord.com/api/v10"

token = os.environ["DISCORD_TOKEN"]
forum_id = os.environ["DISCORD_FORUM_ID"]

request = urllib.request.Request(
    f"{API}/channels/{forum_id}",
    headers={
        "Authorization": f"Bot {token}",
        "User-Agent": "GameNewsBot/1.0"
    }
)

try:
    with urllib.request.urlopen(request, timeout=30) as response:
        channel = json.loads(response.read().decode("utf-8"))

    print("✅ Подключение к форуму успешно!")
    print("Название:", channel.get("name"))
    print("ID:", channel.get("id"))
    print("Тип канала:", channel.get("type"))

    print("\nДоступные теги:")
    for tag in channel.get("available_tags", []):
        print(f"- {tag['name']} | ID: {tag['id']}")

except urllib.error.HTTPError as error:
    print("❌ Ошибка Discord:", error.code)
    print(error.read().decode("utf-8", errors="replace"))
