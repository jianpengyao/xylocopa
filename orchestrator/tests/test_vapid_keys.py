"""A new install gets its keys for web push at the first start, once."""

import base64

import pytest

import config
import env_file
import push

NEW_INSTALL = "PORT=8080\n# === Web Push (VAPID) ===\nVAPID_PRIVATE_KEY=\nVAPID_PUBLIC_KEY=\nVAPID_SUBJECT=mailto:a@example.com\n"


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    monkeypatch.setattr(env_file, "ENV_PATH", str(path))
    monkeypatch.setattr(config, "VAPID_PRIVATE_KEY", "")
    monkeypatch.setattr(config, "VAPID_PUBLIC_KEY", "")
    return path


def _raw(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def test_a_new_install_gets_keys_and_keeps_the_rest_of_env(env):
    env.write_text(NEW_INSTALL)
    push.ensure_vapid_keys()
    private, public = config.VAPID_PRIVATE_KEY, config.VAPID_PUBLIC_KEY
    assert len(_raw(private)) == 32
    assert len(_raw(public)) == 65 and _raw(public)[0] == 4  # what a browser accepts
    assert env.read_text() == NEW_INSTALL.replace("PRIVATE_KEY=", f"PRIVATE_KEY={private}").replace(
        "PUBLIC_KEY=", f"PUBLIC_KEY={public}")


def test_the_keys_belong_together_and_sign(env):
    env.write_text(NEW_INSTALL)
    push.ensure_vapid_keys()
    from py_vapid import Vapid
    headers = Vapid.from_string(config.VAPID_PRIVATE_KEY).sign({"sub": "mailto:a@example.com", "aud": "https://push.example.com"})
    assert config.VAPID_PUBLIC_KEY in str(headers)


def test_keys_that_exist_are_never_replaced(env):
    env.write_text(NEW_INSTALL)
    push.ensure_vapid_keys()
    first, text = (config.VAPID_PRIVATE_KEY, config.VAPID_PUBLIC_KEY), env.read_text()
    push.ensure_vapid_keys()
    # The next start may still have the empty values that pm2 remembers.
    config.VAPID_PRIVATE_KEY = config.VAPID_PUBLIC_KEY = ""
    push.ensure_vapid_keys()
    assert (config.VAPID_PRIVATE_KEY, config.VAPID_PUBLIC_KEY) == first
    assert env.read_text() == text


def test_half_a_pair_is_left_for_a_person_to_look_at(env):
    env.write_text("VAPID_PRIVATE_KEY=mine\nVAPID_PUBLIC_KEY=\n")
    push.ensure_vapid_keys()
    assert env.read_text() == "VAPID_PRIVATE_KEY=mine\nVAPID_PUBLIC_KEY=\n"


def test_without_env_file_nothing_is_created(env):
    push.ensure_vapid_keys()  # the installer asks its questions only if there is no .env
    assert not env.exists()


def test_a_read_only_folder_does_not_stop_the_start(env, monkeypatch):
    env.write_text(NEW_INSTALL)

    def refuse(*_a):
        raise PermissionError("read-only")

    monkeypatch.setattr(env_file, "set_key", refuse)
    push.ensure_vapid_keys()
    assert config.VAPID_PUBLIC_KEY == ""
