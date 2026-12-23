"""Park sozlamalari: parks/*.toml. Tokenlar faqat muhit o'zgaruvchisida."""
import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 (Ubuntu 22.04)
    import tomli as tomllib

MODES = ("taklif", "avto", "ochiq_emas")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Answer:
    id: str
    question: str
    text: str


@dataclass(frozen=True)
class Park:
    slug: str
    name: str
    token: str = field(repr=False)
    account_id: int
    group_id: int
    mode: str = "taklif"
    monthly_limit: int = 2000
    pause_hours: float = 12
    answers: tuple[Answer, ...] = ()


def load_park(path: Path, env=os.environ) -> Park | None:
    """Parkni o'qiydi. faol = false bo'lsa None."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    if not data.get("faol", False):
        return None

    def bad(message):
        return ConfigError(f"{path.name}: {message}")

    for key in ("nomi", "bot_token_env", "akkaunt_id", "operator_guruh"):
        if not data.get(key):
            raise bad(f"{key} to'ldirilmagan")
    token = env.get(data["bot_token_env"], "").strip()
    if not token:
        raise bad(f"{data['bot_token_env']} .env ichida yo'q")
    mode = data.get("rejim", "taklif")
    if mode not in MODES:
        raise bad(f"rejim {', '.join(MODES)} dan biri bo'lishi kerak")
    answers = tuple(
        Answer(a["id"], a["savol"], a["matn"].strip()) for a in data.get("javob", ()))
    if len({a.id for a in answers}) != len(answers):
        raise bad("javob id lari takrorlangan")
    return Park(path.stem, data["nomi"], token, int(data["akkaunt_id"]),
                int(data["operator_guruh"]), mode, int(data.get("oylik_limit", 2000)),
                float(data.get("pauza_soat", 12)), answers)


def load_parks(folder: Path, env=os.environ) -> list[Park]:
    parks = [p for p in (load_park(f, env) for f in sorted(folder.glob("*.toml"))) if p]
    if len({p.token for p in parks}) != len(parks):
        raise ConfigError("Ikki parkda bitta bot tokeni turibdi")
    return parks
