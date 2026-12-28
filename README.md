# WBOS: taxopark yordamchisi

Haydovchi taxopark akkauntiga yozadi, AI o'sha akkauntdan javob beradi. Hujjat kerak bo'lsa,
AI bot tugmasini yuboradi va bot arizani yig'adi. Operatorlar hammasini guruhda ko'radi.

## Nima ishlaydi

- **Akkaunt:** AI savolni aniqlaydi. Javob faqat `parks/*.toml` dagi tasdiqlangan matnga suyanadi.
  Unda yo'q raqam yoki va'da chiqsa, javob yuborilmaydi va operatorga o'tadi.
- **"Shotimni 0 qiling" va akkaunt bloki:** darrov operatorga boradi, haydovchiga tayyor matn yoziladi.
- **Operator yozsa,** AI shu suhbatda 12 soat jim turadi (`pauza_soat`).
- **Bot:** ulanish (13 qadam) va moshina qo'shish (7 qadam) arizasi. Rasm akkauntga tashlansa ham qo'shiladi.
- **Hujjat o'qish:** ariza guruhga tushgach, pasport, prava va texpasport raqamlari alohida xabarda keladi:
  JShShIR, tug'ilgan sana va joy, prava raqami va muddati, texpasport raqami. Rasm faqat serverdagi `tesseract` da
  o'qiladi, tashqariga chiqmaydi, raqamlar bazaga yozilmaydi. Shubhali joy bo'sh qoladi, operator rasm bilan solishtiradi.
  Haqiqiy hujjatlarda aniqligi hali o'lchanmagan.
- **Guruh:** Yuborish, Bajarildi, Rad etildi, Tayyor, Jarayonda, Chala rasm. `/hisobot` 7 kunlik raqamlar.
- **Ko'p park:** har parkka bitta `parks/*.toml`, hammasi bitta jarayon va bitta bazada.

Telefon, karta va hujjat raqamlari AI ga yuborishdan oldin yashiriladi. Rasmlar AI ga umuman yuborilmaydi.

## Hali yo'q

Hujjatdan ism-familiyani o'qish, ovozni matnga aylantirish (hozir operatorga uzatiladi), veb-panel, WB API,
chala arizani eslatish.

## Ishga tushirish

Oldin: @BotFather da **test** bot oching, **Secretary Mode** ni yoqing, operatorlar guruhini ochib botni qo'shing.
AI `gpt-6.2-sol` modeli, Experiential shlyuzi orqali. Kalit Experiential saytida, Settings, API Keys bo'limida olinadi. U bo'lmasa ham o'rnatish mumkin, faqat AI ishlamaydi.

Serverda (Ubuntu 22.04 yoki Debian 12 va yangirog'i):

```
sudo apt-get update && sudo apt-get install -y git
sudo git clone https://github.com/RaximjonovAbdulvoris/WBOS.git /opt/wbos
sudo bash /opt/wbos/deploy/install.sh
```

Yordamchi token va kalitni so'raydi, guruh va akkaunt ID sini o'zi topadi. Token va kalit faqat
serverdagi `/opt/wbos/.env` da qoladi. Serverdagi boshqa botlarga tegmaydi.

Oxirida taxopark akkauntida: Settings, Chat Automation, bot nomini kiriting, javob yozishga ruxsat bering.
Guruhga "Taxopark akkaunti ulandi" degan xabar keladi.

| Ish | Buyruq |
|---|---|
| Holati | `sudo systemctl status wbos` |
| Xatolarni ko'rish | `sudo journalctl -u wbos -n 50` |
| Yangilash | `sudo git -C /opt/wbos pull && sudo bash /opt/wbos/deploy/install.sh` |
| Qayta sozlash | `sudo bash /opt/wbos/deploy/install.sh --qayta` |
| Faqat AI kalitini almashtirish | `sudo bash /opt/wbos/deploy/install.sh --kalit` |
| To'xtatish | `sudo systemctl disable --now wbos` |

Javoblar `/opt/wbos/parks/park.toml` da. O'zgartirgach: `sudo systemctl restart wbos`.

`rejim = "taklif"` bilan boshlang: AI javobni avval operatorga ko'rsatadi. Yaxshi ishlasa `"avto"` qiling.

## Test

```
venv/bin/pip install -r requirements-dev.txt && venv/bin/python -m pytest -q
```

Kalitlarni GitHub'ga yoki chatga yozmang.
