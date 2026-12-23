"""python -m wbos.main: hamma faol parkni bitta jarayonda ishga tushiradi."""
import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

from telegram import Update

from .app import ParkApp
from .brain import Brain
from .config import ConfigError, load_parks
from .db import DB


async def run():
    parks = load_parks(Path(os.environ.get("WBOS_PARKS", "parks")))
    if not parks:
        raise ConfigError("Faol park yo'q. parks/ ichida faol = true qiling")
    if not os.environ.get("ANTHROPIC_API_KEY") and any(p.mode != "ochiq_emas" for p in parks):
        raise ConfigError("ANTHROPIC_API_KEY .env ichida yo'q")
    db = DB(os.environ.get("WBOS_DB") or "wbos.db")
    brain = Brain(db) if os.environ.get("ANTHROPIC_API_KEY") else Brain(db, client=object())
    stop = asyncio.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    started = []
    try:
        for park in parks:
            try:
                item = ParkApp(park, db, brain)
                app = item.build()
                await app.initialize()
                await app.updater.start_polling(allowed_updates=[
                    Update.MESSAGE, Update.CALLBACK_QUERY, Update.BUSINESS_CONNECTION,
                    Update.BUSINESS_MESSAGE])
                await app.start()
                started.append(app)
                item.resume()
                logging.info("%s ishga tushdi, rejim: %s", park.slug, park.mode)
            except Exception as error:  # bitta parkning xatosi boshqalarini to'xtatmaydi
                logging.error("%s ishga tushmadi: %s", park.slug, type(error).__name__)
        if not started:
            raise ConfigError("Hech bir park ishga tushmadi")
        await stop.wait()
    finally:
        for app in started:
            await app.updater.stop()
            await app.stop()
            await app.shutdown()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # manzilida bot tokeni bor
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    try:
        asyncio.run(run())
    except ConfigError as error:
        sys.exit(f"Sozlama xatosi: {error}")


if __name__ == "__main__":
    main()
