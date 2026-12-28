"""Ariza qadamlari. Holat bazada turadi, shuning uchun bot o'chib yonsa ham davom etadi."""
import json
import re

_CARS = [("car_1", "Moshinaning old tomoni"), ("car_2", "Moshinaning orqa tomoni"),
         ("car_3", "Moshinaning chap tomoni"), ("car_4", "Moshinaning o'ng tomoni")]
_TECH = [("tech_front", "Texpasport, old tomoni"), ("tech_back", "Texpasport, orqa tomoni")]
PLATE, PHONE = ("plate", "Moshina davlat raqami"), ("phone", "Telefon raqami")

STEPS = {
    "ariza": [PHONE, ("passport_front", "Pasport, old tomoni"),
              ("license_front", "Prava, old tomoni"), ("license_back", "Prava, orqa tomoni"),
              *_TECH, ("selfie", "Selfi"), ("litsenziya", "Litsenziya"), *_CARS, PLATE],
    "moshina": [*_TECH, *_CARS, PLATE],
}
TITLES = {"ariza": "Ulanish arizasi", "moshina": "Moshina qo'shish"}
TEXT_STEPS = {"phone", "plate"}
PHOTO_STEPS = {key for steps in STEPS.values() for key, _ in steps} - TEXT_STEPS

# Operator kartasi: (kalit, nomi, qaysi rasmdan ko'riladi). WB formasi tartibi ma'lum bo'lgach
# faqat shu ro'yxat o'zgaradi.
_CAR_CARD = [("plate", "Davlat raqami", "car_1"), ("vehicle_registration", "Texpasport raqami", "tech_back"),
             ("car_model", "Moshina rusumi", "tech_front"), ("car_year", "Chiqarilgan yili", "tech_front"),
             ("car_color", "Rangi", "car_1")]
CARD = {
    "ariza": [("surname", "Familiya", "license_front"), ("given_name", "Ism", "license_front"),
              ("phone", "Telefon", None), ("pinfl", "JShShIR", "passport_front"),
              ("birth_date", "Tug'ilgan sana", "license_front"),
              ("birth_place", "Tug'ilgan joy", "license_front"),
              ("license_number", "Prava raqami", "license_front"),
              ("license_expiry", "Prava muddati", "license_front"), *_CAR_CARD],
    "moshina": _CAR_CARD,
}


def next_step(app):
    """(kalit, nomi, tartibi, jami) yoki hammasi to'lgan bo'lsa None."""
    data, steps = json.loads(app["data"]), STEPS[app["kind"]]
    for i, (key, label) in enumerate(steps, 1):
        if key not in data:
            return key, label, i, len(steps)
    return None


def prompt(app):
    key, label, i, total = next_step(app)
    if key == "phone":
        return f"{i}/{total}. Telefon raqamingizni yozing. Masalan: 90 123 45 67"
    if key == "plate":
        return f"{i}/{total}. Moshinangiz davlat raqamini yozing. Masalan: 01 A 123 BC"
    return f"{i}/{total}. {label}ni rasmga olib yuboring."


def clean_phone(text):
    digits = re.sub(r"\D", "", text or "")
    digits = "998" + digits if len(digits) == 9 else digits
    return digits if re.fullmatch(r"998\d{9}", digits) else None


def clean_plate(text):
    # Kirill harf bilan yozsa ham lotin ko'rinishiga keltiriladi
    table = str.maketrans("АВСЕНКМОРТХУ", "ABCEHKMOPTXY")
    plate = re.sub(r"[\s-]", "", (text or "").upper()).translate(table)
    return plate if re.fullmatch(r"\d{2}(?:[A-Z]\d{3}[A-Z]{2}|\d{3}[A-Z]{3})", plate) else None


def photos(app):
    data = json.loads(app["data"])
    return [(label, data[key]) for key, label in STEPS[app["kind"]]
            if key in data and key not in TEXT_STEPS]
