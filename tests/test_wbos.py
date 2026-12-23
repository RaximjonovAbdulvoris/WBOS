import asyncio
import json
from types import SimpleNamespace

import pytest
from telegram import Update
from telegram.ext import Application
from telegram.request import BaseRequest

from wbos import form
from wbos.app import ParkApp
from wbos.brain import HUMAN_REPLY, Brain, Decision, check, mask
from wbos.config import Answer, ConfigError, Park, load_park
from wbos.db import DB

ACCOUNT, GROUP, DRIVER = 500, -100, 77


def make_park(**kw):
    base = dict(slug="a", name="A Park", token="1:x", account_id=ACCOUNT, group_id=GROUP,
                mode="avto", answers=(Answer("vaqt", "Ish vaqti", "Ofis 9:00 dan 18:00 gacha."),))
    return Park(**{**base, **kw})


def decision(**kw):
    base = dict(kind="question", action="answer", answer_ids=["vaqt"],
                reply="Ofis 9:00 dan 18:00 gacha.", summary="Ish vaqtini so'radi")
    return Decision(**{**base, **kw})


class FakeTelegram(BaseRequest):
    def __init__(self):
        self.calls, self.fail, self.n = [], set(), 1000

    async def initialize(self): pass
    async def shutdown(self): pass
    read_timeout = 1

    async def do_request(self, url, method, request_data=None, **_):
        name = url.rsplit("/", 1)[1]
        data = dict(request_data.parameters) if request_data else {}
        self.calls.append((name, data))
        self.n += 1
        key = (name, "account" if data.get("business_connection_id") else "bot", data.get("chat_id"))
        if key in self.fail:
            return 403, json.dumps({"ok": False, "error_code": 403, "description": "no"}).encode()
        user = {"id": 1, "is_bot": True, "first_name": "Bot", "username": "park_bot"}
        message = {"message_id": self.n, "date": 1, "chat": {"id": data.get("chat_id", 1), "type": "private"}}
        result = {
            "getMe": user, "answerCallbackQuery": True, "sendMediaGroup": [message],
            "getBusinessConnection": {
                "id": data.get("business_connection_id"), "user_chat_id": 1, "date": 1, "is_enabled": True,
                "user": {"id": ACCOUNT if data.get("business_connection_id") == "ok" else 666,
                         "is_bot": False, "first_name": "P"}},
        }.get(name, message)
        return 200, json.dumps({"ok": True, "result": result}).encode()

    def sent(self, chat, account=None):
        return [d for n, d in self.calls if n == "sendMessage" and d["chat_id"] == chat
                and (account is None or bool(d.get("business_connection_id")) == account)]


class FakeAI:
    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []
        self.messages = self

    async def parse(self, **kw):
        self.requests.append(kw)
        item = self.answers.pop(0)
        if callable(item):
            item = item()
        return SimpleNamespace(stop_reason="end_turn", parsed_output=item, usage=SimpleNamespace(
            input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0))


class World:
    def __init__(self, *answers, **park):
        self.db, self.ai, self.tg = DB(), FakeAI(*answers), FakeTelegram()
        self.item = ParkApp(make_park(**park), self.db, Brain(self.db, self.ai), wait=0.01, album_wait=0.01)
        self.n = 0

    async def __aenter__(self):
        builder = Application.builder
        Application.builder = staticmethod(
            lambda: builder().request(self.tg).get_updates_request(self.tg))
        try:
            self.app = self.item.build()
        finally:
            Application.builder = builder
        await self.app.initialize()
        return self

    async def __aexit__(self, *_):
        await self.app.shutdown()

    async def push(self, settle=True, **body):
        self.n += 1
        await self.app.process_update(Update.de_json({"update_id": self.n, **body}, self.app.bot))
        if settle:
            await self.settle()

    async def settle(self):
        while self.item.timers:
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.03)

    def _msg(self, who, chat, **kw):
        self.n += 1
        m = {"message_id": self.n, "date": 1, "from": {"id": who, "is_bot": False, "first_name": "Ali"},
             "chat": chat, **kw}
        if str(kw.get("text", "")).startswith("/"):
            m["entities"] = [{"type": "bot_command", "offset": 0, "length": len(kw["text"].split()[0])}]
        if "photo" in kw:
            m["photo"] = [{"file_id": kw["photo"], "file_unique_id": "u", "width": 1, "height": 1}]
        return m

    async def account(self, who=DRIVER, link="ok", settle=True, **kw):
        chat = {"id": DRIVER, "type": "private", "first_name": "Ali"}
        await self.push(settle, business_message={**self._msg(who, chat, **kw), "business_connection_id": link})

    async def private(self, **kw):
        await self.push(message=self._msg(DRIVER, {"id": DRIVER, "type": "private", "first_name": "Ali"}, **kw))

    async def press(self, data, chat=GROUP):
        await self.push(callback_query={
            "id": "1", "chat_instance": "1", "data": data,
            "from": {"id": 9, "is_bot": False, "first_name": "Operator"},
            "message": {"message_id": 5, "date": 1, "chat": {"id": chat, "type": "supergroup"}, "text": "karta"}})


def run(coro):
    asyncio.run(asyncio.wait_for(coro, 10))


# ---------- qoidalar ----------
def test_check_allows_grounded_answer():
    assert check(decision(), make_park(), "nechida").reply


@pytest.mark.parametrize("bad", [
    dict(answer_ids=[]), dict(answer_ids=["yoq"]), dict(reply="Ofis 8:30 dan ishlaydi."),
    dict(kind="bonus", action="collect", answer_ids=[], reply="Bonusingiz ertaga tushadi."),
    dict(kind="withdraw", action="collect", answer_ids=[], reply="500 000 so'm to'lab beramiz"),
])
def test_check_blocks_unsafe_reply(bad):
    result = check(decision(**bad), make_park(), "savol")
    assert not result.reply and result.request and result.note


def test_leave_never_uses_ai_text():
    r = check(decision(kind="leave", reply="Hisobingiz yopildi"), make_park(), "shotimni 0 qiling")
    assert r.reply == HUMAN_REPLY and r.request and r.fixed


def test_driver_numbers_may_be_repeated():
    d = decision(kind="withdraw", action="collect", answer_ids=[], reply="450 000 so'm uchun so'rovni oldim.")
    assert check(d, make_park(), "ha 450000").reply


def test_mask():
    text = mask("tel +998 90 123-45-67 karta 8600 1234 5678 9012 pasport AA1234567 summa 450 000")
    assert "123" not in text and "450 000" in text


def test_form_cleaning():
    assert form.clean_phone("90 123 45 67") == "998901234567" and form.clean_phone("123") is None
    assert form.clean_plate("01 а 123 вс") == "01A123BC" and form.clean_plate("salom") is None


def test_config(tmp_path):
    f = tmp_path / "x.toml"
    f.write_text('nomi="X"\nfaol=true\nbot_token_env="T"\nakkaunt_id=1\noperator_guruh=-1\n')
    with pytest.raises(ConfigError):
        load_park(f, {})
    park = load_park(f, {"T": "secret"})
    assert park.mode == "taklif" and "secret" not in repr(park)


# ---------- akkaunt ----------
def test_auto_answer_goes_from_account_and_batches():
    async def go():
        async with World(decision()) as w:
            await w.account(text="salom", settle=False)
            await w.account(text="ofis nechida ochiladi")
            assert len(w.ai.requests) == 1
            assert [m["text"] for m in w.tg.sent(DRIVER, True)] == ["Ofis 9:00 dan 18:00 gacha."]
            assert not w.tg.sent(GROUP)
    run(go())


def test_suggest_mode_waits_for_operator_and_sends_once():
    async def go():
        async with World(decision(), mode="taklif") as w:
            await w.account(text="ofis nechida")
            assert not w.tg.sent(DRIVER) and "AI taklifi" in w.tg.sent(GROUP)[0]["text"]
            await w.press("s:send:1", chat=-999)
            assert not w.tg.sent(DRIVER)
            await w.press("s:send:1")
            await w.press("s:send:1")
            assert len(w.tg.sent(DRIVER, True)) == 1
    run(go())


def test_operator_message_pauses_ai():
    async def go():
        async with World(decision()) as w:
            await w.account(text="ofis nechida", settle=False)
            await w.account(who=ACCOUNT, text="9 da")
            await w.account(text="rahmat")
            assert not w.ai.requests and not w.tg.sent(DRIVER)
    run(go())


def test_operator_writes_while_ai_is_thinking():
    async def go():
        w = World(lambda: (w.db.pause("a", DRIVER, 1), decision())[1])
        async with w:
            await w.account(text="ofis nechida")
            assert w.ai.requests and not w.tg.sent(DRIVER)
    run(go())


def test_foreign_account_is_ignored():
    async def go():
        async with World(decision()) as w:
            await w.account(text="salom", link="begona")
            assert not w.ai.requests and not w.db.chat("a", DRIVER)
    run(go())


def test_leave_opens_urgent_card_and_closes_once():
    async def go():
        async with World(decision(kind="leave", action="operator", reply="", summary="Bonusdan norozi")) as w:
            await w.account(text="oka shotimni 0 qilib bering")
            assert "KETMOQCHI" in w.tg.sent(GROUP)[0]["text"]
            assert w.tg.sent(DRIVER, True)[0]["text"] == HUMAN_REPLY
            await w.press("r:done:1")
            assert w.db.request("a", 1)["status"] == "done"
            await w.press("r:no:1")
            assert w.db.request("a", 1)["status"] == "done"
    run(go())


def test_limit_sends_to_operator_without_ai():
    async def go():
        async with World(monthly_limit=0) as w:
            await w.account(text="savol bor")
            assert not w.ai.requests and "limiti" in w.tg.sent(GROUP)[0]["text"]
    run(go())


def test_voice_is_forwarded():
    async def go():
        async with World() as w:
            await w.account(voice={"file_id": "v1", "file_unique_id": "v", "duration": 3})
            assert ("sendVoice", "v1") in [(n, d.get("voice")) for n, d in w.tg.calls]
    run(go())


def test_reply_failure_is_reported():
    async def go():
        async with World(decision()) as w:
            w.tg.fail.add(("sendMessage", "account", DRIVER))
            await w.account(text="ofis nechida")
            assert "yuborilmadi" in w.tg.sent(GROUP)[0]["text"]
    run(go())


# ---------- ariza ----------
def test_full_application_across_account_and_bot():
    async def go():
        join = decision(kind="join", action="collect", answer_ids=[], reply="Arizani botda to'ldiring.")
        async with World(join, decision(action="operator", reply="")) as w:
            await w.account(text="ulansak boladimi")
            assert "t.me/park_bot?start=ariza" in json.dumps(w.tg.sent(DRIVER, True)[0])
            await w.private(text="/start ariza")
            await w.private(text="123")
            assert "noto'g'ri" in w.tg.sent(DRIVER, False)[-1]["text"]
            await w.private(text="90 123 45 67")
            await w.private(photo="p1")
            await w.account(photo="p2")          # qiynalib, akkauntga tashladi
            await w.account(text="tushunmadim")
            assert "HOLAT" in w.ai.requests[-1]["messages"][0]["content"]
            for i in range(3, 12):
                await w.private(photo=f"p{i}")
            await w.private(text="01 A 123 BC")
            card = w.tg.sent(GROUP)[-1]
            assert "+998901234567" in card["text"] and "01A123BC" in card["text"]
            albums = [d for n, d in w.tg.calls if n == "sendMediaGroup"]
            singles = [d for n, d in w.tg.calls if n == "sendPhoto"]
            assert "p1" in str(albums) and "p10" in str(albums) and singles[0]["photo"] == "p11"
            await w.press("a:work:1")
            await w.press("a:ready:1")
            await w.press("a:bad:1")
            assert w.db.application("a", 1)["status"] == "ready"
            assert "tayyor" in w.tg.sent(DRIVER, False)[-1]["text"]
    run(go())


def test_failed_application_is_kept():
    async def go():
        async with World() as w:
            w.db.touch_chat("a", DRIVER, None, "Ali")
            app = w.db.start_application("a", DRIVER, "moshina")
            for key, _ in form.STEPS["moshina"][:-1]:
                w.db.save_field(app["id"], key, "f")
            w.tg.fail.add(("sendMessage", "bot", GROUP))
            await w.private(text="01A123BC")
            assert w.db.filling("a", DRIVER)
            w.tg.fail.clear()
            await w.private(text="/start moshina")
            assert w.db.application("a", app["id"])["status"] == "sent"
    run(go())


def test_parks_are_isolated_and_report_works():
    async def go():
        async with World(decision(kind="bonus", action="operator", reply="")) as w:
            await w.account(text="bonus tushmadi oka")
            assert w.db.request("b", 1) is None and w.db.waiting_chats("b") == []
            await w.push(message=w._msg(9, {"id": GROUP, "type": "supergroup", "title": "g"}, text="/hisobot"))
            assert "Bonus shikoyati: 1" in w.tg.sent(GROUP)[-1]["text"]
    run(go())
