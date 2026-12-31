"""A damaged defaults file must not stop the add-in."""
from __future__ import annotations

import json

import pytest

from tests.e2e import env  # noqa: F401  (fixture)


@pytest.mark.parametrize("content", ["", '{"endCodes": "M5', "{}", "[1, 2]", "null"])
@pytest.mark.parametrize("how", ["Load", "Defaults"])
def test_damaged_defaults_fall_back(env, content, how):
    path = env.tmp / "defaults.settings"
    path.write_text(content)
    env.Settings._default = None
    if how == "Load":
        env.Settings.Load(None)
        assert env.Settings(env.Settings.END_CODES) == "M5\nM9\nM30"
    else:
        assert env.Settings.Defaults()[env.Settings.END_CODES] == "M5\nM9\nM30"
    assert (env.tmp / "defaults.settings.bad").read_text() == content


def test_save_default_is_atomic(env, monkeypatch):
    import os
    env.Settings._default = None
    env.Settings.Load(None)
    env.Settings.SaveDefault()
    path = env.tmp / "defaults.settings"
    before = path.read_bytes()
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("boom")))
    env.Settings.Set(env.Settings.END_CODES, "M30")
    env.Settings.SaveDefault()
    env.Settings.UpdateDefaults({env.Settings.END_CODES: "M2"})
    assert path.read_bytes() == before
    assert sorted(p.name for p in env.tmp.glob("defaults*")) == ["defaults.settings"]


def test_post_memory_save_is_atomic(env, monkeypatch):
    import os
    memory = env.mod("post_memory")
    memory.save({"description": "a"})
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("boom")))
    memory.save({"description": "b"})
    assert memory.load() == {"description": "a"}
