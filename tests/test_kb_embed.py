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
    assert calls == [("baai/bge-base-en-v1.5", 64), ("baai/bge-base-en-v1.5", 1)]
    np.testing.assert_allclose(out[:2], [[0.0, 1.0], [0.6, 0.8]], rtol=1e-6)


def test_no_key_means_no_embeddings(monkeypatch):
    monkeypatch.setattr(embed, "_client", None)
    monkeypatch.setattr(config, "AI_API_KEY", None)
    assert embed.model_name() is None
    assert asyncio.run(embed.embed_query("hi")) is None
