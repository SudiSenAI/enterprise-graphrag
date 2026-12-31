"""Build-time download of the pinned model weights into HF_HOME. Retries resume partial files."""

import sys

from huggingface_hub import snapshot_download
from huggingface_hub.errors import RepositoryNotFoundError, RevisionNotFoundError

from rcc_graph.models import CHAT_MODELS, EMBEDDING_MODEL, ModelRef
from rcc_graph.resilience import RetryPolicy

policy = RetryPolicy(
    "huggingface",
    retry_on=lambda error: not isinstance(error, (RepositoryNotFoundError, RevisionNotFoundError)),
    attempts=8,
    base=5.0,
    cap=60.0,
    deadline=3600.0,
)


def download(reference: ModelRef) -> None:
    print("downloading", reference.repo, reference.revision, flush=True)
    snapshot_download(
        reference.repo,
        revision=reference.revision,
        allow_patterns=["*.safetensors", "*.json", "*.txt", "*.model"],
        ignore_patterns=["onnx/*", "openvino/*"],
    )


chosen = [name.strip() for name in sys.argv[1].split(",") if name.strip()]
for model in [EMBEDDING_MODEL, *(CHAT_MODELS[name] for name in chosen)]:
    policy.call(lambda model=model: download(model))
