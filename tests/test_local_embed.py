from nephthys.utils import local_embed


def test_small_container_stays_off(monkeypatch):
    monkeypatch.setattr(local_embed, "memory_limit_mb", lambda: 512.0)
    assert not local_embed.enough_memory()


def test_big_or_unknown_limit_is_fine(monkeypatch):
    monkeypatch.setattr(local_embed, "memory_limit_mb", lambda: 1024.0)
    assert local_embed.enough_memory()
    monkeypatch.setattr(local_embed, "memory_limit_mb", lambda: None)
    assert local_embed.enough_memory()


def test_override(monkeypatch):
    monkeypatch.setattr(local_embed, "memory_limit_mb", lambda: 512.0)
    monkeypatch.setenv("LOCAL_CLASSIFIER_MIN_MEMORY_MB", "400")
    assert local_embed.enough_memory()
