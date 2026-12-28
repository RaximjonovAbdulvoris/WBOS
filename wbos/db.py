"""Hamma park uchun bitta SQLite baza. Har so'rov park bo'yicha ajratiladi."""
import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats(
  park TEXT, chat_id INTEGER, connection_id TEXT, name TEXT,
  paused_until INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(park, chat_id));
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, park TEXT NOT NULL, chat_id INTEGER NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('driver','ai','operator')),
  text TEXT NOT NULL, media TEXT, file_id TEXT, at INTEGER NOT NULL,
  handled INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS messages_chat ON messages(park, chat_id, id);
CREATE INDEX IF NOT EXISTS messages_open ON messages(park, chat_id) WHERE handled = 0;
CREATE TABLE IF NOT EXISTS requests(
  id INTEGER PRIMARY KEY, park TEXT NOT NULL, chat_id INTEGER NOT NULL,
  kind TEXT NOT NULL, summary TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
  card_id INTEGER, created INTEGER NOT NULL, closed INTEGER, closed_by TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS requests_one_open
  ON requests(park, chat_id, kind) WHERE status = 'open';
CREATE TABLE IF NOT EXISTS suggestions(
  id INTEGER PRIMARY KEY, park TEXT NOT NULL, chat_id INTEGER NOT NULL,
  text TEXT NOT NULL, form TEXT, status TEXT NOT NULL DEFAULT 'open');
CREATE TABLE IF NOT EXISTS applications(
  id INTEGER PRIMARY KEY, park TEXT NOT NULL, chat_id INTEGER NOT NULL,
  kind TEXT NOT NULL, data TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'filling', created INTEGER NOT NULL,
  sent INTEGER, closed_by TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS applications_one_filling
  ON applications(park, chat_id) WHERE status = 'filling';
CREATE TABLE IF NOT EXISTS usage(
  park TEXT, month TEXT, calls INTEGER NOT NULL DEFAULT 0,
  tokens_in INTEGER NOT NULL DEFAULT 0, tokens_out INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(park, month));
"""


def month_now():
    return time.strftime("%Y-%m", time.gmtime(time.time() + 5 * 3600))  # Toshkent


class DB:
    def __init__(self, path=":memory:"):
        self.c = sqlite3.connect(path, isolation_level=None)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.execute("PRAGMA busy_timeout=5000")
        self.c.executescript(SCHEMA)
        have = {r["name"] for r in self.all("PRAGMA table_info(applications)")}
        for name, kind in (("fields", "TEXT"), ("card_id", "INTEGER")):  # eski baza uchun
            if name not in have:
                self.c.execute(f"ALTER TABLE applications ADD COLUMN {name} {kind}")

    def one(self, sql, *args):
        return self.c.execute(sql, args).fetchone()

    def all(self, sql, *args):
        return self.c.execute(sql, args).fetchall()

    # suhbat
    def touch_chat(self, park, chat_id, connection_id, name):
        self.c.execute(
            "INSERT INTO chats(park,chat_id,connection_id,name) VALUES(?,?,?,?) "
            "ON CONFLICT DO UPDATE SET connection_id=excluded.connection_id, name=excluded.name",
            (park, chat_id, connection_id, name))

    def chat(self, park, chat_id):
        return self.one("SELECT * FROM chats WHERE park=? AND chat_id=?", park, chat_id)

    def pause(self, park, chat_id, hours):
        until = int(time.time() + hours * 3600) if hours else 0
        self.c.execute("UPDATE chats SET paused_until=? WHERE park=? AND chat_id=?",
                       (until, park, chat_id))

    def paused(self, park, chat_id):
        row = self.chat(park, chat_id)
        return bool(row and row["paused_until"] > time.time())

    def add_message(self, park, chat_id, role, text, media=None, file_id=None, handled=True):
        return self.c.execute(
            "INSERT INTO messages(park,chat_id,role,text,media,file_id,at,handled) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (park, chat_id, role, text, media, file_id, int(time.time()), int(handled))).lastrowid

    def unhandled(self, park, chat_id):
        return self.all("SELECT * FROM messages WHERE park=? AND chat_id=? AND handled=0 "
                        "ORDER BY id", park, chat_id)

    def handled(self, park, chat_id, up_to=None):
        self.c.execute("UPDATE messages SET handled=1 WHERE park=? AND chat_id=? AND handled=0 "
                       "AND id<=?", (park, chat_id, up_to if up_to is not None else 1 << 62))

    def waiting_chats(self, park):
        return [r[0] for r in self.all(
            "SELECT DISTINCT chat_id FROM messages WHERE park=? AND handled=0", park)]

    def history(self, park, chat_id, limit=14):
        rows = self.all("SELECT * FROM messages WHERE park=? AND chat_id=? ORDER BY id DESC "
                        "LIMIT ?", park, chat_id, limit)
        return rows[::-1]

    # so'rovlar
    def open_request(self, park, chat_id, kind, summary):
        """(so'rov, yangi ochildimi). Ochig'i bor bo'lsa xulosasini yangilaydi."""
        row = self.one("SELECT * FROM requests WHERE park=? AND chat_id=? AND kind=? "
                       "AND status='open'", park, chat_id, kind)
        if row:
            self.c.execute("UPDATE requests SET summary=? WHERE id=?", (summary, row["id"]))
            return self.request(park, row["id"]), False
        rid = self.c.execute(
            "INSERT INTO requests(park,chat_id,kind,summary,created) VALUES(?,?,?,?,?)",
            (park, chat_id, kind, summary, int(time.time()))).lastrowid
        return self.request(park, rid), True

    def request(self, park, rid):
        return self.one("SELECT * FROM requests WHERE park=? AND id=?", park, rid)

    def set_card(self, rid, card_id):
        self.c.execute("UPDATE requests SET card_id=? WHERE id=?", (card_id, rid))

    def close_request(self, park, rid, status, who):
        return self.c.execute(
            "UPDATE requests SET status=?, closed=?, closed_by=? "
            "WHERE park=? AND id=? AND status='open'",
            (status, int(time.time()), who, park, rid)).rowcount == 1

    # AI takliflari
    def add_suggestion(self, park, chat_id, text, form):
        self.c.execute("UPDATE suggestions SET status='old' WHERE park=? AND chat_id=? "
                       "AND status='open'", (park, chat_id))
        return self.c.execute(
            "INSERT INTO suggestions(park,chat_id,text,form) VALUES(?,?,?,?)",
            (park, chat_id, text, form)).lastrowid

    def take_suggestion(self, park, sid):
        """Ikki operator birga bossa ham bir marta yuboriladi."""
        ok = self.c.execute("UPDATE suggestions SET status='sent' WHERE park=? AND id=? "
                            "AND status='open'", (park, sid)).rowcount
        return self.one("SELECT * FROM suggestions WHERE id=?", sid) if ok else None

    def drop_suggestions(self, park, chat_id):
        self.c.execute("UPDATE suggestions SET status='old' WHERE park=? AND chat_id=? "
                       "AND status='open'", (park, chat_id))

    # arizalar
    def filling(self, park, chat_id):
        return self.one("SELECT * FROM applications WHERE park=? AND chat_id=? "
                        "AND status='filling'", park, chat_id)

    def start_application(self, park, chat_id, kind):
        row = self.filling(park, chat_id)
        if row and row["kind"] == kind:
            return row
        if row:
            self.c.execute("UPDATE applications SET status='cancelled' WHERE id=?", (row["id"],))
        self.c.execute("INSERT INTO applications(park,chat_id,kind,created) VALUES(?,?,?,?)",
                       (park, chat_id, kind, int(time.time())))
        return self.filling(park, chat_id)

    def save_field(self, app_id, step, value):
        row = self.one("SELECT data FROM applications WHERE id=?", app_id)
        data = json.loads(row["data"])
        data[step] = value
        self.c.execute("UPDATE applications SET data=? WHERE id=?", (json.dumps(data), app_id))

    def fields(self, app):
        """Karta maydonlari: {kalit: {"v": qiymat, "by": "rasm" | "operator" | "farq"}}."""
        return json.loads(app["fields"] or "{}")

    def save_fields(self, park, app_id, values, by):
        """Rasmdan o'qilgani operator yozganini bosmaydi. Yopilgan arizaga yozilmaydi."""
        app = self.application(park, app_id)
        if not app or app["status"] not in ("sent", "working"):
            return False
        fields = self.fields(app)
        for key, value in values.items():
            if by == "operator" or fields.get(key, {}).get("by") != "operator":
                fields[key] = {"v": value, "by": by}
        self.c.execute("UPDATE applications SET fields=? WHERE id=?",
                       (json.dumps(fields, ensure_ascii=False), app_id))
        return True

    def close_application(self, park, app_id, status, who):
        """Yopadi va hujjat raqamlarini bazadan o'chiradi: ular WB ga kiritib bo'lingan."""
        ok = self.move_application(park, app_id, ["sent", "working"], status, who)
        if ok:
            self.c.execute("UPDATE applications SET fields=NULL WHERE id=?", (app_id,))
        return ok

    def set_application_card(self, app_id, card_id):
        self.c.execute("UPDATE applications SET card_id=? WHERE id=?", (card_id, app_id))

    def application(self, park, app_id):
        return self.one("SELECT * FROM applications WHERE park=? AND id=?", park, app_id)

    def move_application(self, park, app_id, old, new, who=None):
        marks = ",".join("?" * len(old))
        return self.c.execute(
            f"UPDATE applications SET status=?, closed_by=COALESCE(?,closed_by), "
            f"sent=COALESCE(sent,?) WHERE park=? AND id=? AND status IN ({marks})",
            (new, who, int(time.time()), park, app_id, *old)).rowcount == 1

    # panel: faqat berilgan parklar
    def _in(self, parks):
        return ",".join("?" * len(parks)), list(parks)

    def list_applications(self, parks, statuses, limit=100):
        a, av = self._in(parks)
        b, bv = self._in(statuses)
        return self.all(f"SELECT x.*, c.name FROM applications x LEFT JOIN chats c "
                        f"ON c.park=x.park AND c.chat_id=x.chat_id WHERE x.park IN ({a}) "
                        f"AND x.status IN ({b}) ORDER BY x.id DESC LIMIT ?", *av, *bv, limit)

    def list_requests(self, parks, is_open, limit=100):
        a, av = self._in(parks)
        sign = "=" if is_open else "<>"
        return self.all(f"SELECT x.*, c.name FROM requests x LEFT JOIN chats c "
                        f"ON c.park=x.park AND c.chat_id=x.chat_id WHERE x.park IN ({a}) "
                        f"AND x.status {sign} 'open' ORDER BY x.id DESC LIMIT ?", *av, limit)

    def list_chats(self, parks, limit=100):
        a, av = self._in(parks)
        return self.all(f"SELECT c.*, m.text, m.role, m.at FROM chats c JOIN messages m ON m.id="
                        f"(SELECT MAX(id) FROM messages WHERE park=c.park AND chat_id=c.chat_id) "
                        f"WHERE c.park IN ({a}) ORDER BY m.id DESC LIMIT ?", *av, limit)

    # hisob
    def calls(self, park):
        row = self.one("SELECT calls FROM usage WHERE park=? AND month=?", park, month_now())
        return row[0] if row else 0

    def add_usage(self, park, tokens_in, tokens_out):
        self.c.execute(
            "INSERT INTO usage VALUES(?,?,1,?,?) ON CONFLICT DO UPDATE SET calls=calls+1, "
            "tokens_in=tokens_in+excluded.tokens_in, tokens_out=tokens_out+excluded.tokens_out",
            (park, month_now(), tokens_in, tokens_out))

    def report(self, park, days=7):
        since = int(time.time()) - days * 86400
        return {
            "roles": dict(self.c.execute("SELECT role,COUNT(*) FROM messages WHERE park=? AND "
                                         "at>=? GROUP BY role", (park, since)).fetchall()),
            "drivers": self.one("SELECT COUNT(DISTINCT chat_id) FROM messages WHERE park=? AND "
                                "at>=? AND role='driver'", park, since)[0],
            "requests": self.all("SELECT kind, COUNT(*) n, SUM(status='open') waiting FROM "
                                 "requests WHERE park=? AND created>=? GROUP BY kind "
                                 "ORDER BY n DESC", park, since),
            "applications": self.one("SELECT COUNT(*) FROM applications WHERE park=? AND sent>=?",
                                     park, since)[0],
            "calls": self.calls(park),
        }
