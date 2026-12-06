"""Sentence embeddings with the query/passage prefixes each model was trained with (e5 models need them)."""
import numpy as np

from .config import EMBED_MODEL

MAX_TOKENS = 512  # what sentence-transformers truncated these models at
BATCH = 16

# The models OnnxEncoder is right for: mean pooling over the model's single onnx/model.onnx. A model that pools differently (bge-m3
# takes the CLS token and keeps its weights in a second file) would embed wrongly without an error, so it is not listed.
PREFIXES = {  # model -> (query prefix, passage prefix)
    "intfloat/multilingual-e5-base": ("query: ", "passage: "),
    "intfloat/multilingual-e5-small": ("query: ", "passage: "),
}
# model -> commit of its Hugging Face repository, so an upstream re-export cannot change vectors under the stored ones. The signature
# (ingest.py) hashes the model name, not this: moving a revision means bumping CHUNKER_VERSION so every repository re-embeds.
REVISIONS = {
    "intfloat/multilingual-e5-base": "d128750597153bb5987e10b1c3493a34e5a4502a",
    "intfloat/multilingual-e5-small": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
}


class OnnxEncoder:
    """The model's own ONNX export on the CPU, no torch: tokenize, run, mean-pool over real tokens, unit length.
    Gives the vectors sentence-transformers gave (cosine >= 0.99995 against stored e5-small vectors)."""

    def __init__(self, name):
        import onnxruntime  # imported late: loading it is most of the start-up time
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        revision = REVISIONS[name]
        self._tokenizer = Tokenizer.from_file(hf_hub_download(name, "onnx/tokenizer.json", revision=revision))
        self._tokenizer.enable_truncation(max_length=MAX_TOKENS)
        self._tokenizer.enable_padding()  # to the longest text of the batch
        self._session = onnxruntime.InferenceSession(hf_hub_download(name, "onnx/model.onnx", revision=revision),
                                                     providers=["CPUExecutionProvider"])
        self._takes_token_types = "token_type_ids" in {i.name for i in self._session.get_inputs()}

    def encode(self, texts):
        batches = []
        for start in range(0, len(texts), BATCH):
            encoded = self._tokenizer.encode_batch(texts[start:start + BATCH])
            ids = np.array([e.ids for e in encoded], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask}
            if self._takes_token_types:
                feed["token_type_ids"] = np.zeros_like(ids)
            hidden = self._session.run(None, feed)[0]
            weights = mask[..., None].astype(np.float32)
            pooled = (hidden * weights).sum(axis=1) / weights.sum(axis=1)
            batches.append(pooled / np.linalg.norm(pooled, axis=1, keepdims=True))
        return np.vstack(batches)


class Embedder:
    def __init__(self, model=EMBED_MODEL, loader=OnnxEncoder):
        if model not in PREFIXES:
            raise ValueError(f"unknown embedding model {model!r}; known: {sorted(PREFIXES)}")
        self.model_name = model
        self._query, self._passage = PREFIXES[model]
        self._loader, self._model = loader, None

    def _encode(self, texts):
        if self._model is None:
            self._model = self._loader(self.model_name)
        return [v.tolist() for v in self._model.encode(texts)]

    def embed_passages(self, texts):
        return self._encode([self._passage + t for t in texts]) if texts else []

    def embed_query(self, question):
        return self._encode([self._query + question])[0]
