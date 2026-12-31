"""In-process BGE encoder. Needs the ML image (torch and baked-in weights)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator

import numpy as np
import torch
from transformers import AutoModel, AutoTokenizer

from rcc_graph.batching import batches
from rcc_graph.embedding import Vector, query_text
from rcc_graph.models import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL, torch_device

_WINDOW = 384  # tokens per window
_STRIDE = 348  # overlap keeps context across window edges


class BgeEncoder:
    def __init__(self) -> None:
        repo, revision = EMBEDDING_MODEL
        self._device = torch_device()
        self._tokenizer = AutoTokenizer.from_pretrained(repo, revision=revision, use_fast=True)
        self._model = AutoModel.from_pretrained(repo, revision=revision, use_safetensors=True).to(self._device).eval()
        if self._model.config.hidden_size != EMBEDDING_DIMENSIONS:
            raise RuntimeError(f"{repo} does not produce {EMBEDDING_DIMENSIONS}-dimensional vectors")

    def embed_query(self, question: str) -> Vector:
        return next(self.encode([("query", query_text(question))]))[1]

    def encode(self, pairs: Iterable[tuple[str, str]]) -> Iterator[tuple[str, Vector]]:
        """One unit vector per ID. Long text is split into windows whose vectors are averaged."""
        for chunk in batches(pairs, 100):
            token_lists = self._tokenizer(
                [text for _, text in chunk], add_special_tokens=False, truncation=False, verbose=False
            )["input_ids"]
            windows: list[tuple[str, list[int]]] = []
            for (uid, _), tokens in zip(chunk, token_lists, strict=True):
                for start in range(0, len(tokens), _STRIDE):
                    windows.append((uid, tokens[start : start + _WINDOW]))
                    if start + _WINDOW >= len(tokens):
                        break
            sums: dict[str, np.ndarray] = defaultdict(lambda: np.zeros(EMBEDDING_DIMENSIONS, dtype=np.float32))
            by_length = sorted(windows, key=lambda window: len(window[1]))
            for group in batches(by_length, 48 if self._device == "cuda" else 12):
                for (uid, _), vector in zip(group, self._forward([tokens for _, tokens in group]), strict=True):
                    sums[uid] += vector
            for uid, total in sums.items():
                size = float(np.linalg.norm(total))
                if not np.isfinite(size) or size < 1e-8:
                    raise ValueError(f"Invalid embedding for {uid}")
                yield uid, (total / size).tolist()

    @torch.inference_mode()
    def _forward(self, token_lists: list[list[int]]) -> np.ndarray:
        encoded = self._tokenizer.pad(
            {"input_ids": [self._tokenizer.build_inputs_with_special_tokens(tokens) for tokens in token_lists]},
            padding=True,
            return_attention_mask=True,
            return_tensors="pt",
        )
        hidden = self._model(**encoded.to(self._device)).last_hidden_state[:, 0].float()
        vectors: np.ndarray = torch.nn.functional.normalize(hidden, dim=1).cpu().numpy()
        return vectors
