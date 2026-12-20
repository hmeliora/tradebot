from types import SimpleNamespace
from contextlib import nullcontext

import binhphap.main as entrypoint


def test_main_skips_app_start_when_port_already_has_listener(monkeypatch, capsys):
    host, port = "127.0.0.1", 8000
    monkeypatch.setattr(
        entrypoint.AppConfig,
        "load",
        lambda: SimpleNamespace(env=SimpleNamespace(app_host=host, app_port=port)),
    )
    monkeypatch.setattr(
        entrypoint,
        "create_app",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("app must not start")),
    )
    monkeypatch.setattr(
        entrypoint.uvicorn,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("uvicorn must not start")),
    )
    monkeypatch.setattr(entrypoint.socket, "create_connection", lambda *args, **kwargs: nullcontext())

    entrypoint.main()
    assert "already has a listener" in capsys.readouterr().err
