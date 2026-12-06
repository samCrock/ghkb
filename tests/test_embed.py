import os

import numpy as np
import pytest

from ghkb.config import EMBED_MODEL
from ghkb.embed import PREFIXES, REVISIONS, Embedder


class FakeModel:
    def __init__(self):
        self.seen = []

    def encode(self, texts, **kwargs):
        self.seen.extend(texts)
        return [np.array([float(len(t)), 1.0]) for t in texts]


def make(model="intfloat/multilingual-e5-base"):
    fake, loads = FakeModel(), []

    def loader(name):
        loads.append(name)
        return fake

    return Embedder(model, loader=loader), fake, loads


def test_the_model_loads_lazily_and_only_once():
    e, _, loads = make()
    assert loads == []
    e.embed_query("q")
    e.embed_passages(["a"])
    assert loads == ["intfloat/multilingual-e5-base"]


def test_e5_models_get_their_query_and_passage_prefixes():
    e, fake, _ = make()
    assert e.embed_passages(["a", "bb"]) == [[10.0, 1.0], [11.0, 1.0]]  # "passage: a" is 10 characters
    e.embed_query("hi")
    assert fake.seen == ["passage: a", "passage: bb", "query: hi"]


def test_an_unknown_model_is_rejected_with_the_known_ones_listed():
    with pytest.raises(ValueError, match="multilingual-e5-base"):
        Embedder("some/other-model")


def test_a_model_the_encoder_cannot_pool_is_not_offered():
    with pytest.raises(ValueError):
        Embedder("BAAI/bge-m3")  # CLS pooling and external weights: OnnxEncoder would embed it wrongly


def test_every_model_has_a_pinned_revision_and_the_default_is_one_of_them():
    assert set(REVISIONS) == set(PREFIXES) and EMBED_MODEL in REVISIONS
    assert all(len(r) == 40 and set(r) <= set("0123456789abcdef") for r in REVISIONS.values())


def test_no_passages_never_loads_the_model():
    e, _, loads = make()
    assert e.embed_passages([]) == [] and loads == []


class _Enc:
    def __init__(self, ids, width):
        self.ids = ids + [0] * (width - len(ids))
        self.attention_mask = [1] * len(ids) + [0] * (width - len(ids))


class StubTokenizer:
    """Each word is a token whose id is the number the word spells; pads with id 0 to the longest text, like enable_padding()."""

    def encode_batch(self, texts):
        rows = [[int(w) for w in t.split()] for t in texts]
        return [_Enc(r, max(map(len, rows))) for r in rows]


class StubSession:
    """Token id n becomes the vector [n, 1]; the pad id 0 becomes [1000, 1000], which wrecks any pooling that counts pads."""

    def __init__(self):
        self.feeds = []

    def run(self, _outputs, feed):
        self.feeds.append(feed)
        ids = feed["input_ids"]
        hidden = np.stack([ids, np.ones_like(ids)], axis=-1).astype(np.float32)
        hidden[ids == 0] = 1000.0
        return [hidden]


def onnx_encoder(takes_token_types=False):
    from ghkb.embed import OnnxEncoder

    enc = object.__new__(OnnxEncoder)  # skip __init__: it downloads the model
    enc._tokenizer, enc._session, enc._takes_token_types = StubTokenizer(), StubSession(), takes_token_types
    return enc


def unit(*v):
    v = np.array(v, dtype=np.float32)
    return v / np.linalg.norm(v)


def test_the_onnx_encoder_keeps_input_order_across_batches():
    enc = onnx_encoder()
    texts = [str(n) for n in range(1, 40)]  # 39 texts: three batches of at most BATCH
    out = enc.encode(texts)
    assert len(enc._session.feeds) == 3 and out.shape == (39, 2)
    assert all(np.allclose(out[i], unit(i + 1, 1), atol=1e-6) for i in range(39))


def test_padding_does_not_change_a_texts_vector():
    enc = onnx_encoder()
    alone = enc.encode(["5"])[0]
    padded = enc.encode(["1 2 3 4", "5"])[1]
    assert np.allclose(alone, padded, atol=1e-6) and abs(np.linalg.norm(padded) - 1) < 1e-6


def test_token_type_ids_are_sent_only_to_models_that_take_them():
    with_types, without = onnx_encoder(True), onnx_encoder(False)
    with_types.encode(["1 2"]), without.encode(["1 2"])
    assert "token_type_ids" in with_types._session.feeds[0] and not (with_types._session.feeds[0]["token_type_ids"] != 0).any()
    assert "token_type_ids" not in without._session.feeds[0]


live = pytest.mark.skipif(not os.environ.get("GHKB_LIVE_TESTS"), reason="set GHKB_LIVE_TESTS=1 to download the ~465 MB ONNX model and run it")


@live
def test_the_default_onnx_encoder_gives_unit_vectors_that_rank_by_meaning():
    e = Embedder("intfloat/multilingual-e5-small")
    query = np.array(e.embed_query("render a video from HTML"))
    near, far = (np.array(v) for v in e.embed_passages(["Write HTML, then render it to a video file", "A recipe for tomato soup"]))
    assert query.shape == (384,) and abs(np.linalg.norm(query) - 1) < 1e-4
    assert query @ near > query @ far
