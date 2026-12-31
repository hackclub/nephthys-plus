import asyncio
from types import SimpleNamespace

import numpy as np

from knowledge import config
from knowledge import embed


def test_vectors_are_batched_ordered_and_normalised(monkeypatch):
    calls = []

    def create(model, input, encoding_format):
        calls.append((model, len(input)))
        data = [
            SimpleNamespace(index=i, embedding=[3.0, 4.0] if i else [0.0, 2.0])
            for i in range(len(input))
        ]
        return SimpleNamespace(data=data[::-1])

    client = SimpleNamespace(
        embeddings=SimpleNamespace(create=create), with_options=lambda **_: client
    )
    monkeypatch.setattr(embed, "_client", client)
    out = embed.vectors(["x"] * 65, "BAAI/bge-base-en-v1.5")
    assert out is not None
    assert calls == [("baai/bge-base-en-v1.5", 16)] * 4 + [("baai/bge-base-en-v1.5", 1)]
    np.testing.assert_allclose(out[:2], [[0.0, 1.0], [0.6, 0.8]], rtol=1e-6)


def test_no_key_means_no_embeddings(monkeypatch):
    monkeypatch.setattr(embed, "_client", None)
    monkeypatch.setattr(config, "AI_API_KEY", None)
    assert embed.model_name() is None
    assert asyncio.run(embed.embed_query("hi")) is None


def test_query_prefix_matches_model():
    assert embed.query_prefix("qwen/qwen3-embedding-8b") == embed.QWEN_QUERY_PREFIX
    assert embed.query_prefix("baai/bge-base-en-v1.5") == embed.BGE_QUERY_PREFIX


def test_query_uses_prefix_for_configured_model(monkeypatch):
    seen = []

    def create(model, input, encoding_format):
        seen.append((model, input))
        return SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[1.0, 0.0])])

    client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    monkeypatch.setattr(embed, "_client", client)
    monkeypatch.setattr(config, "EMBEDDINGS", True)
    monkeypatch.setattr(config, "EMBED_MODEL", "qwen/qwen3-embedding-8b")
    out = asyncio.run(embed.embed_query("how do i ship"))
    assert out is not None
    assert seen == [
        (
            "qwen/qwen3-embedding-8b",
            [embed.QWEN_QUERY_PREFIX + "how do i ship"],
        )
    ]
