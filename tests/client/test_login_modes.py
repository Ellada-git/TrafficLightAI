from __future__ import annotations

from PySide6.QtCore import QSettings

from src.client.main import make_provider
from src.client.services.remote_data import RemoteDataProvider
from src.client.services.settings import ConnectionSettings, SettingsStore
from src.client.ui.login_window import LoginWindow, UserSession, make_demo_session

def _store(tmp_path) -> SettingsStore:
    return SettingsStore(QSettings(str(tmp_path / "t.ini"), QSettings.Format.IniFormat))

def test_demo_login_emits_session(qapp, tmp_path):
    window = LoginWindow(_store(tmp_path))
    window._mode_combo.setCurrentIndex(1)
    window._role_combo.setCurrentIndex(3)
    got: list[UserSession] = []
    window.logged_in.connect(got.append)
    window._submit()
    assert got and got[0].demo and got[0].roles == ("OPERATOR", "ADMIN", "RESEARCHER")
    assert window._login_field.isHidden() and not window._role_field.isHidden()

def test_mode_is_remembered(qapp, tmp_path):
    store = _store(tmp_path)
    window = LoginWindow(store)
    window._mode_combo.setCurrentIndex(1)
    assert store.load_demo_mode()
    assert LoginWindow(store).is_demo
    window._mode_combo.setCurrentIndex(0)
    assert not store.load_demo_mode()

def test_server_mode_requires_credentials(qapp, tmp_path):
    window = LoginWindow(_store(tmp_path))
    got: list[UserSession] = []
    window.logged_in.connect(got.append)
    window._submit()
    assert not got and not window._error_label.isHidden()

def test_make_provider(qapp):
    server = ConnectionSettings("127.0.0.1", 1)
    assert make_provider(make_demo_session(("ADMIN",), server)) is None
    session = UserSession(1, "a", "А", ("ADMIN",), "tok", "bearer", server)
    provider = make_provider(session)
    assert isinstance(provider, RemoteDataProvider)
    provider.stop()