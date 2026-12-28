"""Hujjat o'qish. Hamma ma'lumot o'ylab topilgan, haqiqiy hujjat yo'q."""
import asyncio
import shutil
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw, ImageFont
from test_wbos import DRIVER, GROUP, World, run

from wbos import form, ocr
from wbos.ocr import Word

PINFL = "12345678901234"


def words(*lines, confidence=96):
    result = []
    for i, text in enumerate(lines):
        x = 30
        for token in text.split():
            result.append(Word(token, confidence, x, 40 + i * 60, len(token) * 12, 25))
            x += len(token) * 12 + 15
    return result


def picture(*lines):
    image = Image.new("RGB", (1600, 650), "white")
    draw = ImageDraw.Draw(image)
    for i, text in enumerate(lines):
        draw.text((60, 60 + i * 130), text, fill="black", font=ImageFont.load_default(size=52))
    stream = BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue()


class FakeBot:
    """file_id -> rasm baytlari yoki xato."""
    def __init__(self, files):
        self.files, self.asked = files, []

    async def get_file(self, file_id):
        self.asked.append(file_id)
        raw = self.files[file_id]
        if isinstance(raw, Exception):
            raise raw

        async def download():
            return bytearray(raw)
        return SimpleNamespace(file_size=len(raw), download_as_bytearray=download)


LICENCE = ("3. TEST CITY 01.02.1990", "4a. 01.01.2020 4b. 01.02.2030", f"4d. {PINFL}", "5. AB1234567")


# ---------- maydonlar ----------
def test_licence_fields():
    values = ocr.parse(words(*LICENCE, "8. OTHER ADDRESS"), "license_front", 1600, 900)
    assert values == {"pinfl": {PINFL}, "birth_date": {"01.02.1990"}, "birth_place": {"TEST CITY"},
                      "license_number": {"AB1234567"}, "license_expiry": {"01.02.2030"}}


@pytest.mark.parametrize("line, confidence", [
    ("3. TEST CITY 31.02.1990", 96), ("4d. 123456789O1234", 96), (f"4d. {PINFL}", 40)])
def test_doubtful_text_is_left_empty(line, confidence):
    values = ocr.parse(words(line, confidence=confidence), "license_front", 1600, 900)
    assert not values["birth_date"] and not values["pinfl"]


@pytest.mark.parametrize("text, left, top, found", [
    ("ABC0012345", 800, 100, True), ("ABC0012345", 20, 100, False),
    ("ABC0012345", 800, 800, False), ("01A123BC", 800, 100, False)])
def test_tech_serial_position_and_plate(text, left, top, found):
    values = ocr.parse([Word(text, 96, left, top, 150, 25)], "tech_back", 1200, 900)
    assert values["vehicle_registration"] == ({text} if found else set())


def test_engine_row_is_not_serial():
    row = [Word("14.", 96, 650, 100, 50, 25), Word("AB1234567", 96, 800, 100, 160, 25)]
    assert not ocr.parse(row, "tech_back", 1200, 900)["vehicle_registration"]


# ---------- natija ----------
def test_different_readings_are_shown_not_chosen():
    text = ocr.card(7, ocr.Reading({"pinfl": {PINFL, "12345678901235"}, "license_number": {"AB1234567"}}, []),
                    ("pinfl", "license_number", "license_expiry"))
    assert "№7" in text and "AB1234567" in text and "tekshiring" in text
    assert PINFL not in text and "har xil" in text and "rasmdan qarang" in text


def test_failed_photo_does_not_stop_others(monkeypatch):
    async def recognize(engine, raw):
        return words(f"4d. {PINFL}")
    monkeypatch.setattr(ocr, "recognize", recognize)
    bot = FakeBot({"p": RuntimeError("tarmoq"), "l": picture("x"), "s": picture("x")})
    data = {"passport_front": "p", "license_front": "l", "selfie": "s", "plate": "01A123BC"}
    result = asyncio.run(ocr.read_documents(bot, data, ("tesseract", "eng")))
    assert result.failed == ["passport_front"] and result.values["pinfl"] == {PINFL}
    assert "s" not in bot.asked


def test_time_limit_keeps_finished_photos(monkeypatch):
    async def recognize(engine, raw):
        await asyncio.sleep(5)
    monkeypatch.setattr(ocr, "recognize", recognize)
    monkeypatch.setattr(ocr, "TOTAL_SECONDS", 0.05)
    result = asyncio.run(ocr.read_documents(FakeBot({"l": picture("x")}), {"license_front": "l"}, ("t", "eng")))
    assert result.failed == ["license_front"]


def test_big_file_is_refused():
    bot = FakeBot({"l": b"0" * (ocr.MAX_BYTES + 1)})
    result = asyncio.run(ocr.read_documents(bot, {"license_front": "l"}, ("t", "eng")))
    assert result.failed == ["license_front"]


def test_reader_process_gets_no_secrets(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN_X", "sir")
    assert "sir" not in ocr.environment().values()


@pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract o'rnatilmagan")
def test_real_tesseract_reads_synthetic_licence():
    async def go():
        engine = await ocr.find_engine()
        return await ocr.read_documents(FakeBot({"l": picture(*LICENCE)}), {"license_front": "l"}, engine)
    result = asyncio.run(go())
    assert not result.failed
    assert result.values["pinfl"] == {PINFL} and result.values["license_number"] == {"AB1234567"}
    assert result.values["birth_date"] == {"01.02.1990"} and result.values["license_expiry"] == {"01.02.2030"}


def test_missing_engine_is_none(monkeypatch):
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    assert asyncio.run(ocr.find_engine()) is None


# ---------- guruh ----------
async def fill(w):
    w.db.touch_chat("a", DRIVER, None, "Ali")
    app = w.db.start_application("a", DRIVER, "moshina")
    for key, _ in form.STEPS["moshina"][:-1]:
        w.db.save_field(app["id"], key, "f")
    await w.private(text="01A123BC")


def test_reading_is_posted_after_the_card():
    async def go():
        async with World() as w:
            async def reader(bot, data):
                assert w.db.application("a", 1)["status"] == "sent"
                return ocr.Reading({"vehicle_registration": {"ABC0012345"}}, [])
            w.item.reader = reader
            await fill(w)
            card, reading = w.tg.sent(GROUP)
            assert "reply_markup" in card and "ABC0012345" in reading["text"]
            assert "ABC0012345" not in w.db.application("a", 1)["data"]
            assert "JShShIR" not in reading["text"]  # moshina arizasida pasport yo'q
    run(go())


def test_reader_error_keeps_application_working():
    async def go():
        async with World() as w:
            async def reader(bot, data):
                raise RuntimeError("buzildi")
            w.item.reader = reader
            await fill(w)
            assert "rasmdan qarang" in w.tg.sent(GROUP)[-1]["text"]
            await w.press("a:ready:1")
            assert w.db.application("a", 1)["status"] == "ready"
    run(go())


def test_broken_engine_does_not_stop_the_bot(monkeypatch):
    async def broken(*args, **kw):
        raise asyncio.TimeoutError
    monkeypatch.setattr(ocr.shutil, "which", lambda name: "/usr/bin/tesseract")
    monkeypatch.setattr(ocr, "_tesseract", broken)
    assert asyncio.run(ocr.find_engine()) is None


@pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract o'rnatilmagan")
def test_real_tesseract_reads_sideways_photo():
    stream = BytesIO()
    Image.open(BytesIO(picture(*LICENCE))).rotate(90, expand=True).save(stream, "PNG")

    async def go():
        engine = await ocr.find_engine()
        return await ocr.read_documents(FakeBot({"l": stream.getvalue()}), {"license_front": "l"}, engine)
    assert asyncio.run(go()).values["pinfl"] == {PINFL}
