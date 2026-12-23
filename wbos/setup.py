"""python -m wbos.setup: token va kalitni so'raydi, guruh va akkaunt ID sini o'zi topadi."""
import asyncio
import json
import os
import re
import secrets
import sys
from getpass import getpass
from pathlib import Path

import anthropic
from telegram import Bot
from telegram.error import Conflict, InvalidToken, NetworkError, TelegramError

MODEL = "claude-haiku-5-5"
DB_PATH = "/var/lib/wbos/wbos.db"


def match(update, code):
    """Kodli xabar qayerdan keldi: ("guruh" | "akkaunt", id) yoki None."""
    message = update.message
    words = (message.text or "").split() if message else []
    if len(words) != 2 or words[0].split("@")[0] not in ("/ulash", "/start") or words[1] != code:
        return None
    if message.chat.type in ("group", "supergroup"):
        return "guruh", message.chat.id
    if message.chat.type == "private":
        return "akkaunt", message.chat.id
    return None


async def wait_for(bot, kind, code, offset):
    """Kerakli joydan kod kelguncha kutadi. (id, keyingi offset) qaytaradi."""
    while True:
        try:
            updates = await bot.get_updates(offset=offset, timeout=25, read_timeout=35,
                                            allowed_updates=["message"])
        except Conflict:
            sys.exit("Bu token boshqa joyda ishlab turibdi. Yangi test bot tokenini bering.")
        except NetworkError:
            await asyncio.sleep(2)
            continue
        for update in updates:
            offset = update.update_id + 1
            found = match(update, code)
            if found and found[0] == kind:
                return found[1], offset


def env_text(token, key):
    return (f"ANTHROPIC_API_KEY={key}\nBOT_TOKEN_PARK={token}\n"
            f"WBOS_MODEL={MODEL}\nWBOS_DB={DB_PATH}\n")


def park_text(sample, name, account_id, group_id, mode):
    """Namunadan park faylini yasaydi, javoblar bo'limi o'zgarmaydi."""
    values = {"nomi": json.dumps(name, ensure_ascii=False), "faol": "true",
              "bot_token_env": '"BOT_TOKEN_PARK"', "akkaunt_id": account_id,
              "operator_guruh": group_id, "rejim": f'"{mode}"'}
    for key, value in values.items():
        sample, n = re.subn(rf"(?m)^{key} = .*$", lambda _: f"{key} = {value}", sample)
        assert n == 1, key
    return sample


def write_private(path, text, mode):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        os.fchmod(file.fileno(), mode)
        file.write(text)


async def ask_key():
    while True:
        key = getpass("AI kaliti (yozganingiz ko'rinmaydi, yo'q bo'lsa Enter): ").strip()
        if not key:
            print("  Mayli, AI o'chiq turadi: xabarlar operatorga boradi.")
            return ""
        try:
            async with anthropic.AsyncAnthropic(api_key=key) as client:
                await client.models.retrieve(MODEL)
            print("  ✅ Kalit ishlaydi")
            return key
        except (anthropic.AnthropicError, ValueError, UnicodeError) as error:
            print(f"  ❌ Kalit o'tmadi ({type(error).__name__}). Qayta kiriting.")


async def ask_bot():
    while True:
        token = getpass("Bot tokeni (yozganingiz ko'rinmaydi): ").strip()
        if not re.fullmatch(r"\d+:[\w-]{30,}", token):
            print("  ❌ Token noto'g'ri ko'rinyapti. BotFather'dan to'liq nusxalang.")
            continue
        bot = Bot(token)
        try:
            await bot.initialize()
        except InvalidToken:
            print("  ❌ Telegram bu tokenni tanimadi.")
            continue
        except TelegramError as error:
            print(f"  ❌ Telegram'ga ulanib bo'lmadi ({type(error).__name__}).")
            continue
        if (await bot.get_webhook_info()).url:
            await bot.shutdown()
            print("  ❌ Bu bot boshqa tizimda ishlayapti. Yangi test bot oching.")
            continue
        print(f"  ✅ @{bot.username}")
        if not bot.bot.can_connect_to_business:
            print("  ⚠️ Secretary Mode yoqilmagan. BotFather'da yoqing, keyin ham bo'ladi.")
        return token, bot


async def run():
    name = input("Taxopark nomi: ").strip() or "Taxopark"
    token, bot = await ask_bot()
    async with bot:
        key = await ask_key()
        code = secrets.token_hex(4)
        print(f"\nBotni operatorlar guruhiga qo'shing va guruhda shuni yozing:\n\n  /ulash {code}\n")
        group_id, offset = await wait_for(bot, "guruh", code, None)
        print("  ✅ Guruh topildi")
        print("\nTaxopark akkauntidan (hozircha TEST akkaunt) botning o'ziga shuni yozing:"
              f"\n\n  /ulash {code}\n")
        account_id, offset = await wait_for(bot, "akkaunt", code, offset)
        print("  ✅ Akkaunt topildi")
        await bot.get_updates(offset=offset, timeout=0)  # o'qilganini belgilaydi
    sample = Path("parks/namuna.toml").read_text(encoding="utf-8")
    target = Path("parks/park.toml")
    if target.exists():  # qayta sozlashda park yozgan javoblar saqlanadi
        sample = target.read_text(encoding="utf-8")
    write_private(target, park_text(sample, name, account_id, group_id,
                                    "taklif" if key else "ochiq_emas"), 0o644)
    write_private(".env", env_text(token, key), 0o600)


def main():
    try:
        asyncio.run(run())
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nTo'xtatildi, hech narsa saqlanmadi.")


if __name__ == "__main__":
    main()
