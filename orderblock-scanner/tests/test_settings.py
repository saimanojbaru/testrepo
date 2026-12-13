import os
import stat
from dataclasses import replace

import pytest

from obscan import live
from obscan.feeds.kite import KiteFeed
from obscan.feeds.simulator import SimulatedFeed
from obscan.feeds.upstox import UpstoxFeed
from obscan.settings import (
    BrokerAuth,
    NotifySettings,
    Settings,
    SettingsStore,
    TelegramSettings,
    apply_update,
    clean_symbols,
    default_path,
    display_symbol,
    extract_login_code,
    from_dict,
    public_view,
    token_fresh,
    with_env,
)
from tests.fakes import FakeHttp
from tests.helpers import ts


def test_store_round_trip_is_private(tmp_path):
    store = SettingsStore(tmp_path / "sub" / "settings.json")
    assert store.load() == Settings()
    settings = Settings(feed="upstox", symbols=("SBIN", "NIFTY", "NSE_FO|12345")).with_auth(
        "upstox", api_key="k", api_secret="s", access_token="t", token_time=5)
    store.save(settings)
    assert store.load() == settings
    assert stat.S_IMODE(os.stat(store.path).st_mode) == 0o600
    store.path.write_text("{not json")
    with pytest.raises(ValueError, match="cannot read settings"):
        store.load()


def test_default_path_honours_env(monkeypatch, tmp_path):
    monkeypatch.setenv("OBSCAN_HOME", str(tmp_path))
    assert default_path() == tmp_path / "settings.json"
    monkeypatch.delenv("OBSCAN_HOME")
    assert default_path().name == "settings.json" and ".obscan" in str(default_path())


def test_validation():
    with pytest.raises(ValueError, match="feed"):
        Settings(feed="yahoo")
    with pytest.raises(ValueError, match="symbol"):
        Settings(symbols=())
    with pytest.raises(ValueError, match="scores"):
        Settings(alert_score=101)
    with pytest.raises(ValueError, match="timeframes"):
        Settings(timeframes=(1,))
    with pytest.raises(ValueError, match="broker"):
        Settings().auth("angel")


def test_from_dict_ignores_unknown_keys_and_cleans():
    settings = from_dict({"symbols": " sbin, ,SBIN,NSE_INDEX|Nifty 50", "timeframes": [15, 5, 5],
                          "upstox": {"api_key": "k", "bogus": 1}, "nope": True, "telegram": "bad"})
    assert settings.symbols == ("SBIN", "NIFTY") and settings.timeframes == (5, 15)
    assert settings.upstox.api_key == "k" and settings.telegram == TelegramSettings()
    assert clean_symbols(["a", "A", "b"]) == ("A", "B")
    assert [display_symbol(s) for s in ("NSE_INDEX|Nifty 50", "nfo:x", "sbin")] == ["Nifty 50", "X", "SBIN"]


def test_token_freshness_follows_nightly_resets():
    upstox_token = BrokerAuth(access_token="t", token_time=ts(4, 8, 0))  # issued 08:00 Monday
    assert token_fresh(upstox_token, "upstox", ts(4, 15, 0))
    assert token_fresh(upstox_token, "upstox", ts(5, 3, 29))  # Upstox resets at 03:30
    assert not token_fresh(upstox_token, "upstox", ts(5, 3, 31))
    assert token_fresh(upstox_token, "kite", ts(5, 5, 59))  # Kite resets at 06:00
    assert not token_fresh(upstox_token, "kite", ts(5, 6, 0))
    early = BrokerAuth(access_token="t", token_time=ts(4, 5, 0))  # before Monday's Kite reset
    assert not token_fresh(early, "kite", ts(4, 9, 0))
    assert not token_fresh(BrokerAuth(), "kite", ts(4, 9, 0))


def test_public_view_hides_secrets_and_update_keeps_them():
    settings = Settings(telegram=TelegramSettings(bot_token="123:abc", chat_id="42", enabled=True)).with_auth(
        "kite", api_key="key", api_secret="S3CRET-VAL", access_token="T0KEN-VAL", token_time=ts(4, 9, 0))
    view = public_view(settings, ts(4, 10, 0))
    flat = repr(view)
    assert "S3CRET-VAL" not in flat and "T0KEN-VAL" not in flat and "123:abc" not in flat
    assert view["kite"]["has_secret"] and view["kite"]["logged_in"] and view["telegram"]["has_token"]
    updated = apply_update(settings, {"feed": "kite", "symbols": "infy,tcs", "alert_score": 70,
                                      "kite": {"api_secret": "", "api_key": "key2", "token_time": 1},
                                      "telegram": {"bot_token": "", "enabled": True}, "upstox": "junk"})
    assert updated.kite.api_secret == "S3CRET-VAL" and updated.kite.api_key == "key2"
    assert updated.kite.token_time == settings.kite.token_time  # not settable from outside
    assert updated.telegram.bot_token == "123:abc" and updated.telegram.enabled
    assert updated.symbols == ("INFY", "TCS") and updated.feed == "kite" and updated.alert_score == 70
    with pytest.raises(ValueError):
        apply_update(settings, {"feed": "nope"})


def test_extract_login_code():
    assert extract_login_code("kite", "https://127.0.0.1/cb?action=login&request_token=abc&status=success") == "abc"
    assert extract_login_code("upstox", "https://127.0.0.1/obscan-login?code=xyz") == "xyz"
    assert extract_login_code("upstox", "  xyz  ") == "xyz"
    with pytest.raises(ValueError, match="request_token"):
        extract_login_code("kite", "https://127.0.0.1/cb?code=1")
    with pytest.raises(ValueError):
        extract_login_code("kite", "   ")


def test_with_env_overlays_keys():
    settings = with_env(Settings(), {"KITE_API_KEY": "k", "KITE_API_SECRET": "s", "UPSTOX_API_SECRET": "u"})
    assert settings.kite.api_key == "k" and settings.kite.api_secret == "s" and settings.upstox.api_secret == "u"


# ----- live: feed factory and login --------------------------------------------------------
def test_make_feed_by_settings():
    now = ts(4, 10, 0)
    assert isinstance(live.make_feed(Settings(symbols=("AAA",))), SimulatedFeed)
    upstox = Settings(feed="upstox").with_auth("upstox", access_token="t", token_time=now - 60)
    assert isinstance(live.make_feed(upstox, FakeHttp(), now=now), UpstoxFeed)
    kite = Settings(feed="kite").with_auth("kite", api_key="k", access_token="t", token_time=now - 60)
    assert isinstance(live.make_feed(kite, FakeHttp(), now=now), KiteFeed)
    with pytest.raises(ValueError, match="expired"):
        live.make_feed(replace(kite, feed="kite"), now=now + 86400)
    assert live.scanner_config(Settings(timeframes=(3, 15))).timeframes == (3, 15)


def test_login_url_and_complete_login():
    now = ts(4, 9, 0)
    with pytest.raises(ValueError, match="API key"):
        live.login_url(Settings(), "kite")
    settings = Settings().with_auth("kite", api_key="k", api_secret="s").with_auth("upstox", api_key="u",
                                                                                  api_secret="v")
    assert "api_key=k" in live.login_url(settings, "kite")
    assert "client_id=u" in live.login_url(settings, "upstox")
    http = FakeHttp({"/session/token": {"data": {"access_token": "KT"}},
                     "/login/authorization/token": {"access_token": "UT"}})
    after = live.complete_login(settings, "kite", "https://127.0.0.1/x?request_token=r1", http, now=now)
    assert after.kite.access_token == "KT" and after.kite.token_time == now
    after = live.complete_login(after, "upstox", "https://127.0.0.1/x?code=c1", http, now=now)
    assert after.upstox.access_token == "UT" and after.kite.access_token == "KT"
    with pytest.raises(ValueError, match="secret"):
        live.complete_login(Settings().with_auth("kite", api_key="k"), "kite", "r", http)


def test_notify_settings_for_costs_caps_windows_and_digest():
    n = NotifySettings()
    assert (n.instrument, n.trade_value, n.max_spread_pct, n.critical_per_hour, n.digest_min) == (
        "options", 500_000.0, 2.0, 4, 0)
    for bad, match in (({"instrument": "crypto"}, "instrument"), ({"trade_value": 5}, "trade value"),
                       ({"max_spread_pct": 0}, "spread"), ({"critical_per_hour": 0}, "critical"),
                       ({"digest_min": 5}, "digest"), ({"windows": ("lunch",)}, "window")):
        with pytest.raises(ValueError, match=match):
            NotifySettings(**bad)
    s = from_dict({"notify": {"instrument": "futures", "trade_value": "1000000", "max_spread_pct": "1.5",
                              "critical_per_hour": "2", "digest_min": "30",
                              "windows": "9:15-9:30 off; 12:00-13:00 critical"}})
    assert s.notify.instrument == "futures" and s.notify.trade_value == 1_000_000.0
    assert s.notify.windows == ("09:15-09:30 off", "12:00-13:00 critical") and s.notify.digest_min == 30
    view = public_view(s, 0)
    assert view["notify"]["instrument"] == "futures" and tuple(view["notify"]["windows"]) == s.notify.windows


class FakeSealer:
    """Reversible stand-in for the Android Keystore vault."""

    def seal(self, text):
        return "enc:v1:" + text[::-1]

    def open(self, text):
        return text.removeprefix("enc:v1:")[::-1]


def test_secrets_are_sealed_at_rest_and_plain_files_migrate(tmp_path):
    path = tmp_path / "settings.json"
    plain = SettingsStore(path)
    s = Settings(feed="upstox").with_auth("upstox", api_key="key", api_secret="s3cret", access_token="tok")
    s = replace(s, telegram=TelegramSettings(enabled=True, bot_token="123:abc", chat_id="9"))
    plain.save(s)  # an older version wrote secrets in plain text
    sealed_store = SettingsStore(path, sealer=FakeSealer())
    loaded = sealed_store.load()
    assert loaded.upstox.api_secret == "s3cret" and loaded.telegram.bot_token == "123:abc"
    text = path.read_text()
    assert "s3cret" not in text and "123:abc" not in text and "tok" not in text.replace("token", "")
    assert '"enc:v1:' in text and '"key"' in text  # the API key is not a secret
    assert sealed_store.load() == loaded
    assert plain.load().upstox.api_secret == ""  # without the key, a sealed secret is just missing
    sealed_store.save(loaded)
    assert sealed_store.load().kite.api_secret == ""  # empty stays empty, never sealed
