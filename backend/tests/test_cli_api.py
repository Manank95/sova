"""`sova api` (= `make api`): uvicorn is bound to Settings.api_host / api_port so the
SOVA_API_HOST setting is not dead and the default stays loopback (exposure rule)."""

from __future__ import annotations

import uvicorn

from sova import cli
from sova.config import Settings


def test_default_api_host_is_loopback():
    s = Settings(_env_file=None)
    assert s.api_host == "127.0.0.1" and s.api_port == 8000


def test_cli_api_binds_settings_host_and_port(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append((app, kw)))
    monkeypatch.setattr(
        cli, "get_settings", lambda: Settings(_env_file=None, api_host="127.0.0.1", api_port=8042)
    )
    assert cli.main(["api"]) == 0
    assert calls == [("sova.api.main:app", {"host": "127.0.0.1", "port": 8042, "reload": False})]
    out, err = capsys.readouterr()
    assert "http://127.0.0.1:8042" in out and "WARNING" not in err

    calls.clear()
    assert cli.main(["api", "--reload", "--port", "9000", "--host", "0.0.0.0"]) == 0
    assert calls[0][1] == {"host": "0.0.0.0", "port": 9000, "reload": True}
    assert "WARNING" in capsys.readouterr().err  # a non-loopback bind is called out


def test_env_example_api_host_is_loopback():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / ".env.example").read_text()
    assert "SOVA_API_HOST=127.0.0.1" in text and "SOVA_API_HOST=0.0.0.0" not in text
