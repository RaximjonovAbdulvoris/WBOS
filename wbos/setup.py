"""python -m wbos.setup: token va kalitni so'raydi, guruh va akkaunt ID sini o'zi topadi."""
import asyncio
import json
import os
import re
import secrets
import sys
from getpass import getpass
from pathlib import Path

import openai
from telegram import Bot
from telegram.error import Conflict, InvalidToken, NetworkError, TelegramError

from .brain import KEY_ENV, MODEL, RULES, ask, connect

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


def env_text(token, key, old=Path(".env")):
    """Yangi .env matni. Qo'lda yozilgan panel sozlamasi saqlanadi."""
    lines = {KEY_ENV: key, "BOT_TOKEN_PARK": token, "WBOS_DB": DB_PATH}
    extra = [line for line in (old.read_text().splitlines() if old.exists() else ())
             if line.startswith("WBOS_PANEL_")]
    return "\n".join([f"{k}={v}" for k, v in lines.items()] + extra) + "\n"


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


def clean(text):
    """Terminalga qo'yganda qo'shilib qoladigan belgilarni (Ctrl+V, ESC, bo'shliq) olib tashlaydi."""
    text = re.sub(r"\x1b\[[0-9;]*[~A-Za-z]", "", text)
    return re.sub(r"[^\x21-\x7e]", "", text).strip("\"'")


def explain(error):
    status = getattr(error, "status_code", None)
    text = getattr(error, "message", "") or type(error).__name__
    if status == 401:
        return "Kalit noto'g'ri yoki o'chirilgan. Experiential, Settings, API Keys bo'limidan oling."
    if status == 402 or "credit" in text.lower() or "quota" in text.lower():
        return f"Kalit o'tdi, lekin Experiential hisobida pul yetmayapti: {text[:200]}"
    if isinstance(error, openai.APIConnectionError):
        return "Server Experiential'ga ulana olmadi. Internet yoki firewall'ni tekshiring."
    return f"Experiential javobi ({status}): {text[:300]}"


async def ask_key():
    while True:
        key = clean(getpass("Experiential API kaliti (yozganingiz ko'rinmaydi, yo'q bo'lsa Enter): "))
        if not key:
            print("  Mayli, AI o'chiq turadi: xabarlar operatorga boradi.")
            return ""
        print(f"  {len(key)} ta belgi keldi, sinov so'rovi yuborilyapti...")
        try:
            async with connect(key) as client:
                decision, (sent, got) = await ask(
                    client, RULES.format(park="Sinov", answers="(yo'q)"),
                    "<suhbat>\nHaydovchi: assalomu alaykum\n</suhbat>\nQaror ber.")
        except openai.OpenAIError as error:
            print(f"  ❌ {explain(error)}".replace(key, "[kalit]"))
            continue
        except ValueError:
            decision = None
        if decision is None:
            print("  ❌ Kalit o'tdi, lekin model kerakli formatda javob bermadi. Shu qatorni yuboring.")
            continue
        print(f"  ✅ {MODEL} javob berdi: {decision.reply}")
        print(f"  Tokenlar: kirgan {sent}, chiqqan {got}")
        return key


async def ask_bot():
    while True:
        token = clean(getpass("Bot tokeni (yozganingiz ko'rinmaydi): "))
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


async def change_key():
    """Faqat AI kalitini almashtiradi: token, guruh, akkaunt va javoblar o'zgarmaydi."""
    env = dict(line.split("=", 1) for line in Path(".env").read_text().splitlines() if "=" in line)
    key = await ask_key()
    if not key:
        sys.exit("Kalit kiritilmadi, hech narsa o'zgarmadi.")
    target = Path("parks/park.toml")
    text = target.read_text(encoding="utf-8")
    write_private(target, re.sub(r'(?m)^rejim = "ochiq_emas"', 'rejim = "taklif"', text), 0o644)
    write_private(".env", env_text(env["BOT_TOKEN_PARK"], key), 0o600)


def main():
    only_key = "--kalit" in sys.argv and Path(".env").exists()
    try:
        asyncio.run(change_key() if only_key else run())
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nTo'xtatildi, hech narsa saqlanmadi.")


if __name__ == "__main__":
    main()
