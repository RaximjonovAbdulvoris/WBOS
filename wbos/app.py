"""Bitta park uchun Telegram qismi: akkaunt suhbati, bot arizasi, operator guruhi."""
import asyncio
import json
import logging
from collections import defaultdict

from telegram import (InlineKeyboardButton as Button, InlineKeyboardMarkup as Markup,
                      InputMediaPhoto, Update)
from telegram.error import TelegramError
from telegram.ext import (Application, BusinessConnectionHandler, CallbackQueryHandler,
                          CommandHandler, MessageHandler, filters)

from . import form, ocr
from .brain import KINDS, Result

log = logging.getLogger(__name__)
WAIT = 6        # haydovchi bir gapni bir necha xabarga bo'lib yozadi, shuncha soniya kutamiz
ALBUM_WAIT = 2


def _media(message):
    if message.photo:
        return "photo", message.photo[-1].file_id
    for kind in ("voice", "video_note", "video", "document"):
        item = getattr(message, kind)
        if item:
            return kind, item.file_id
    return None, None


MEDIA_NAMES = {"photo": "[rasm]", "voice": "[ovozli xabar]", "video_note": "[video xabar]",
               "video": "[video]", "document": "[fayl]"}


class ParkApp:
    def __init__(self, park, db, brain, wait=WAIT, album_wait=ALBUM_WAIT,
                 reader=None):
        self.park, self.db, self.brain = park, db, brain
        self.wait, self.album_wait = wait, album_wait
        self.reader = reader  # hujjat o'qish: async (bot, data) -> ocr.Reading. None bo'lsa o'chiq
        self.locks = defaultdict(asyncio.Lock)
        self.timers = {}
        self.bot = None
        self.panel = None  # veb-panel, yoqilgan bo'lsa
        self.connected = {}  # connection_id -> shu park akkauntimi

    def build(self):
        app = Application.builder().token(self.park.token).build()
        app.add_handler(BusinessConnectionHandler(self.on_connection))
        app.add_handler(MessageHandler(filters.UpdateType.BUSINESS_MESSAGE, self.on_account))
        private = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE
        app.add_handler(CommandHandler("start", self.on_start, private))
        app.add_handler(CommandHandler("id", self.on_id, filters.UpdateType.MESSAGE))
        group = filters.Chat(self.park.group_id) & filters.UpdateType.MESSAGE
        app.add_handler(CommandHandler("panel", self.on_panel, filters.UpdateType.MESSAGE))
        app.add_handler(CommandHandler("hisobot", self.on_report, group))
        app.add_handler(MessageHandler(private & ~filters.COMMAND, self.on_bot_message))
        app.add_handler(CallbackQueryHandler(self.on_button))
        app.add_error_handler(self.on_error)
        self.bot = app.bot
        return app

    async def on_error(self, update, context):
        log.error("%s: %s", self.park.slug, type(context.error).__name__, exc_info=context.error)

    # ---------- kutish ----------
    def later(self, key, seconds, make):
        old = self.timers.pop(key, None)
        if old:
            old.cancel()

        async def run():
            await asyncio.sleep(seconds)
            # Ish boshlangach yangi xabar uni to'xtatmaydi, navbatga turadi
            if self.timers.get(key) is task:
                del self.timers[key]
            try:
                await make()
            except Exception:
                log.exception("%s: ish bajarilmadi", self.park.slug)

        task = asyncio.create_task(run())
        self.timers[key] = task
        return task

    def cancel(self, key):
        task = self.timers.pop(key, None)
        if task:
            task.cancel()

    def resume(self):
        """Bot o'chib qolganida javobsiz qolgan suhbatlar."""
        for chat_id in self.db.waiting_chats(self.park.slug):
            self.later(("talk", chat_id), self.wait, lambda c=chat_id: self.talk(c))

    # ---------- akkaunt ----------
    async def on_connection(self, update: Update, context):
        link = update.business_connection
        mine = link.user.id == self.park.account_id
        self.connected[link.id] = mine and link.is_enabled
        if not mine:
            log.warning("%s: begona akkaunt ulandi: %s", self.park.slug, link.user.id)
            return
        can_reply = bool(link.rights and link.rights.can_reply)
        if not link.is_enabled:
            text = "⚠️ Taxopark akkaunti botdan uzildi. AI ishlamayapti."
        elif not can_reply:
            text = "⚠️ Akkaunt ulandi, lekin javob yozish ruxsati berilmagan. Chat Automation ichida yoqing."
        else:
            text = f"✅ Taxopark akkaunti ulandi. Rejim: {self.park.mode}"
        await self.to_group(text)

    async def is_ours(self, connection_id):
        """Botni istagan odam o'z akkauntiga ulay oladi. Faqat park akkauntiga xizmat qilamiz."""
        if connection_id not in self.connected:
            link = await self.bot.get_business_connection(connection_id)
            self.connected[connection_id] = (link.is_enabled
                                             and link.user.id == self.park.account_id)
        return self.connected[connection_id]

    async def on_account(self, update: Update, context):
        message, slug = update.business_message, self.park.slug
        if not await self.is_ours(message.business_connection_id):
            return
        if message.sender_business_bot:  # botning o'z xabari
            return
        chat = message.chat
        self.db.touch_chat(slug, chat.id, message.business_connection_id,
                           chat.full_name or str(chat.id))
        media, file_id = _media(message)
        text = " ".join(x for x in (MEDIA_NAMES.get(media), message.text or message.caption) if x)
        text = text or "[boshqa xabar]"

        if message.from_user and message.from_user.id == self.park.account_id:
            self.cancel(("talk", chat.id))
            self.db.handled(slug, chat.id)
            self.db.drop_suggestions(slug, chat.id)
            self.db.add_message(slug, chat.id, "operator", text)
            self.db.pause(slug, chat.id, self.park.pause_hours)
            return
        if self.db.paused(slug, chat.id):
            self.db.add_message(slug, chat.id, "driver", text, media, file_id)
            return
        if media == "photo" and await self.photo_for_form(chat.id, file_id, "account"):
            self.db.add_message(slug, chat.id, "driver", text, media, file_id)
            return
        self.db.add_message(slug, chat.id, "driver", text, media, file_id, handled=False)
        self.later(("talk", chat.id), self.wait, lambda: self.talk(chat.id))

    async def talk(self, chat_id):
        slug = self.park.slug
        async with self.locks[chat_id]:
            waiting = self.db.unhandled(slug, chat_id)
            if not waiting or self.db.paused(slug, chat_id):
                return
            last_id = waiting[-1]["id"]
            history = [m for m in self.db.history(slug, chat_id) if m["id"] <= last_id]
            media = [m for m in waiting if m["file_id"]]
            if all(m["media"] in ("voice", "video_note") for m in waiting):
                result = Result("other", "Ovozli xabar yubordi, tinglab ko'ring")
            else:
                result = await self.brain.decide(self.park, history, self.state(chat_id))
            if self.db.paused(slug, chat_id):  # AI o'ylaguncha operator yozib bo'ldi
                return
            self.db.handled(slug, chat_id, last_id)
            if result.request or media:
                await self.open_card(chat_id, result, media)
            if not result.reply:
                return
            if result.fixed or self.park.mode == "avto":
                if not await self.say(chat_id, result.reply, result.form):
                    await self.to_group(f"⚠️ {self.who(chat_id)}: javob yuborilmadi.\n\n{result.reply}")
            else:
                await self.suggest(chat_id, result)

    def state(self, chat_id):
        app = self.db.filling(self.park.slug, chat_id)
        step = app and form.next_step(app)
        return (f"HOLAT: {form.TITLES[app['kind']]} to'ldirilmoqda, {step[2]}/{step[3]}, "
                f"keyingisi: {step[1]}\n" if step else "")

    async def say(self, chat_id, text, form_kind=None, role="ai"):
        """Haydovchiga park akkauntidan yozadi."""
        chat = self.db.chat(self.park.slug, chat_id)
        if not chat or not chat["connection_id"]:
            return False
        markup = None
        if form_kind:
            markup = Markup([[Button("📝 Ariza to'ldirish",
                                     url=f"https://t.me/{self.bot.username}?start={form_kind}")]])
        try:
            await self.bot.send_message(chat_id, text, reply_markup=markup,
                                        business_connection_id=chat["connection_id"])
        except TelegramError as error:
            log.warning("%s: akkauntdan yuborilmadi: %s", self.park.slug, error)
            return False
        self.db.add_message(self.park.slug, chat_id, role, text)
        return True

    # ---------- operator guruhi ----------
    def who(self, chat_id):
        chat = self.db.chat(self.park.slug, chat_id)
        return (chat and chat["name"]) or str(chat_id)

    async def to_group(self, text, markup=None):
        try:
            return await self.bot.send_message(self.park.group_id, text, reply_markup=markup)
        except TelegramError as error:
            log.error("%s: operator guruhiga yuborilmadi: %s", self.park.slug, error)

    def card_text(self, row, note=""):
        head = "🚨" if row["kind"] in ("leave", "blocked") else "📌"
        lines = [f"{head} {KINDS[row['kind']]} · №{row['id']}", f"👤 {self.who(row['chat_id'])}",
                 "", row["summary"]]
        return "\n".join(lines + (["", f"ℹ️ {note}"] if note else []))

    async def open_card(self, chat_id, result, media):
        row, new = self.db.open_request(self.park.slug, chat_id, result.kind, result.summary)
        markup = Markup([[Button("✅ Bajarildi", callback_data=f"r:done:{row['id']}"),
                          Button("❌ Rad etildi", callback_data=f"r:no:{row['id']}")],
                         [Button("🤝 O'zim yozaman", callback_data=f"r:mine:{row['id']}"),
                          Button("🤖 AI davom etsin", callback_data=f"r:ai:{row['id']}")]])
        text = self.card_text(row, result.note)
        updated = False
        if not new and row["card_id"]:
            try:
                await self.bot.edit_message_text(text, self.park.group_id, row["card_id"],
                                                 reply_markup=markup)
                updated = True
            except TelegramError as error:
                updated = "not modified" in str(error).lower()
        if not updated:
            sent = await self.to_group(text, markup)
            if sent:
                self.db.set_card(row["id"], sent.message_id)
        for item in media:
            send = getattr(self.bot, f"send_{item['media']}")
            try:
                await send(self.park.group_id, item["file_id"])
            except TelegramError as error:
                log.warning("%s: fayl uzatilmadi: %s", self.park.slug, error)
                await self.to_group(f"⚠️ №{row['id']}: fayl uzatilmadi, akkauntdan ko'ring.")

    async def suggest(self, chat_id, result):
        sid = self.db.add_suggestion(self.park.slug, chat_id, result.reply, result.form)
        button = "\n[+ Ariza to'ldirish tugmasi]" if result.form else ""
        await self.to_group(
            f"💬 {self.who(chat_id)}\n{result.summary}\n\n🤖 AI taklifi:\n{result.reply}{button}",
            Markup([[Button("✅ Yuborish", callback_data=f"s:send:{sid}"),
                     Button("🤝 O'zim yozaman", callback_data=f"s:mine:{sid}")]]))

    async def on_button(self, update: Update, context):
        query = update.callback_query
        if not query.message or query.message.chat.id != self.park.group_id:
            return await query.answer()
        try:
            group, action, number = query.data.split(":")
            number = int(number)
            handler = {"r": self.request_button, "s": self.suggestion_button,
                       "a": self.application_button}[group]
        except (ValueError, KeyError):
            return await query.answer()
        note = await handler(query, action, number, query.from_user.full_name)
        await query.answer(note)

    async def finish(self, query, line):
        """Tugmalarni olib, kim nima qilganini kartaga yozadi."""
        try:
            await query.edit_message_text(f"{query.message.text}\n\n{line}")
        except TelegramError as error:
            log.info("karta o'zgarmadi: %s", error)

    async def request_button(self, query, action, rid, who):
        slug = self.park.slug
        row = self.db.request(slug, rid)
        if not row:
            return "Topilmadi"
        if action == "mine":
            self.db.pause(slug, row["chat_id"], self.park.pause_hours)
            return "AI bu suhbatda jim turadi. Akkauntdan yozavering."
        if action == "ai":
            self.db.pause(slug, row["chat_id"], 0)
            return "AI bu suhbatda yana ishlaydi"
        note, line = await self.settle_request(row, action, who)
        if line:
            await self.finish(query, line)
        return note

    async def settle_request(self, row, action, who):
        """So'rovni yopadi: (operatorga izoh, karta qatori yoki None)."""
        status = {"done": "done", "no": "rejected"}[action]
        if not self.db.close_request(self.park.slug, row["id"], status, who):
            return "Bu so'rov allaqachon yopilgan", None
        text = {"done": f"{KINDS[row['kind']]} bo'yicha so'rovingiz bajarildi.",
                "no": f"{KINDS[row['kind']]} bo'yicha so'rovingiz bajarilmadi. Sababini operator yozadi."}
        if row["kind"] in ("bonus", "withdraw", "add_car"):
            told = await self.tell(row["chat_id"], text[action])
        else:
            told = None
        suffix = {True: " Haydovchiga aytildi.", False: " ⚠️ Haydovchiga yetmadi, o'zingiz yozing.",
                  None: ""}[told]
        return "Yopildi", f"{'✅ Bajarildi' if action == 'done' else '❌ Rad etildi'}: {who}.{suffix}"

    async def suggestion_button(self, query, action, sid, who):
        slug = self.park.slug
        row = self.db.take_suggestion(slug, sid)
        if not row:
            return "Bu taklif eskirgan yoki yuborilgan"
        if action == "mine":
            self.db.pause(slug, row["chat_id"], self.park.pause_hours)
            await self.finish(query, f"🤝 {who} o'zi yozadi")
            return "AI bu suhbatda jim turadi"
        if await self.say(row["chat_id"], row["text"], row["form"]):
            await self.finish(query, f"✅ Yuborildi: {who}")
            return "Yuborildi"
        await self.finish(query, "⚠️ Yuborilmadi. Akkauntdan o'zingiz yozing.")
        return "Yuborilmadi"

    async def tell(self, chat_id, text):
        """Avval akkauntdan, bo'lmasa (24 soat o'tgan) botdan yozadi."""
        if await self.say(chat_id, text):
            return True
        try:
            await self.bot.send_message(chat_id, text)
            return True
        except TelegramError:
            return False

    # ---------- bot: ariza ----------
    async def on_start(self, update: Update, context):
        if self.panel and context.args == ["panel"]:
            return await self.on_panel(update, context)
        kind = context.args[0] if context.args and context.args[0] in form.STEPS else "ariza"
        user = update.effective_user
        if not self.db.chat(self.park.slug, user.id):
            self.db.touch_chat(self.park.slug, user.id, None, user.full_name)
        app = self.db.start_application(self.park.slug, user.id, kind)
        if not form.next_step(app):  # to'lgan, lekin guruhga yetmagan
            await self.form_step(user.id, "bot")
            return
        intro = ""
        if app["data"] == "{}":
            intro = (f"{self.park.name}. {form.TITLES[kind]}.\n\n"
                     "Hujjatlarning o'zini rasmga oling, skrinshot bo'lmaydi. Ma'lumotlaringizni "
                     "park operatorlari ko'radi. Davom etsangiz, shunga rozi bo'lasiz.\n\n")
        await update.message.reply_text(intro + form.prompt(app))

    async def on_bot_message(self, update: Update, context):
        message, chat_id = update.message, update.effective_user.id
        app = self.db.filling(self.park.slug, chat_id)
        if not app:
            await message.reply_text("Yangi ariza uchun /start bosing. Savolingiz bo'lsa, "
                                     "taxopark akkauntiga yozing.")
            return
        if not form.next_step(app):
            await self.form_step(chat_id, "bot")
            return
        key = form.next_step(app)[0]
        if message.photo and key not in form.TEXT_STEPS:
            await self.photo_for_form(chat_id, message.photo[-1].file_id, "bot")
        elif message.text and key in form.TEXT_STEPS:
            clean = form.clean_phone if key == "phone" else form.clean_plate
            value = clean(message.text)
            if not value:
                await message.reply_text("Raqam noto'g'ri yozilgan.\n" + form.prompt(app))
                return
            self.db.save_field(app["id"], key, value)
            await self.form_step(chat_id, "bot")
        else:
            await message.reply_text(form.prompt(app))

    async def photo_for_form(self, chat_id, file_id, where):
        """Rasmni ochiq arizaga qo'shadi. Ariza yo'q bo'lsa False."""
        app = self.db.filling(self.park.slug, chat_id)
        step = app and form.next_step(app)
        if not step or step[0] in form.TEXT_STEPS:
            return False
        self.db.save_field(app["id"], step[0], file_id)
        # Albom bo'lib kelsa, har rasmga alohida javob yozmaymiz
        self.later(("form", chat_id), self.album_wait, lambda: self.form_step(chat_id, where))
        return True

    async def form_step(self, chat_id, where):
        app = self.db.filling(self.park.slug, chat_id)
        if not app:
            return
        if form.next_step(app):
            text = "Qabul qildim. " + form.prompt(app)
            if where == "account" and form.next_step(app)[0] in form.TEXT_STEPS:
                await self.say(chat_id, "Rasmlar yetarli. Raqamni botda yozing.", app["kind"])
                return
        else:
            if not await self.send_application(app):
                text = "Ariza operatorga yetmadi. Birozdan keyin /start bosing."
            else:
                text = "Ariza to'liq, operatorga yuborildi. Natijasini shu yerga yozamiz."
        if where == "account":
            await self.say(chat_id, text)
        else:
            await self.bot.send_message(chat_id, text)

    def application_buttons(self, app_id):
        return Markup([[Button("✅ Tayyor", callback_data=f"a:ready:{app_id}"),
                        Button("🟡 Jarayonda", callback_data=f"a:work:{app_id}")],
                       [Button("📷 Chala rasm", callback_data=f"a:bad:{app_id}")]])

    async def send_application(self, app):
        data, pictures = json.loads(app["data"]), form.photos(app)
        try:
            for i in range(0, len(pictures), 10):  # Telegram albomi 2-10 rasm
                part = [InputMediaPhoto(f, caption=label) for label, f in pictures[i:i + 10]]
                if len(part) == 1:
                    await self.bot.send_photo(self.park.group_id, part[0].media,
                                              caption=part[0].caption)
                else:
                    await self.bot.send_media_group(self.park.group_id, part)
            lines = [f"📝 {form.TITLES[app['kind']]} · №{app['id']}", f"👤 {self.who(app['chat_id'])}"]
            if "phone" in data:
                lines.append(f"📞 +{data['phone']}")
            lines.append(f"🚘 {data['plate']}")
            card = await self.bot.send_message(self.park.group_id, "\n".join(lines),
                                               reply_markup=self.application_buttons(app["id"]))
            self.db.set_application_card(app["id"], card.message_id)
        except TelegramError as error:
            log.error("%s: ariza guruhga yetmadi: %s", self.park.slug, error)
            return False
        self.db.move_application(self.park.slug, app["id"], ["filling"], "sent")
        if self.reader and ocr.fields_for(data):  # ariza kutib turmaydi, natija keyin keladi
            self.later(("ocr", app["id"]), 0, lambda: self.read_application(app["id"], data))
        return True

    async def read_application(self, app_id, data):
        """O'qilgan raqamlar guruhga va ariza yopilguncha kartaga yoziladi."""
        try:
            reading = await self.reader(self.bot, data)
        except Exception as error:
            log.error("%s: hujjat o'qilmadi: %s", self.park.slug, type(error).__name__)
            await self.to_group(f"📄 №{app_id}: hujjatlar avtomatik o'qilmadi, rasmdan qarang.")
            return
        found = {key: items for key, items in reading.values.items() if items}
        for by, values in (("rasm", {k: next(iter(v)) for k, v in found.items() if len(v) == 1}),
                           ("farq", {k: "" for k, v in found.items() if len(v) > 1})):
            self.db.save_fields(self.park.slug, app_id, values, by)
        await self.to_group(ocr.card(app_id, reading, ocr.fields_for(data)))

    async def application_button(self, query, action, app_id, who):
        slug = self.park.slug
        app = self.db.application(slug, app_id)
        if not app:
            return "Topilmadi"
        note, line = await self.settle_application(app, action, who)
        if action == "work" and line:
            try:
                await query.edit_message_text(f"{query.message.text}\n\n{line}",
                                              reply_markup=self.application_buttons(app_id))
            except TelegramError as error:
                log.info("karta o'zgarmadi: %s", error)
        elif line:
            await self.finish(query, line)
        return note

    async def settle_application(self, app, action, who):
        """Arizani oladi yoki yopadi: (operatorga izoh, karta qatori yoki None)."""
        slug = self.park.slug
        if action == "work":
            if not self.db.move_application(slug, app["id"], ["sent"], "working", who):
                return "Allaqachon olingan yoki yopilgan", None
            return "Sizga biriktirildi", f"🟡 Jarayonda: {who}"
        status = {"ready": "ready", "bad": "bad_photos"}[action]
        if not self.db.close_application(slug, app["id"], status, who):
            return "Bu ariza allaqachon yopilgan", None
        text = ("Arizangiz tayyor. Savolingiz bo'lsa, taxopark akkauntiga yozing."
                if action == "ready" else
                "Rasmlar chala yoki xira chiqibdi. /start bosib, arizani qaytadan to'ldiring.")
        try:
            await self.bot.send_message(app["chat_id"], text)
            told = " Haydovchiga aytildi."
        except TelegramError:
            told = " ⚠️ Haydovchiga yetmadi, o'zingiz yozing."
        return "Yopildi", ("✅ Tayyor: " if action == "ready" else "📷 Chala rasm: ") + who + "." + told

    # ---------- panel ----------
    async def on_panel(self, update: Update, context):
        """Havola faqat shaxsiy suhbatda va faqat operatorlar guruhi a'zosiga beriladi."""
        if not self.panel:
            return
        message, user = update.effective_message, update.effective_user
        if message.chat.type != "private":
            await message.reply_text("Panel havolasi shaxsiy suhbatda beriladi:", reply_markup=Markup(
                [[Button("Panelga kirish", url=f"https://t.me/{self.bot.username}?start=panel")]]))
            return
        parks = self.panel.owned_by(user.id)
        if not parks:
            try:
                member = await self.is_member(self.park.group_id, user.id)
                allowed = member.status in ("creator", "administrator", "member")
            except TelegramError as error:
                log.warning("%s: guruh a'zoligi tekshirilmadi: %s", self.park.slug, error)
                allowed = False
            if not allowed:
                await message.reply_text("Panel faqat operatorlar guruhi a'zolari uchun. A'zo bo'lsangiz, "
                                         "botni guruhda administrator qiling va qayta urining.")
                return
            parks = [self.park.slug]
        link = self.panel.invite(parks, user.full_name)
        await message.reply_text("Havola 10 daqiqa ishlaydi va bir marta ochiladi. Hech kimga bermang.",
                                 reply_markup=Markup([[Button("Panelni ochish", url=link)]]))

    async def is_member(self, group_id, user_id):
        return await self.bot.get_chat_member(group_id, user_id)

    async def download(self, file_id):
        return bytes(await (await self.bot.get_file(file_id)).download_as_bytearray())

    async def close_card(self, card_id, line):
        """Paneldan yopilganda guruhdagi tugmalarni olib, natijani guruhga yozadi."""
        if card_id:
            try:
                await self.bot.edit_message_reply_markup(self.park.group_id, card_id)
            except TelegramError as error:
                log.info("karta o'zgarmadi: %s", error)
        await self.to_group(line)

    async def operator_reply(self, chat_id, text):
        """Paneldan yozilgan javob: xuddi operator akkauntdan yozgandek, AI jim turadi."""
        self.cancel(("talk", chat_id))
        if not await self.say(chat_id, text, role="operator"):
            return False
        self.db.handled(self.park.slug, chat_id)
        self.db.drop_suggestions(self.park.slug, chat_id)
        self.db.pause(self.park.slug, chat_id, self.park.pause_hours)
        return True

    # ---------- buyruqlar ----------
    async def on_id(self, update: Update, context):
        await update.effective_message.reply_text(
            f"Bu suhbat ID: {update.effective_chat.id}\nSizning ID: {update.effective_user.id}")

    async def on_report(self, update: Update, context):
        r = self.db.report(self.park.slug)
        lines = ["📊 Oxirgi 7 kun", f"Yozgan haydovchilar: {r['drivers']}",
                 f"AI matnidan yuborilgan javoblar: {r['roles'].get('ai', 0)}",
                 f"Operator o'zi yozgan: {r['roles'].get('operator', 0)}",
                 f"To'liq arizalar: {r['applications']}", ""]
        lines += [f"{KINDS[x['kind']]}: {x['n']} (ochiq {x['waiting']})" for x in r["requests"]]
        lines += ["", f"AI shu oy: {r['calls']} / {self.park.monthly_limit}"]
        await update.message.reply_text("\n".join(lines))
