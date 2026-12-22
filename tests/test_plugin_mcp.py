import importlib.util
import sys
from pathlib import Path


def test_plugin_mcp_server_offline_state(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VOICE_READER_HOME", str(tmp_path))
    plugin_mcp = Path(__file__).resolve().parent.parent / "plugin" / "mcp_server.py"
    spec = importlib.util.spec_from_file_location("vr_mcp_test", plugin_mcp)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["vr_mcp_test"] = mod
    spec.loader.exec_module(mod)

    st = mod._offline_state()
    assert st["ok"] is True
    assert st["daemonOnline"] is False
    assert st["kokoroLoaded"] is False
    assert st["config"]["kokoro_voice"] == "af_bella"
    assert st["config"]["idle_timeout_min"] == 15


def test_ui_bundle_has_no_hardcoded_theme_or_external_assets():
    html_path = Path(__file__).resolve().parent.parent / "plugin" / "ui" / "app.html"
    html = html_path.read_text(encoding="utf-8")
    assert "--color-background-primary" in html
    assert "--color-text-primary" in html
    assert "#14161b" not in html
    assert "#4f7cff" not in html
    assert "<script src=" not in html
