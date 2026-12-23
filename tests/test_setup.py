import asyncio
import os
from pathlib import Path
from types import SimpleNamespace as NS

from wbos import setup
from wbos.config import load_park

ROOT = Path(__file__).resolve().parents[1]


def update(n, text, kind="private", chat=7):
    return NS(update_id=n, message=NS(text=text, chat=NS(type=kind, id=chat)))


def test_wizard_writes_working_config(tmp_path, monkeypatch, capsys):
    (tmp_path / "parks").mkdir()
    (tmp_path / "parks/namuna.toml").write_text((ROOT / "parks/namuna.toml").read_text())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(setup.secrets, "token_hex", lambda n: "kod1")

    class FakeBot:
        batches = [
            [update(1, "/ulash boshqa", "group", -1), update(2, "/ulash kod1", "private", 66)],
            [update(3, "/ulash@park_bot kod1", "supergroup", -100500)],
            [update(4, "salom"), update(5, "/ulash kod1", "private", 77)], []]
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def get_updates(self, **kw): return self.batches.pop(0)

    async def ask_bot(): return "123:secret", FakeBot()
    async def ask_key(): return "kalit"
    monkeypatch.setattr(setup, "ask_bot", ask_bot)
    monkeypatch.setattr(setup, "ask_key", ask_key)
    monkeypatch.setattr("builtins.input", lambda _: 'Ali "Taxi" \\1')
    asyncio.run(setup.run())

    env = dict(line.split("=", 1) for line in Path(".env").read_text().splitlines())
    assert os.stat(".env").st_mode & 0o777 == 0o600
    park = load_park(Path("parks/park.toml"), env)
    assert (park.name, park.account_id, park.group_id, park.mode) == ('Ali "Taxi" \\1', 77, -100500, "taklif")
    assert park.token == "123:secret" and len(park.answers) == 3
    assert "secret" not in capsys.readouterr().out


def test_key_is_cleaned_and_explained():
    good = "sk-ant-api03-" + "a" * 90
    assert setup.clean(f"\x1b[200~ {good}\x16\r\x1b[201~") == good
    assert setup.key_problem(good) == ""
    for bad in (good + good, good[:20], "sk-proj-" + "b" * 90, "AIzaXXX", "salom", "sk-ant-oat01-" + "c" * 90):
        assert setup.key_problem(bad) and bad not in setup.key_problem(bad)


def test_api_errors_are_explained(monkeypatch, capsys):
    import httpx2
    replies = [(401, "invalid x-api-key"), (400, "Your credit balance is too low"), (404, "model: x")]

    def handler(request):
        code, text = replies.pop(0)
        return httpx2.Response(code, json={"type": "error", "error": {"type": "x", "message": text}})
    real = setup.anthropic.AsyncAnthropic
    monkeypatch.setattr(setup.anthropic, "AsyncAnthropic", lambda **kw: real(
        **kw, http_client=setup.anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler))))
    keys = ["sk-ant-api03-" + "a" * 90] * 3 + [""]
    monkeypatch.setattr(setup, "getpass", lambda _: keys.pop(0))
    assert asyncio.run(setup.ask_key()) == ""
    out = capsys.readouterr().out
    assert "noto'g'ri" in out and "pul yo'q" in out and "model: x" in out and "sk-ant-api03" not in out
