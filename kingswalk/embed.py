"""Dense retrieval for the procedure eval (unit 18): Snowflake arctic-embed-m-v2.0 as published ONNX on CPU, fetched
at a pinned revision into a git-ignored folder and refused unless every file matches its recorded sha256."""

import argparse
import hashlib
import urllib.request
from collections.abc import Callable
from pathlib import Path

import numpy as np

REPO = "Snowflake/snowflake-arctic-embed-m-v2.0"
REVISION = "95c2741480856aa9666782eb4afe11959938017f"
FILES = {  # sha256 = the Hub's LFS oid at REVISION
    "onnx/model.onnx": "c0c53d7f49a2db60761b92b7bbf5be87a7b3cf5d92dbbd7f1b5028bd5a40aa39",
    "tokenizer.json": "f1cc44ad7faaeec47241864835473fd5403f2da94673f3f764a77ebcb0a803ec",
}
MODEL_DIR = Path(__file__).resolve().parent.parent / "data" / "raw" / "models" / f"arctic-embed-m-v2.0-{REVISION[:12]}"
QUERY_PREFIX = "query: "  # model card: queries only, CLS pooling, L2 normalised
MAX_TOKENS = 8192
BATCH = 8

Embedder = Callable[[list[str], bool], np.ndarray]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verify(d: Path = MODEL_DIR) -> None:
    for name, want in FILES.items():
        p = d / name
        if not p.exists():
            raise FileNotFoundError(f"{p} missing; run python -m kingswalk.embed fetch")
        if (got := _sha256(p)) != want:
            raise ValueError(f"{p} is not the pinned file (sha256 {got[:12]}, want {want[:12]})")


def fetch(d: Path = MODEL_DIR, opener=urllib.request.urlopen) -> None:
    """Downloads each file at REVISION unless already present and pinned; a mismatch leaves nothing behind."""
    for name, want in FILES.items():
        p = d / name
        if p.exists() and _sha256(p) == want:
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        part, h = p.with_suffix(p.suffix + ".part"), hashlib.sha256()
        with opener(f"https://huggingface.co/{REPO}/resolve/{REVISION}/{name}") as r, part.open("wb") as f:
            for block in iter(lambda: r.read(1 << 20), b""):
                h.update(block)
                f.write(block)
        if h.hexdigest() != want:
            part.unlink()
            raise ValueError(f"{name}: downloaded sha256 {h.hexdigest()[:12]} is not the pinned {want[:12]}")
        part.replace(p)


class Arctic:
    """embed(texts, query) -> L2-normalised CLS vectors (n, 768); queries get the model card's prefix."""

    def __init__(self, d: Path = MODEL_DIR):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        verify(d)
        self.tok = Tokenizer.from_file(str(d / "tokenizer.json"))
        self.tok.enable_truncation(MAX_TOKENS)
        self.tok.enable_padding()
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        self.sess = ort.InferenceSession(str(d / "onnx/model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.inputs = [i.name for i in self.sess.get_inputs()]

    def __call__(self, texts: list[str], query: bool) -> np.ndarray:
        out = []
        for i in range(0, len(texts), BATCH):
            enc = self.tok.encode_batch([QUERY_PREFIX + t if query else t for t in texts[i:i + BATCH]])
            feed = {"input_ids": np.array([e.ids for e in enc], np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], np.int64)}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.zeros_like(feed["input_ids"])
            out.append(self.sess.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0][:, 0])
        v = np.concatenate(out)
        return v / np.linalg.norm(v, axis=1, keepdims=True)


class Dense:
    """Cosine ranking of the corpus for a query text; ties keep corpus order."""

    def __init__(self, docs: list[tuple[str, str]], embed: Embedder):
        self.ids, self.embed = [d for d, _ in docs], embed
        self.m = embed([t for _, t in docs], False)

    def scores(self, text: str) -> np.ndarray:
        return self.m @ self.embed([text], True)[0]

    def rank(self, text: str, k: int) -> list[str]:
        return [self.ids[i] for i in np.argsort(-self.scores(text), kind="stable")[:k]]


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.embed")
    p.add_argument("cmd", choices=["fetch", "verify"])
    a = p.parse_args(argv)
    (fetch if a.cmd == "fetch" else verify)()
    print(f"{REPO}@{REVISION[:12]} pinned in {MODEL_DIR}")


if __name__ == "__main__":
    main()
