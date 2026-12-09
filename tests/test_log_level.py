"""
測試: cloudflared 記錄等級(--loglevel)的來源與優先順序
- CF_LOGLEVEL: Quadlet unit 由 env 檔渲染(Cockpit「應用軟體 → 設定」的「記錄等級」寫這個值)
- 網頁介面 Config 頁的 log_level 不是 info 時,以網頁介面為準;維持 info 時用主機的 CF_LOGLEVEL
- Run Parameters 裡的 --loglevel=… 排在後面,cloudflared 以最後一個為準,所以永遠最優先
- 沒有設定(舊版 env 檔)或值不合法時 = info,也就是 argv 不帶 --loglevel(與加入這個設定前相同)
"""
import pytest

from backend.services import runtime
from backend.services.config_manager import ConfigManager
from backend.services.process_manager import (
    LOG_LEVELS,
    autostart_args,
    build_run_args,
    effective_log_level,
    host_log_level,
)
from backend.services.token_store import TokenStore
from backend.models.schemas import LogLevel
from tests.conftest import make_token


def loglevel_of(args):
    """The value cloudflared ends up with: the last --loglevel wins (flag or --loglevel=X)."""
    level = None
    for i, arg in enumerate(args):
        if arg == "--loglevel":
            level = args[i + 1]
        elif arg.startswith("--loglevel="):
            level = arg.split("=", 1)[1]
    return level or "info"


def test_the_host_levels_are_cloudflareds_own():
    assert LOG_LEVELS == tuple(level.value for level in LogLevel)


@pytest.mark.parametrize("value, expected", [
    (None, "info"),          # an env file from before the setting: the unit has no CF_LOGLEVEL
    ("", "info"),
    ("debug", "debug"),
    ("warn", "warn"),
    (" ERROR ", "error"),
    ("verbose", "info"),     # cloudflared would refuse it at start: never passed on
    ("warning", "info"),
])
def test_host_log_level_reads_cf_loglevel(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("CF_LOGLEVEL", raising=False)
    else:
        monkeypatch.setenv("CF_LOGLEVEL", value)
    assert host_log_level() == expected


@pytest.mark.parametrize("gui, host, expected", [
    ("info", "debug", "debug"),    # the GUI kept its default: the host's level
    (None, "warn", "warn"),
    ("error", "debug", "error"),   # the GUI chose a level: it wins
    ("fatal", "info", "fatal"),
    ("info", "info", "info"),
])
def test_effective_log_level_precedence(monkeypatch, gui, host, expected):
    monkeypatch.setenv("CF_LOGLEVEL", host)
    assert effective_log_level(gui) == expected


def test_no_setting_keeps_the_argv_of_earlier_releases(monkeypatch):
    monkeypatch.delenv("CF_LOGLEVEL", raising=False)
    args = autostart_args({"mode": "token", "log_level": "info"}, token="TOK",
                          cert_exists=False, tunnel_exists=False, config_exists=False)
    assert "--loglevel" not in args
    assert args == build_run_args(mode="token")


def test_autostart_uses_the_host_level_while_the_gui_keeps_info(monkeypatch):
    monkeypatch.setenv("CF_LOGLEVEL", "debug")
    args = autostart_args({"mode": "token", "log_level": "info"}, token="TOK",
                          cert_exists=False, tunnel_exists=False, config_exists=False)
    assert args[args.index("--loglevel") + 1] == "debug"
    assert args.index("--loglevel") < args.index("run")


def test_autostart_gui_level_wins_over_the_host_level(monkeypatch):
    monkeypatch.setenv("CF_LOGLEVEL", "debug")
    args = autostart_args({"mode": "local", "tunnel_name": "demo", "log_level": "error"},
                          token=None, cert_exists=True, tunnel_exists=True, config_exists=True)
    assert loglevel_of(args) == "error"


def test_a_loglevel_run_parameter_wins_over_both(monkeypatch):
    monkeypatch.setenv("CF_LOGLEVEL", "debug")
    args = autostart_args({"mode": "token", "log_level": "warn",
                           "run_parameters": ["--loglevel=fatal"]}, token="TOK",
                          cert_exists=False, tunnel_exists=False, config_exists=False)
    assert loglevel_of(args) == "fatal"
    assert args.index("--loglevel=fatal") > args.index("--loglevel")


@pytest.fixture()
def deps(tmp_path, mock_cli, mock_pm):
    token_store = TokenStore(tmp_path / ".tunnel_token")
    token_store.set(make_token())
    return dict(pm=mock_pm, config_mgr=ConfigManager(tmp_path / "settings.json"),
                token_store=token_store, cli=mock_cli, data_dir=tmp_path)


@pytest.mark.asyncio
async def test_start_from_the_gui_uses_the_host_level(monkeypatch, deps):
    """runtime.apply (Start / Restart / Save & Apply) builds the argv the same way."""
    monkeypatch.setenv("CF_LOGLEVEL", "warn")
    await deps["config_mgr"].save({"mode": "token", "log_level": "info"})
    args = await runtime.apply(**deps)
    assert loglevel_of(args) == "warn"
    await deps["config_mgr"].save({"mode": "token", "log_level": "debug"})
    args = await runtime.apply(**deps)
    assert loglevel_of(args) == "debug"
