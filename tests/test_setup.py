import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace as NS

from wbos import brain, setup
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


def test_key_is_cleaned():
    assert setup.clean("\x1b[200~ kalit-1_a\x16\r\x1b[201~") == "kalit-1_a"


def gateway(monkeypatch, replies, keys, seen):
    import httpx2

    def handler(request):
        seen.append(request)
        code, body = replies.pop(0)
        return httpx2.Response(code, json=body)

    def connect(key):
        return setup.openai.AsyncOpenAI(
            api_key=key, base_url=brain.BASE_URL, max_retries=0,
            http_client=setup.openai.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)))
    monkeypatch.setattr(setup, "connect", connect)
    monkeypatch.setattr(setup, "getpass", lambda _: keys.pop(0))


def error(text):
    return {"error": {"message": text, "type": "x", "code": None, "param": None}}


def good_reply():
    content = json.dumps(dict(kind="greeting", action="answer", answer_ids=[],
                              reply="Va alaykum assalom!", summary="Salom"))
    return {"id": "c", "object": "chat.completion", "created": 1, "model": "gpt-6.2-sol",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940}}


def test_key_goes_to_gateway_and_errors_are_explained(monkeypatch, capsys):
    seen = []
    gateway(monkeypatch, [(401, error("bad key maxfiy")), (402, error("Not enough")),
                          (404, error("model topilmadi")), (200, good_reply())], ["maxfiy"] * 4, seen)
    assert asyncio.run(setup.ask_key()) == "maxfiy"
    out = capsys.readouterr().out
    assert "noto'g'ri" in out and "pul yetmayapti" in out and "model topilmadi" in out
    assert "Va alaykum assalom!" in out and "kirgan 900, chiqqan 40" in out and "maxfiy" not in out
    body = json.loads(seen[-1].content)
    assert str(seen[-1].url) == "https://api.experientiallabs.ai/v1/chat/completions"
    assert seen[-1].headers["authorization"] == "Bearer maxfiy" and body["model"] == "gpt-6.2-sol"
    assert body["response_format"]["json_schema"]["strict"] is True


def test_change_key_keeps_everything_else(tmp_path, monkeypatch):
    (tmp_path / "parks").mkdir()
    monkeypatch.chdir(tmp_path)
    sample = (ROOT / "parks/namuna.toml").read_text()
    Path("parks/park.toml").write_text(setup.park_text(sample, "Ali", 77, -5, "ochiq_emas"))
    Path(".env").write_text("ANTHROPIC_API_KEY=\nBOT_TOKEN_PARK=1:t\nWBOS_MODEL=eski\nWBOS_DB=x\n")

    async def ask_key(): return "yangi"
    monkeypatch.setattr(setup, "ask_key", ask_key)
    asyncio.run(setup.change_key())
    env = dict(line.split("=", 1) for line in Path(".env").read_text().splitlines())
    park = load_park(Path("parks/park.toml"), env)
    assert env["EXPLABS_API_KEY"] == "yangi" and "ANTHROPIC_API_KEY" not in env
    assert (park.token, park.account_id, park.group_id, park.mode) == ("1:t", 77, -5, "taklif")


def test_panel_settings_survive_reconfiguration(tmp_path):
    from wbos import setup
    old = tmp_path / ".env"
    old.write_text("EXPLABS_API_KEY=eski\nBOT_TOKEN_PARK=eski\nWBOS_DB=x\nWBOS_PANEL_URL=https://p.uz\n")
    text = setup.env_text("t", "k", old)
    assert "WBOS_PANEL_URL=https://p.uz\n" in text and "eski" not in text
    assert text.count("WBOS_DB=") == 1 and setup.env_text("t", "k", tmp_path / "yoq")
