"""Входит во все аккаунты из ACCOUNTS (config.py) и создаёт файлы *.session.
Бота и мониторинг не запускает. Для каждого нового аккаунта спросит
номер телефона, код из Telegram и пароль 2FA (если включён)."""
import asyncio

from pyrogram import Client

import config


async def main():
    accounts = getattr(config, "ACCOUNTS", None) or [
        {"name": "main", "session": "nft_parser_session"}
    ]
    for cfg in accounts:
        name = cfg.get("name") or cfg["session"]
        print(f"\n=== Аккаунт {name} (сессия {cfg['session']}) ===")
        client = Client(
            cfg["session"],
            api_id=cfg.get("api_id", config.API_ID),
            api_hash=cfg.get("api_hash", config.API_HASH),
            lang_code="ru",
        )
        try:
            await client.start()
            me = await client.get_me()
            print(f"OK: {name} -> {me.first_name} @{me.username or me.id}")
        except Exception as exc:
            print(f"ОШИБКА {name}: {exc}")
        finally:
            try:
                await client.stop()
            except Exception:
                pass

    print("\nГотово. Файлы *.session лежат в этой папке.")


asyncio.run(main())