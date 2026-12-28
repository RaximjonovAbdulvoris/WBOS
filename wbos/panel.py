"""Operatorlar uchun veb-panel. Bot bilan bitta jarayonda, faqat 127.0.0.1 da tinglaydi.

Kirish: bot operatorga shaxsiy, bir martalik havola beradi. Parol yo'q. Har sahifa faqat
sessiyadagi parklarni ko'rsatadi.
"""
import hashlib
import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import jinja2
from aiohttp import web

from . import form
from .brain import KINDS
from .config import ConfigError

log = logging.getLogger(__name__)
HERE = Path(__file__).parent
INVITE_SECONDS, SESSION_SECONDS = 600, 12 * 3600
OPEN, CLOSED = ("sent", "working"), ("ready", "bad_photos")
STATUS = {"sent": "Yangi", "working": "Jarayonda", "ready": "Tayyor", "bad_photos": "Chala rasm",
          "open": "Ochiq", "done": "Bajarildi", "rejected": "Rad etildi"}
URGENT = ("leave", "blocked")
IMAGES = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG", "image/png"))
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; "
                               "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex",
}


def check_url(url):
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    local = parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")
    if not parts.hostname or parts.path or not (parts.scheme == "https" or local):
        raise ConfigError("WBOS_PANEL_URL https:// bilan boshlanishi kerak, masalan https://panel.example.uz")
    return url


@dataclass
class Session:
    parks: tuple
    who: str
    until: float
    flash: str = ""
    drafts: dict = field(default_factory=dict)


SESSION = web.RequestKey("session", object)


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _clock(at):
    return time.strftime("%d.%m %H:%M", time.gmtime(at + 5 * 3600))  # Toshkent


class Panel:
    def __init__(self, apps, db, url, owners=()):
        self.apps, self.db, self.url, self.owners = apps, db, url, set(owners)
        self.invites, self.sessions = {}, {}  # xotirada: bot qayta yonsa, qayta kiriladi
        self.now = time.time
        self.html = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"),
                                       autoescape=True, trim_blocks=True, lstrip_blocks=True,
                                       undefined=jinja2.StrictUndefined)
        self.html.filters.update(clock=_clock, ago=self.ago)
        self.html.globals.update(STATUS=STATUS, KINDS=KINDS, TITLES=form.TITLES, URGENT=URGENT)

    # ---------- kirish ----------
    def owned_by(self, user_id):
        return list(self.apps) if user_id in self.owners else []

    def invite(self, parks, who):
        self.invites = {k: v for k, v in self.invites.items() if v[2] > self.now()}
        token = secrets.token_urlsafe(32)
        self.invites[_hash(token)] = (tuple(parks), who, self.now() + INVITE_SECONDS)
        return f"{self.url}/kirish?k={token}"

    async def login_page(self, request):
        return self.page(request, "login.html", action=str(request.rel_url))

    async def login(self, request):
        invite = self.invites.pop(_hash(request.query.get("k", "")), None)
        if not invite or invite[2] < self.now():
            return self.page(request, "login.html", 410, action=None)
        self.sessions = {k: s for k, s in self.sessions.items() if s.until > self.now()}
        token = secrets.token_urlsafe(32)
        self.sessions[_hash(token)] = Session(invite[0], invite[1], self.now() + SESSION_SECONDS)
        answer = web.Response(status=303, headers={"Location": "/"})
        answer.set_cookie("wbos", token, httponly=True, samesite="Strict", max_age=SESSION_SECONDS,
                          secure=self.url.startswith("https://"))
        return answer

    async def logout(self, request):
        self.sessions.pop(_hash(request.cookies.get("wbos", "")), None)
        answer = web.Response(status=303, headers={"Location": "/"})
        answer.del_cookie("wbos")
        return answer

    @web.middleware
    async def guard(self, request, handler):
        if request.method == "POST" and request.headers.get("Origin") != self.url:
            raise web.HTTPForbidden(headers=HEADERS)  # tugmani boshqa sayt bosmoqchi
        session = self.sessions.get(_hash(request.cookies.get("wbos", "")))
        request[SESSION] = session if session and session.until > self.now() else None
        path = request.path
        if not request[SESSION] and path != "/kirish" and not path.startswith("/static/"):
            return self.page(request, "login.html", 401, action=None)
        try:
            answer = await handler(request)
        except web.HTTPNotFound:
            answer = self.page(request, "missing.html", 404)
        for key, value in HEADERS.items():
            answer.headers.setdefault(key, value)
        return answer

    # ---------- yordamchilar ----------
    def ago(self, at):
        minutes = max(0, int(self.now() - at)) // 60
        if minutes < 60:
            return f"{minutes} daqiqa"
        return f"{minutes // 60} soat" if minutes < 48 * 60 else f"{minutes // 1440} kun"

    def page(self, request, template, status=200, **data):
        session = request.get(SESSION)
        parks = [self.apps[p].park for p in session.parks if p in self.apps] if session else []
        flash = ""
        if session:
            flash, session.flash = session.flash, ""
        text = self.html.get_template(template).render(
            session=session, parks=parks, names={p.slug: p.name for p in parks},
            path=request.path, only=self.only(request) if session else "", flash=flash, **data)
        return web.Response(text=text, status=status, content_type="text/html", headers=HEADERS)

    def only(self, request):
        slug = request.query.get("park", "")
        return slug if slug in request[SESSION].parks else ""

    def scope(self, request):
        only = self.only(request)
        return [only] if only else [p for p in request[SESSION].parks if p in self.apps]

    def item(self, request):
        """Manzildagi park. Sessiyada bo'lmasa, bor-yo'qligini ham aytmaymiz."""
        slug = request.match_info["park"]
        if slug not in request[SESSION].parks or slug not in self.apps:
            raise web.HTTPNotFound
        return self.apps[slug]

    def application(self, request):
        item = self.item(request)
        app = self.db.application(item.park.slug, int(request.match_info["id"]))
        if not app or app["status"] not in OPEN + CLOSED:
            raise web.HTTPNotFound
        return item, app

    def chat(self, request):
        item = self.item(request)
        chat = self.db.chat(item.park.slug, int(request.match_info["id"]))
        if not chat:
            raise web.HTTPNotFound
        return item, chat

    def back(self, request, where, flash=""):
        request[SESSION].flash = flash
        return web.Response(status=303, headers={"Location": where})

    # ---------- sahifalar ----------
    async def home(self, request):
        parks = self.scope(request)
        apps = self.db.list_applications(parks, OPEN)
        requests = self.db.list_requests(parks, True)
        queue = [dict(kind="ariza", park=a["park"], id=a["id"], name=a["name"], at=a["sent"] or a["created"],
                      title=form.TITLES[a["kind"]], text="", urgent=False, status=a["status"],
                      who=a["closed_by"]) for a in apps]
        queue += [dict(kind="sorov", park=r["park"], id=r["id"], name=r["name"], at=r["created"],
                       title=KINDS[r["kind"]], text=r["summary"], urgent=r["kind"] in URGENT,
                       status="open", who=None, chat=r["chat_id"]) for r in requests]
        queue.sort(key=lambda x: (not x["urgent"], x["at"]))
        week = [(self.apps[p].park, self.db.report(p)) for p in parks]
        return self.page(request, "home.html", queue=queue, week=week)

    async def applications(self, request):
        closed = request.query.get("holat") == "yopilgan"
        rows = self.db.list_applications(self.scope(request), CLOSED if closed else OPEN)
        return self.page(request, "applications.html", rows=rows, closed=closed)

    async def application_page(self, request):
        item, app = self.application(request)
        data, saved = json.loads(app["data"]), self.db.fields(app)
        photos = [(key, label) for key, label in form.STEPS[app["kind"]]
                  if key in form.PHOTO_STEPS and key in data]
        fields = []
        for key, label, source in form.CARD[app["kind"]]:
            got = saved.get(key) or {"v": "", "by": ""}
            if key in form.TEXT_STEPS and not got["v"]:
                got = {"v": ("+" if key == "phone" else "") + data.get(key, ""), "by": "haydovchi"}
            fields.append(dict(key=key, label=label, source=source if source in data else None, **got))
        return self.page(request, "application.html", app=app, park=item.park, photos=photos, fields=fields,
                         name=item.who(app["chat_id"]), is_open=app["status"] in OPEN)

    async def application_save(self, request):
        item, app = self.application(request)
        sent = await request.post()
        values = {key: str(sent[key]).strip()[:200] for key, *_ in form.CARD[app["kind"]] if key in sent}
        ok = self.db.save_fields(item.park.slug, app["id"], values, "operator")
        return self.back(request, f"/arizalar/{item.park.slug}/{app['id']}",
                         "Karta saqlandi" if ok else "Ariza yopilgan, o'zgarmadi")

    async def application_action(self, request):
        item, app = self.application(request)
        note, line = await item.settle_application(app, request.match_info["action"], request[SESSION].who)
        closed = request.match_info["action"] != "work"
        if line:
            await item.close_card(app["card_id"] if closed else None, f"№{app['id']} · {line}")
        where = "/arizalar" if closed else f"/arizalar/{item.park.slug}/{app['id']}"
        return self.back(request, where, f"№{app['id']}: {line or note}")

    async def photo(self, request):
        item, app = self.application(request)
        step = request.match_info["step"]
        file_id = json.loads(app["data"]).get(step)
        if step not in form.PHOTO_STEPS or not file_id:
            raise web.HTTPNotFound
        try:
            raw = await item.download(file_id)
        except Exception as error:  # xato matnida bot tokeni bo'lishi mumkin
            log.warning("%s: rasm olinmadi: %s", item.park.slug, type(error).__name__)
            return web.Response(status=502)
        kind = next((mime for head, mime in IMAGES if raw.startswith(head)), None)
        return web.Response(body=raw, content_type=kind) if kind else web.Response(status=502)

    async def requests(self, request):
        closed = request.query.get("holat") == "yopilgan"
        rows = self.db.list_requests(self.scope(request), not closed)
        if not closed:
            rows = sorted(rows, key=lambda r: r["kind"] not in URGENT)
        return self.page(request, "requests.html", closed=closed, rows=rows)

    async def request_action(self, request):
        item = self.item(request)
        row = self.db.request(item.park.slug, int(request.match_info["id"]))
        if not row:
            raise web.HTTPNotFound
        note, line = await item.settle_request(row, request.match_info["action"], request[SESSION].who)
        if line:
            await item.close_card(row["card_id"], f"№{row['id']} · {KINDS[row['kind']]} · {line}")
        return self.back(request, "/sorovlar", f"№{row['id']}: {line or note}")

    async def chats(self, request):
        return self.page(request, "chats.html", rows=self.db.list_chats(self.scope(request)))

    async def chat_page(self, request):
        item, chat = self.chat(request)
        slug, chat_id = item.park.slug, chat["chat_id"]
        return self.page(request, "chat.html", park=item.park, chat=chat, paused=self.db.paused(slug, chat_id),
                         messages=self.db.history(slug, chat_id, 100),
                         draft=request[SESSION].drafts.pop((slug, chat_id), ""))

    async def chat_reply(self, request):
        item, chat = self.chat(request)
        slug, chat_id = item.park.slug, chat["chat_id"]
        text = str((await request.post()).get("matn", "")).strip()[:4000]
        flash = ""
        if text and not await item.operator_reply(chat_id, text):
            request[SESSION].drafts[slug, chat_id] = text
            flash = "Javob yuborilmadi. Taxopark akkauntidan o'zingiz yozing."
        return self.back(request, f"/suhbatlar/{slug}/{chat_id}", flash)

    async def chat_ai(self, request):
        item, chat = self.chat(request)
        paused = self.db.paused(item.park.slug, chat["chat_id"])
        self.db.pause(item.park.slug, chat["chat_id"], 0 if paused else item.park.pause_hours)
        return self.back(request, f"/suhbatlar/{item.park.slug}/{chat['chat_id']}")

    async def answers(self, request):
        return self.page(request, "answers.html", items=[self.apps[p].park for p in self.scope(request)])

    # ---------- server ----------
    def web(self):
        app = web.Application(middlewares=[self.guard], client_max_size=64 * 1024)
        one = r"/{park:[\w-]+}/{id:\d{1,18}}"
        app.add_routes([
            web.get("/kirish", self.login_page), web.post("/kirish", self.login),
            web.post("/chiqish", self.logout), web.get("/", self.home),
            web.get("/arizalar", self.applications), web.get("/arizalar" + one, self.application_page),
            web.post("/arizalar" + one, self.application_save),
            web.post("/arizalar" + one + "/{action:work|ready|bad}", self.application_action),
            web.get("/rasm" + one + r"/{step:\w+}", self.photo),
            web.get("/sorovlar", self.requests),
            web.post("/sorovlar" + one + "/{action:done|no}", self.request_action),
            web.get("/suhbatlar", self.chats), web.get("/suhbatlar" + one, self.chat_page),
            web.post("/suhbatlar" + one, self.chat_reply), web.post("/suhbatlar" + one + "/ai", self.chat_ai),
            web.get("/javoblar", self.answers), web.static("/static", HERE / "static"),
        ])
        return app

    async def serve(self, port):
        runner = web.AppRunner(self.web(), access_log=None)  # manzilda bir martalik kalit bor
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", port).start()
        log.info("Panel: 127.0.0.1:%s, tashqi manzil %s", port, self.url)
        return runner
