"""Optional searchable PDFs: one SourceBlock per chunk, each citing its page."""

from __future__ import annotations

import hashlib
import io
from collections.abc import Mapping

from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.text import safe


def add_pdfs(graph: KnowledgeGraph, uploads: Mapping[str, bytes]) -> None:
    graph.domain = "Company"
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1040, chunk_overlap=100, separators=["\n\n", "\n", ". ", " ", ""]
    )
    for filename, raw in uploads.items():
        if not filename.lower().endswith(".pdf"):
            raise ValueError(f"Not a PDF: {filename}")
        doc_key = hashlib.sha256(raw).hexdigest()[:14]
        graph.ref = f"PDF.{doc_key}"
        document = graph.node("Document", safe(filename, 130) or f"PDF {doc_key}", key=doc_key)
        for page_number, page in enumerate(PdfReader(io.BytesIO(raw)).pages, 1):
            content = page.extract_text() or ""
            if not content.strip():
                graph.logs["PDF pages needing OCR"] += 1
                continue
            for part, chunk in enumerate(splitter.split_text(content), 1):
                graph.ref = f"PDF.{doc_key}.P{page_number}.C{part}"
                text = safe(chunk, 1150)
                block = graph.node(
                    "SourceBlock",
                    f"PDF {doc_key} · page {page_number} · part {part}",
                    key=graph.ref,
                    excerpt=text,
                    page=page_number,
                )
                graph.edge(document, "HAS_BLOCK", block)
                graph.task("prose", document, text)
