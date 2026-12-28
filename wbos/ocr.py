"""Hujjat rasmidan raqamlarni o'qish. HUMOBOT dan ko'chirilgan.

Rasm faqat shu serverdagi tesseract ga beriladi, tashqi xizmatga yuborilmaydi va diskka yozilmaydi.
O'qilgani taxmin: shubhali belgi tuzatilmaydi, bo'sh qoldiriladi, operator rasm bilan solishtiradi.
"""
import asyncio
import csv
import logging
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO, StringIO

from PIL import Image, ImageFilter, ImageOps

log = logging.getLogger(__name__)
MAX_BYTES, MAX_PIXELS = 5_000_000, 30_000_000
PAGE_SECONDS, TOTAL_SECONDS = 8, 60
SURE = 65  # tesseract ishonchi, foiz

FIELDS = {
    "pinfl": "JShShIR", "birth_date": "Tug'ilgan sana", "birth_place": "Tug'ilgan joy",
    "license_number": "Prava raqami", "license_expiry": "Prava muddati",
    "vehicle_registration": "Texpasport raqami",
}
SOURCES = {
    "passport_front": ("pinfl", "birth_date"),
    "license_front": ("pinfl", "birth_date", "birth_place", "license_number", "license_expiry"),
    "tech_front": ("vehicle_registration",),
    "tech_back": ("vehicle_registration",),
}
DATE = r"([0-9]{2})[./-]([0-9]{2})[./-]([0-9]{4})"
SERIAL = r"(?<![A-ZА-Я0-9])([A-ZАВСЕНКМОРТХ]{2,3}\s*[0-9](?:\s*[0-9]){5,8})(?![A-ZА-Я0-9])"
PLATE = r"[0-9]{2}[A-Z][0-9]{3}[A-Z]{2}|[0-9]{5}[A-Z]{3}"
LATIN = str.maketrans("АВСЕНКМОРТХ", "ABCEHKMOPTX")

_one_application = asyncio.Semaphore(1)  # server sekinlashmasin: arizalar navbat bilan


@dataclass
class Word:
    text: str
    confidence: float
    left: int
    top: int
    width: int
    height: int

    @property
    def middle(self):
        return self.top + self.height / 2


@dataclass
class Reading:
    values: dict  # maydon -> topilgan har xil qiymatlar to'plami
    failed: list  # ochilmagan rasmlar


def environment():
    """Tesseract jarayoniga bot tokenlari berilmaydi."""
    return {"PATH": os.defpath, "LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"}


async def _tesseract(binary, *args, stdin=None):
    process = await asyncio.create_subprocess_exec(
        binary, *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, env=environment())
    try:
        output, _ = await asyncio.wait_for(process.communicate(stdin), PAGE_SECONDS)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        raise RuntimeError("tesseract xato bilan tugadi")
    return output.decode("utf-8", errors="replace")


async def find_engine():
    """(dastur, tillar) yoki tesseract yo'q yoki ishlamasa None."""
    binary = shutil.which("tesseract")
    if not binary:
        return None
    try:
        installed = set((await _tesseract(binary, "--list-langs")).splitlines())
    except (asyncio.TimeoutError, OSError, RuntimeError) as error:
        log.error("tesseract ishlamadi: %s", type(error).__name__)
        return None
    languages = [name for name in ("eng", "rus", "uzb") if name in installed]
    return (binary, "+".join(languages)) if "eng" in languages else None


def prepare(raw, rotation=0):
    """Tiniqlashtirilgan PNG, eni, bo'yi."""
    with Image.open(BytesIO(raw)) as original:
        if original.width * original.height > MAX_PIXELS:
            raise ValueError("rasm juda katta")
        image = ImageOps.exif_transpose(original).convert("L")
    if rotation:
        image = image.rotate(rotation, expand=True)
    if max(image.size) < 1800:
        scale = min(2.5, 1800 / max(image.size))
        image = image.resize((round(image.width * scale), round(image.height * scale)),
                             Image.Resampling.LANCZOS)
    image.thumbnail((2600, 2600), Image.Resampling.LANCZOS)
    image = ImageOps.autocontrast(image, cutoff=.3)
    image = image.filter(ImageFilter.UnsharpMask(radius=1, percent=100, threshold=3))
    stream = BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue(), image.width, image.height


async def recognize(engine, png):
    binary, languages = engine
    output = await _tesseract(binary, "stdin", "stdout", "-l", languages, "--oem", "1",
                              "--psm", "11", "tsv", stdin=png)
    return [Word(row["text"].strip(), float(row["conf"]),
                 *(int(row[key]) for key in ("left", "top", "width", "height")))
            for row in csv.DictReader(StringIO(output), delimiter="\t", quoting=csv.QUOTE_NONE)
            if row.get("level") == "5" and (row.get("text") or "").strip()]


def _lines(words):
    groups = []
    for word in sorted(words, key=lambda w: (w.middle, w.left)):
        for group in reversed(groups):
            center = sum(w.middle for w in group) / len(group)
            if abs(word.middle - center) < max(word.height, *(w.height for w in group)) * .55:
                group.append(word)
                break
        else:
            groups.append([word])
    for group in groups:
        group.sort(key=lambda w: w.left)
        yield " ".join(w.text if w.confidence >= SURE else "?" for w in group), group


def _clean(field, value):
    """Shakli to'g'ri qiymat yoki None. Belgilar taxmin qilib almashtirilmaydi."""
    if field == "birth_place":
        return " ".join(value.split())[:100] or None
    if field in ("birth_date", "license_expiry"):
        try:
            datetime.strptime(value, "%d.%m.%Y")
        except ValueError:
            return None
    if field in ("license_number", "vehicle_registration"):
        value = re.sub(r"\s", "", value).upper().translate(LATIN)
        if re.fullmatch(PLATE, value):  # davlat raqami hujjat raqami emas
            return None
    return value


def parse(words, source, width, height):
    found = {field: set() for field in SOURCES[source]}

    def add(field, value):
        value = _clean(field, value)
        if value and field in found:
            found[field].add(value)

    for text, group in _lines(words):
        for match in re.finditer(r"(?<![0-9])([0-9]{14})(?![0-9])", text):
            add("pinfl", match[1])
        if source == "license_front":
            if birth := re.search(r"(?:^|\s)3[.)]?\s+(.+?)\s+" + DATE, text):
                if "?" not in birth[1] and not re.search(r"\b[48][a-d]?[.)]", birth[1]):
                    add("birth_place", birth[1])
                add("birth_date", ".".join(birth.groups()[1:]))
            if expiry := re.search(r"[4AА]\s*[bвб][.)]?\s*" + DATE, text, re.I):
                add("license_expiry", ".".join(expiry.groups()))
            if serial := re.search(r"(?:^|\s)5[.)]?\s+" + SERIAL, text):
                add("license_number", serial[1])
        elif source == "passport_front":
            if birth := re.search(r"(?:DATE OF BIRTH|TUG.ILGAN SAN[AI]|ДАТА РОЖДЕНИЯ)\s*[:.]?\s*"
                                  + DATE, text, re.I):
                add("birth_date", ".".join(birth.groups()))
        elif not re.search(r"(?:\b14[.)]|DVIGATEL|ENGINE|VIN|SHASSI|KUZOV)", text, re.I):
            # Texpasport raqami o'ng yuqorida turadi
            for word in group:
                if (word.confidence >= SURE and word.left >= width * .45
                        and word.top <= height * .75):
                    if serial := re.fullmatch(SERIAL, word.text.upper()):
                        add("vehicle_registration", serial[1])
    return found


async def _read_photo(bot, source, file_id, engine):
    file = await bot.get_file(file_id)
    if (file.file_size or 0) > MAX_BYTES:
        raise ValueError("fayl juda katta")
    raw = bytes(await file.download_as_bytearray())
    if len(raw) > MAX_BYTES:
        raise ValueError("fayl juda katta")
    found = {field: set() for field in SOURCES[source]}
    opened = False
    for rotation in (0, 90, 270):  # yonboshlab olingan rasm ham bo'ladi
        png, width, height = await asyncio.to_thread(prepare, raw, rotation)
        try:
            words = await recognize(engine, png)
        except (asyncio.TimeoutError, RuntimeError) as error:
            log.warning("%s o'qilmadi, burchak %s: %s", source, rotation, type(error).__name__)
            continue
        opened = True
        for field, items in parse(words, source, width, height).items():
            found[field] |= items
        if all(found.values()):
            break
    if not opened:
        raise RuntimeError("tesseract javob bermadi")
    return found


async def read_documents(bot, data, engine):
    """Arizadagi hujjatlarni o'qiydi. Bitta rasmning xatosi qolganlarini to'xtatmaydi."""
    values, failed = {field: set() for field in FIELDS}, []
    gate = asyncio.Semaphore(2)  # to'rt rasm birdan ochilsa, protsessor yetmay vaqt tugaydi

    async def read(source):
        async with gate:
            return await _read_photo(bot, source, data[source], engine)

    async with _one_application:
        tasks = {source: asyncio.create_task(read(source))
                 for source in SOURCES if data.get(source)}
        if not tasks:
            return Reading(values, failed)
        try:
            await asyncio.wait(tasks.values(), timeout=TOTAL_SECONDS)
        finally:
            for task in tasks.values():
                task.cancel()
            results = await asyncio.gather(*tasks.values(), return_exceptions=True)
    for source, result in zip(tasks, results):
        if isinstance(result, BaseException):
            log.warning("%s o'qilmadi: %s", source, type(result).__name__)
            failed.append(source)
            continue
        for field, items in result.items():
            values[field] |= items
    return Reading(values, failed)


def fields_for(data):
    """Shu arizadagi rasmlardan kutiladigan maydonlar."""
    wanted = {field for source, fields in SOURCES.items() if data.get(source) for field in fields}
    return tuple(field for field in FIELDS if field in wanted)


def card(app_id, reading, fields):
    lines = [f"📄 №{app_id}: rasmdan o'qildi, rasm bilan solishtirib tekshiring"]
    for field in fields:
        items = reading.values.get(field) or ()
        if len(items) == 1:
            value = next(iter(items))
        elif items:
            value = "⚠️ har xil o'qildi, rasmdan qarang"
        else:
            value = "o'qilmadi, rasmdan qarang"
        lines.append(f"{FIELDS[field]}: {value}")
    return "\n".join(lines)
