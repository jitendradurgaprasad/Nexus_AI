from __future__ import annotations

from io import BytesIO
from pathlib import Path
import re
from typing import Any

import chromadb
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings
import httpx
from pypdf import PdfReader
from docx import Document as DocxDocument
from rank_bm25 import BM25Okapi

from .config import settings

SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".txt",
    ".md",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".json",
    ".csv",
    ".yaml",
    ".yml",
    ".html",
}


class OllamaEmbeddingFunction(EmbeddingFunction[Documents]):
    """Embedding function backed by local Ollama /api/embeddings."""

    def __init__(self, model: str, base_url: str):
        self.model = model
        self.base_url = base_url.rstrip("/")

    def __call__(self, input: Documents) -> Embeddings:
        embeddings: Embeddings = []
        with httpx.Client(timeout=60.0) as client:
            for text in input:
                resp = client.post(
                    f"{self.base_url}/api/embeddings",
                    json={"model": self.model, "prompt": text},
                )
                resp.raise_for_status()
                embeddings.append(resp.json()["embedding"])
        return embeddings


_chroma_client: chromadb.PersistentClient | None = None


def get_chroma_client() -> chromadb.PersistentClient:
    global _chroma_client
    if _chroma_client is None:
        settings.chroma_dir.mkdir(parents=True, exist_ok=True)
        _chroma_client = chromadb.PersistentClient(path=str(settings.chroma_dir))
    return _chroma_client


def _get_embedding_fn():
    if settings.embedding_model:
        return OllamaEmbeddingFunction(settings.embedding_model, settings.ollama_url)
    return None  # Uses ChromaDB's built-in ONNX DefaultEmbeddingFunction


def get_user_collection(user_id: int):
    client = get_chroma_client()
    kwargs: dict[str, Any] = {
        "name": f"nexus_user_{user_id}",
        "metadata": {"hnsw:space": "cosine"},
    }
    emb_fn = _get_embedding_fn()
    if emb_fn is not None:
        kwargs["embedding_function"] = emb_fn
    return client.get_or_create_collection(**kwargs)


def extract_text(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"Unsupported file type '{ext}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    if ext == ".pdf":
        reader = PdfReader(BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n\n".join(p.strip() for p in pages if p.strip())

    if ext == ".docx":
        doc = DocxDocument(BytesIO(data))
        paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        return "\n\n".join(paras)

    return data.decode("utf-8", errors="replace")


def chunk_text(text: str, chunk_size: int = 800, overlap: int = 150) -> list[str]:
    cleaned = re.sub(r"\r\n?", "\n", text).strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    while start < len(cleaned):
        end = min(start + chunk_size, len(cleaned))
        if end < len(cleaned):
            # Try to break at a paragraph or sentence boundary
            split_at = cleaned.rfind("\n\n", start + chunk_size // 2, end)
            if split_at == -1:
                split_at = cleaned.rfind("\n", start + chunk_size // 2, end)
            if split_at == -1:
                split_at = cleaned.rfind(". ", start + chunk_size // 2, end)
            if split_at != -1:
                end = split_at + 1

        chunk = cleaned[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(cleaned):
            break
        start = max(end - overlap, start + 1)

    return chunks


def index_document(user_id: int, document_id: int, filename: str, text: str) -> int:
    chunks = chunk_text(text)
    if not chunks:
        return 0

    collection = get_user_collection(user_id)
    ids = [f"doc_{document_id}_chunk_{i}" for i in range(len(chunks))]
    metadatas = [
        {"document_id": document_id, "filename": filename, "chunk_index": i}
        for i in range(len(chunks))
    ]
    collection.upsert(ids=ids, documents=chunks, metadatas=metadatas)
    return len(chunks)


def delete_document_chunks(user_id: int, document_id: int) -> None:
    collection = get_user_collection(user_id)
    collection.delete(where={"document_id": document_id})


def _tokenize(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def hybrid_search(user_id: int, query: str, top_k: int = 5) -> list[dict[str, Any]]:
    """Combine vector similarity (ChromaDB) and keyword matching (BM25) via Reciprocal Rank Fusion."""
    collection = get_user_collection(user_id)
    total_count = collection.count()
    if total_count == 0:
        return []

    n_results = min(top_k * 3, total_count)
    vec_res = collection.query(
        query_texts=[query],
        n_results=n_results,
        include=["documents", "metadatas", "distances"],
    )

    vec_ids = vec_res["ids"][0] if vec_res["ids"] else []
    rrf_scores: dict[str, float] = {}
    doc_map: dict[str, tuple[str, dict[str, Any]]] = {}

    k_rrf = 60.0
    for rank, cid in enumerate(vec_ids):
        rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (k_rrf + rank + 1)
        doc_map[cid] = (vec_res["documents"][0][rank], vec_res["metadatas"][0][rank])

    # BM25 keyword pass over user's chunks
    all_items = collection.get(include=["documents", "metadatas"])
    all_ids = all_items.get("ids") or []
    all_docs = all_items.get("documents") or []
    all_metas = all_items.get("metadatas") or []

    if all_ids:
        tokenized_corpus = [_tokenize(d) for d in all_docs]
        bm25 = BM25Okapi(tokenized_corpus)
        q_tokens = _tokenize(query)
        if q_tokens:
            bm25_scores = bm25.get_scores(q_tokens)
            ranked_bm25 = sorted(
                range(len(all_ids)), key=lambda idx: bm25_scores[idx], reverse=True
            )[:n_results]
            for rank, idx in enumerate(ranked_bm25):
                if bm25_scores[idx] <= 0:
                    continue
                cid = all_ids[idx]
                rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (k_rrf + rank + 1)
                if cid not in doc_map:
                    doc_map[cid] = (all_docs[idx], all_metas[idx])

    top_ids = sorted(rrf_scores.keys(), key=lambda cid: rrf_scores[cid], reverse=True)[:top_k]

    results: list[dict[str, Any]] = []
    for idx, cid in enumerate(top_ids, start=1):
        content, meta = doc_map[cid]
        results.append(
            {
                "index": idx,
                "document_id": meta.get("document_id"),
                "filename": meta.get("filename", "unknown"),
                "chunk_index": meta.get("chunk_index", 0),
                "snippet": content[:320] + ("..." if len(content) > 320 else ""),
                "content": content,
                "score": round(rrf_scores[cid], 4),
            }
        )
    return results
