# WBOS: taxopark yordamchisi

Haydovchi taxopark akkauntiga yozadi, AI o'sha akkauntdan javob beradi. Hujjat kerak bo'lsa,
AI bot tugmasini yuboradi va bot arizani yig'adi. Operatorlar hammasini guruhda ko'radi.

## Nima ishlaydi

- **Akkaunt:** AI savolni aniqlaydi. Javob faqat `parks/*.toml` dagi tasdiqlangan matnga suyanadi.
  Unda yo'q raqam yoki va'da chiqsa, javob yuborilmaydi va operatorga o'tadi.
- **"Shotimni 0 qiling" va akkaunt bloki:** darrov operatorga boradi, haydovchiga tayyor matn yoziladi.
- **Operator yozsa,** AI shu suhbatda 12 soat jim turadi (`pauza_soat`).
- **Bot:** ulanish (13 qadam) va moshina qo'shish (7 qadam) arizasi. Rasm akkauntga tashlansa ham qo'shiladi.
- **Guruh:** Yuborish, Bajarildi, Rad etildi, Tayyor, Jarayonda, Chala rasm. `/hisobot` 7 kunlik raqamlar.
- **Ko'p park:** har parkka bitta `parks/*.toml`, hammasi bitta jarayon va bitta bazada.

Telefon, karta va hujjat raqamlari AI ga yuborishdan oldin yashiriladi. Rasmlar AI ga umuman yuborilmaydi.

## Hali yo'q

Hujjatni o'qish (OCR), ovozni matnga aylantirish (hozir operatorga uzatiladi), veb-panel, WB API,
chala arizani eslatish.

## Ishga tushirish

Python 3.11 yoki yangiroq kerak.

1. @BotFather da yangi **test** bot oching va unga **Secretary Mode** ni yoqing.
2. Operatorlar guruhini ochib, botni qo'shing.
3. O'rnatish:
   ```
   python3 -m venv venv && venv/bin/pip install -r requirements.txt
   cp .env.example .env
   cp parks/namuna.toml parks/meniki.toml
   ```
4. `.env` ga bot tokeni va `ANTHROPIC_API_KEY` ni yozing (<https://platform.claude.com>).
5. `parks/meniki.toml` ni to'ldiring: `akkaunt_id`, `operator_guruh`, javoblar, `faol = true`.
   ID ni bilish uchun botga yoki guruhda `/id` yozing. Buning uchun bot ishlab turishi kerak,
   shuning uchun birinchi safar ikkala ID ga vaqtincha `1` yozib ishga tushiring.
6. `set -a; . ./.env; set +a; venv/bin/python -m wbos.main`
7. Taxopark akkauntida: Settings, Chat Automation, bot nomini kiriting, javob yozishga ruxsat bering.
   Guruhga "Taxopark akkaunti ulandi" degan xabar kelishi kerak.

Doimiy ishlashi uchun `deploy/wbos.service` (systemd) bor.

`rejim = "taklif"` bilan boshlang: AI javobni avval operatorga ko'rsatadi. Yaxshi ishlasa `"avto"` qiling.

## Test

```
venv/bin/pip install -r requirements-dev.txt && venv/bin/python -m pytest -q
```

Kalitlarni GitHub'ga yoki chatga yozmang.
