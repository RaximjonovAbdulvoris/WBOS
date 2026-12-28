"""python -m wbos.main: hamma faol parkni bitta jarayonda ishga tushiradi."""
import asyncio
import logging
import os
import signal
import sys
from functools import partial
from pathlib import Path

from telegram import Update

from . import ocr
from .app import ParkApp
from .brain import KEY_ENV, Brain
from .config import ConfigError, load_parks
from .db import DB
from .panel import Panel, check_url


async def run():
    parks = load_parks(Path(os.environ.get("WBOS_PARKS", "parks")))
    if not parks:
        raise ConfigError("Faol park yo'q. parks/ ichida faol = true qiling")
    if not os.environ.get(KEY_ENV) and any(p.mode != "ochiq_emas" for p in parks):
        raise ConfigError(f"{KEY_ENV} .env ichida yo'q")
    db = DB(os.environ.get("WBOS_DB") or "wbos.db")
    brain = Brain(db) if os.environ.get(KEY_ENV) else Brain(db, client=object())
    engine = await ocr.find_engine()
    reader = partial(ocr.read_documents, engine=engine) if engine else None
    logging.info("Hujjat o'qish: %s", engine[1] if engine else "o'chiq, tesseract o'rnatilmagan")
    stop = asyncio.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    owners = {int(x) for x in os.environ.get("WBOS_PANEL_EGA", "").replace(",", " ").split()}
    panel = Panel({}, db, check_url(os.environ["WBOS_PANEL_URL"]), owners) \
        if os.environ.get("WBOS_PANEL_URL") else None
    started, runner = [], None
    try:
        for park in parks:
            try:
                item = ParkApp(park, db, brain, reader=reader)
                app = item.build()
                await app.initialize()
                await app.updater.start_polling(allowed_updates=[
                    Update.MESSAGE, Update.CALLBACK_QUERY, Update.BUSINESS_CONNECTION,
                    Update.BUSINESS_MESSAGE])
                await app.start()
                started.append(app)
                if panel:
                    item.panel, panel.apps[park.slug] = panel, item
                item.resume()
                logging.info("%s ishga tushdi, rejim: %s", park.slug, park.mode)
            except Exception as error:  # bitta parkning xatosi boshqalarini to'xtatmaydi
                logging.error("%s ishga tushmadi: %s", park.slug, type(error).__name__)
        if not started:
            raise ConfigError("Hech bir park ishga tushmadi")
        if panel:
            runner = await panel.serve(int(os.environ.get("WBOS_PANEL_PORT") or 8080))
        await stop.wait()
    finally:
        if runner:
            await runner.cleanup()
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
