"""Veb-panel: kirish, parklar ajralishi, karta, so'rov va suhbat."""
import re
from contextlib import asynccontextmanager

import pytest
from aiohttp.test_utils import TestClient, TestServer
from telegram.error import TelegramError
from test_wbos import DRIVER, GROUP, World, decision, make_park, run

from wbos import form, ocr
from wbos.app import ParkApp
from wbos.config import ConfigError
from wbos.panel import Panel, check_url

PINFL = "12345678901234"


@asynccontextmanager
async def site(*answers, login=True, **park):
    """A va B parkli panel. Mijoz A park operatori bo'lib kirgan."""
    async with World(*answers, **park) as w:
        other = ParkApp(make_park(slug="b", name="B Park", token="2:x", group_id=-200), w.db, w.item.brain)
        other.bot = w.item.bot
        w.panel = Panel({"a": w.item, "b": other}, w.db, "http://127.0.0.1")
        w.item.panel = w.panel
        async with TestClient(TestServer(w.panel.web())) as client:
            w.panel.url = w.origin = str(client.make_url("")).rstrip("/")
            w.web = client
            if login:
                await enter(w, ["a"])
            yield w


async def enter(w, parks, who="Operator Vali"):
    link = w.panel.invite(parks, who)
    return await post(w, link.removeprefix(w.origin))


async def post(w, path, origin=None, **data):
    return await w.web.post(path, data=data, headers={"Origin": origin or w.origin}, allow_redirects=False)


async def text(w, path):
    answer = await w.web.get(path)
    assert answer.status == 200, (path, answer.status)
    return await answer.text()


def application(w, park="a", kind="ariza", chat=DRIVER, name="Ali"):
    w.db.touch_chat(park, chat, "ok", name)
    app = w.db.start_application(park, chat, kind)
    for key, _ in form.STEPS[kind]:
        w.db.save_field(app["id"], key, {"phone": "998901234567", "plate": "01A123BC"}.get(key, f"f-{key}"))
    w.db.move_application(park, app["id"], ["filling"], "sent")
    return app["id"]


# ---------- kirish ----------
def test_pages_need_login():
    async def go():
        async with site(login=False) as w:
            aid = application(w)
            for path in ("/", "/arizalar", f"/arizalar/a/{aid}", f"/rasm/a/{aid}/selfie",
                         "/sorovlar", "/suhbatlar", f"/suhbatlar/a/{DRIVER}", "/javoblar"):
                answer = await w.web.get(path)
                assert answer.status == 401 and "Ali" not in await answer.text(), path
            assert (await post(w, f"/arizalar/a/{aid}/ready")).status == 401
    run(go())


def test_link_works_once_and_not_by_preview():
    async def go():
        async with site(login=False) as w:
            path = w.panel.invite(["a"], "Vali").removeprefix(w.origin)
            assert (await w.web.get(path)).status == 200   # Telegram ko'rinishi havolani kuydirmaydi
            assert (await w.web.get("/")).status == 401
            assert (await post(w, path)).status == 303
            assert "Vali" in await text(w, "/")
            w.web.session.cookie_jar.clear()
            assert (await post(w, path)).status == 410
    run(go())


def test_old_link_and_old_session_expire(monkeypatch):
    async def go():
        async with site() as w:
            path = w.panel.invite(["a"], "Vali").removeprefix(w.origin)
            now = w.panel.now()
            w.panel.now = lambda: now + 13 * 3600
            assert (await post(w, path)).status == 410
            assert (await w.web.get("/")).status == 401
    run(go())


def test_logout():
    async def go():
        async with site() as w:
            await post(w, "/chiqish")
            assert (await w.web.get("/")).status == 401
    run(go())


def test_other_site_cannot_press_buttons():
    async def go():
        async with site() as w:
            aid = application(w)
            assert (await post(w, f"/arizalar/a/{aid}/ready", origin="https://yomon.example")).status == 403
            assert (await w.web.post(f"/arizalar/a/{aid}/ready")).status == 403
            assert w.db.application("a", aid)["status"] == "sent"
    run(go())


@pytest.mark.parametrize("url, ok", [("https://panel.uz", True), ("http://127.0.0.1:8080", True),
                                     ("http://panel.uz", False), ("panel.uz", False)])
def test_panel_address_must_be_https(url, ok):
    if ok:
        assert check_url(url + "/") == url
    else:
        with pytest.raises(ConfigError):
            check_url(url)


def test_panel_command_checks_group_membership():
    async def go():
        async with site(login=False) as w:
            status = {"value": "left"}

            async def member(chat, user):
                assert chat == GROUP
                if status["value"] == "xato":
                    raise TelegramError("no")
                return type("M", (), {"status": status["value"]})
            w.item.is_member = member
            for value in ("left", "kicked", "xato"):
                status["value"] = value
                await w.private(text="/panel")
                assert "/kirish" not in str(w.tg.sent(DRIVER)[-1])
            status["value"] = "administrator"
            await w.private(text="/start panel")
            assert "/kirish?" in str(w.tg.sent(DRIVER)[-1])
            assert not w.db.filling("a", DRIVER)
    run(go())


def test_group_never_gets_the_secret_link():
    async def go():
        async with site(login=False) as w:
            await w.push(message=w._msg(9, {"id": GROUP, "type": "supergroup", "title": "g"}, text="/panel"))
            assert "start=panel" in str(w.tg.sent(GROUP)[-1]) and "/kirish" not in str(w.tg.sent(GROUP)[-1])
    run(go())


# ---------- parklar ajralishi ----------
def test_operator_sees_only_own_park():
    async def go():
        async with site() as w:
            aid = application(w, "b", chat=88, name="Begona")
            w.db.add_message("b", 88, "driver", "sir gap")
            rid = w.db.open_request("b", 88, "bonus", "sir bonus")[0]["id"]
            for path in ("/", "/arizalar", "/arizalar?park=b", "/sorovlar", "/suhbatlar?park=b", "/javoblar"):
                page = await text(w, path)
                assert "Begona" not in page and "sir" not in page and "B Park" not in page, path
            for path in (f"/arizalar/b/{aid}", f"/arizalar/a/{aid}", f"/rasm/b/{aid}/selfie", "/suhbatlar/b/88",
                         "/suhbatlar/a/88"):
                assert (await w.web.get(path)).status == 404, path
            for path in (f"/arizalar/b/{aid}/ready", f"/arizalar/a/{aid}/ready", f"/arizalar/b/{aid}",
                         f"/sorovlar/b/{rid}/done", "/suhbatlar/b/88"):
                assert (await post(w, path, matn="x")).status == 404, path
            assert w.db.application("b", aid)["status"] == "sent" and w.db.request("b", rid)["status"] == "open"
    run(go())


def test_owner_sees_all_parks():
    async def go():
        async with site(login=False) as w:
            application(w, "b", chat=88, name="Begona")
            await enter(w, ["a", "b"])
            assert "Begona" in await text(w, "/") and "Begona" not in await text(w, "/arizalar?park=a")
    run(go())


# ---------- ariza ----------
def test_card_shows_reading_and_operator_fixes_it():
    async def go():
        async with site() as w:
            aid = application(w)
            w.item.reader = lambda bot, data: done(ocr.Reading(
                {"pinfl": {PINFL}, "license_number": {"AB1234567", "AB1234568"}}, []))
            await w.item.read_application(aid, {"license_front": "x"})
            page = await text(w, f"/arizalar/a/{aid}")
            assert PINFL in page and "AB1234567" not in page and "har xil" in page
            assert "+998901234567" in page and "01A123BC" in page
            answer = await post(w, f"/arizalar/a/{aid}", surname="Aliyev", license_number="AB1234567", yolgon="1")
            assert answer.status == 303
            page = await text(w, f"/arizalar/a/{aid}")
            assert "Aliyev" in page and "AB1234567" in page and PINFL in page  # yuborilmagan maydon o'chmaydi
            assert "yolgon" not in w.db.application("a", aid)["fields"]
    run(go())


async def done(value):
    return value


def test_late_reading_never_overwrites_operator():
    async def go():
        async with site() as w:
            aid = application(w)
            await post(w, f"/arizalar/a/{aid}", pinfl="99999999999999")
            w.item.reader = lambda bot, data: done(ocr.Reading({"pinfl": {PINFL}}, []))
            await w.item.read_application(aid, {"license_front": "x"})
            assert "99999999999999" in await text(w, f"/arizalar/a/{aid}")
    run(go())


def test_closing_tells_driver_updates_group_and_wipes_document_numbers():
    async def go():
        async with site() as w:
            aid = application(w)
            await post(w, f"/arizalar/a/{aid}", pinfl=PINFL)
            await post(w, f"/arizalar/a/{aid}/work")
            assert w.db.application("a", aid)["status"] == "working"
            await post(w, f"/arizalar/a/{aid}/ready")
            await post(w, f"/arizalar/a/{aid}/bad")
            row = w.db.application("a", aid)
            assert row["status"] == "ready" and row["closed_by"] == "Operator Vali" and not row["fields"]
            assert [m for m in w.tg.sent(DRIVER) if "tayyor" in m["text"]]
            assert "Operator Vali" in w.tg.sent(GROUP)[-1]["text"]
            await post(w, f"/arizalar/a/{aid}", pinfl=PINFL)
            assert not w.db.application("a", aid)["fields"]
    run(go())


def test_group_button_also_wipes_numbers():
    async def go():
        async with site() as w:
            aid = application(w)
            await post(w, f"/arizalar/a/{aid}", pinfl=PINFL)
            await w.press(f"a:bad:{aid}")
            assert not w.db.application("a", aid)["fields"]
    run(go())


def test_photo_is_served_privately():
    async def go():
        async with site() as w:
            aid = application(w)

            async def load(file_id):
                assert file_id == "f-selfie"
                return b"\xff\xd8\xff rasm"
            w.item.download = load
            answer = await w.web.get(f"/rasm/a/{aid}/selfie")
            assert answer.status == 200 and answer.headers["Content-Type"] == "image/jpeg"
            assert "no-store" in answer.headers["Cache-Control"]
            for step in ("phone", "yoq"):
                assert (await w.web.get(f"/rasm/a/{aid}/{step}")).status == 404
    run(go())


def test_photo_that_is_not_an_image_is_refused():
    async def go():
        async with site() as w:
            aid = application(w)
            w.item.download = lambda file_id: done(b"<script>")
            assert (await w.web.get(f"/rasm/a/{aid}/selfie")).status == 502
    run(go())


# ---------- so'rov va suhbat ----------
def test_request_closed_from_panel():
    async def go():
        async with site() as w:
            w.db.touch_chat("a", DRIVER, "ok", "Ali")
            rid = w.db.open_request("a", DRIVER, "bonus", "Bonus tushmadi")[0]["id"]
            assert "Bonus tushmadi" in await text(w, "/sorovlar")
            await post(w, f"/sorovlar/a/{rid}/done")
            assert w.db.request("a", rid)["status"] == "done"
            assert "bajarildi" in w.tg.sent(DRIVER, True)[-1]["text"]
            assert "Operator Vali" in w.tg.sent(GROUP)[-1]["text"]
            assert (await post(w, f"/sorovlar/a/{rid}/boshqa")).status == 404
    run(go())


def test_reply_from_panel_goes_from_account_and_pauses_ai():
    async def go():
        async with site(decision()) as w:
            await w.account(text="bonus qachon", settle=False)
            await post(w, f"/suhbatlar/a/{DRIVER}", matn="  Ertaga aytamiz ")
            await w.settle()
            assert [m["text"] for m in w.tg.sent(DRIVER, True)] == ["Ertaga aytamiz"]
            assert not w.ai.requests and w.db.paused("a", DRIVER)
            assert w.db.history("a", DRIVER)[-1]["role"] == "operator"
            await post(w, f"/suhbatlar/a/{DRIVER}/ai")
            assert not w.db.paused("a", DRIVER)
    run(go())


def test_failed_reply_is_kept_open():
    async def go():
        async with site() as w:
            w.db.touch_chat("a", DRIVER, "ok", "Ali")
            w.db.add_message("a", DRIVER, "driver", "salom", handled=False)
            w.tg.fail.add(("sendMessage", "account", DRIVER))
            await post(w, f"/suhbatlar/a/{DRIVER}", matn="javobim")
            page = await text(w, f"/suhbatlar/a/{DRIVER}")
            assert "yuborilmadi" in page and "javobim" in page
            assert w.db.unhandled("a", DRIVER)
    run(go())


def test_driver_text_is_never_markup():
    async def go():
        async with site() as w:
            w.db.touch_chat("a", DRIVER, "ok", "<b>Ali</b>")
            w.db.add_message("a", DRIVER, "driver", "<script>alert(1)</script>")
            w.db.open_request("a", DRIVER, "bonus", "<img src=x>")
            for path in ("/", "/sorovlar", "/suhbatlar", f"/suhbatlar/a/{DRIVER}"):
                page = await text(w, path)
                assert "<script>alert" not in page and "<img src=x" not in page and "<b>Ali" not in page
            answer = await w.web.get("/")
            assert "script-src 'self'" in answer.headers["Content-Security-Policy"]
            assert not re.search(r"<script(?! src)|style=\"|onclick", await answer.text())
    run(go())


def test_old_database_is_upgraded(tmp_path):
    import sqlite3

    from wbos.db import DB
    path = tmp_path / "eski.db"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE applications(id INTEGER PRIMARY KEY, park TEXT NOT NULL, chat_id INTEGER NOT NULL, "
              "kind TEXT NOT NULL, data TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'filling', "
              "created INTEGER NOT NULL, sent INTEGER, closed_by TEXT)")
    c.execute("INSERT INTO applications(park,chat_id,kind,created) VALUES('a',1,'ariza',1)")
    c.commit()
    c.close()
    for _ in range(2):
        assert DB(path).application("a", 1)["fields"] is None


def test_bot_process_starts_panel_and_stops_it(tmp_path, monkeypatch):
    import asyncio
    import os
    import signal
    from types import SimpleNamespace

    import aiohttp

    from wbos import main

    async def nothing(*args, **kw): pass
    fake = SimpleNamespace(initialize=nothing, start=nothing, stop=nothing, shutdown=nothing,
                           updater=SimpleNamespace(start_polling=nothing, stop=nothing))
    monkeypatch.setattr(ParkApp, "build", lambda self: fake)
    monkeypatch.setattr(main, "load_parks", lambda folder: [make_park(mode="ochiq_emas")])
    for key, value in {"WBOS_DB": str(tmp_path / "x.db"), "WBOS_PANEL_URL": "https://panel.uz",
                       "WBOS_PANEL_PORT": "18089", "WBOS_PANEL_EGA": "5, 6"}.items():
        monkeypatch.setenv(key, value)

    async def go():
        job = asyncio.create_task(main.run())
        async with aiohttp.ClientSession() as web:
            for _ in range(100):
                try:
                    async with web.get("http://127.0.0.1:18089/") as answer:
                        assert answer.status == 401 and "/panel" in await answer.text()
                    break
                except aiohttp.ClientConnectionError:
                    await asyncio.sleep(0.05)
            else:
                raise AssertionError("panel ochilmadi")
        os.kill(os.getpid(), signal.SIGTERM)
        await job
    run(go())
