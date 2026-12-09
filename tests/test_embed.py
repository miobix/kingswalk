import hashlib
import io

import numpy as np
import pytest

from kingswalk import embed

WORDS = ["reactor", "pressure", "stripper", "steam", "level", "valve", "feed"]


CALLS: list[bool] = []


def stub(texts: list[str], query: bool) -> np.ndarray:
    """Bag of words over a fixed vocabulary, normalised; records which side asked."""
    CALLS.append(query)
    v = np.array([[t.lower().split().count(w) for w in WORDS] for t in texts], float) + 1e-9
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def test_dense_ranks_by_cosine_embeds_docs_as_documents_and_text_as_query():
    CALLS.clear()
    docs = [("a", "reactor pressure"), ("b", "stripper steam valve"), ("c", "feed valve"), ("d", "feed valve")]
    d = embed.Dense(docs, stub)
    assert CALLS == [False]
    assert d.rank("stripper steam", 1) == ["b"]
    assert CALLS == [False, True]
    assert d.rank("feed valve", 2) == ["c", "d"]


def pinned(tmp_path, monkeypatch, files: dict[str, bytes]):
    monkeypatch.setattr(embed, "FILES", {n: hashlib.sha256(b).hexdigest() for n, b in files.items()})
    return tmp_path


def test_verify_refuses_a_missing_or_different_file(tmp_path, monkeypatch):
    d = pinned(tmp_path, monkeypatch, {"onnx/model.onnx": b"weights", "tokenizer.json": b"{}"})
    with pytest.raises(FileNotFoundError):
        embed.verify(d)
    (d / "onnx").mkdir()
    (d / "onnx/model.onnx").write_bytes(b"weights")
    (d / "tokenizer.json").write_bytes(b"{ }")
    with pytest.raises(ValueError, match="not the pinned file"):
        embed.verify(d)
    (d / "tokenizer.json").write_bytes(b"{}")
    embed.verify(d)


def test_fetch_writes_pinned_files_at_the_revision_and_leaves_nothing_on_mismatch(tmp_path, monkeypatch):
    body = {"onnx/model.onnx": b"weights", "tokenizer.json": b"{}"}
    d = pinned(tmp_path, monkeypatch, body)
    urls = []

    def opener(url):
        urls.append(url)
        return io.BytesIO(body[url.split(f"/resolve/{embed.REVISION}/", 1)[1]])

    embed.fetch(d, opener)
    assert (d / "tokenizer.json").read_bytes() == b"{}" and len(urls) == 2
    assert all(f"huggingface.co/{embed.REPO}/resolve/{embed.REVISION}/" in u for u in urls)
    embed.fetch(d, opener)
    assert len(urls) == 2  # already pinned: nothing fetched again
    (d / "tokenizer.json").unlink()
    body["tokenizer.json"] = b"tampered"
    with pytest.raises(ValueError, match="not the pinned"):
        embed.fetch(d, opener)
    assert not (d / "tokenizer.json").exists() and not (d / "tokenizer.json.part").exists()


def test_the_real_pins_name_the_chosen_revision():
    assert embed.REPO == "Snowflake/snowflake-arctic-embed-m-v2.0"
    assert embed.REVISION == "95c2741480856aa9666782eb4afe11959938017f"
    assert set(embed.FILES) == {"onnx/model.onnx", "tokenizer.json"}
    assert embed.QUERY_PREFIX == "query: "
