"""The model weights this system uses, pinned to exact Hugging Face commits."""

from __future__ import annotations

from typing import NamedTuple


class ModelRef(NamedTuple):
    repo: str
    revision: str


EMBEDDING_MODEL = ModelRef("BAAI/bge-small-en-v1.5", "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a")
EMBEDDING_DIMENSIONS = 384
CHAT_MODELS = {
    "TinyLlama": ModelRef("TinyLlama/TinyLlama-1.1B-Chat-v1.0", "fe8a4ea1ffedaf415f4da2f062534de366a451e6"),
    "Qwen": ModelRef("Qwen/Qwen2.5-1.5B-Instruct", "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"),
}


def torch_device() -> str:
    import torch  # only the ML image installs torch

    if torch.cuda.is_available():
        return "cuda"
    return "cpu"
