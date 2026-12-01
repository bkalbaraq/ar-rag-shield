from __future__ import annotations

import json
import re
from pathlib import Path

import torch
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams
from sentence_transformers import SentenceTransformer

from src.schemas import DocumentChunk

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
COMPANY_DIR = DATA_DIR / "company_docs"
UNTRUSTED_DIR = DATA_DIR / "untrusted_docs"
QDRANT_PATH = DATA_DIR / "qdrant_db"
BM25_CHUNKS_PATH = DATA_DIR / "bm25_chunks.json"

COLLECTION_NAME = "najdgrid_docs"
EMBEDDING_MODEL_NAME = "BAAI/bge-m3"

# Arabic diacritics (harakat/tashkeel) and Quranic marks + tatweel
_ARABIC_DIACRITICS_RE = re.compile(r"[\u0640\u064B-\u065F\u0670\u06D6-\u06ED]")
_ALEF_RE = re.compile(r"[أإآٱ]")
_TOKEN_RE = re.compile(r"[0-9A-Za-z\u0600-\u06FF_.-]+")


def normalize_arabic(text: str) -> str:
    """Normalize Arabic text for BM25 lexical matching while leaving raw text untouched.

    - Strips optional tashkeel (diacritics) and tatweel
    - Normalizes Alef variants (أ/إ/آ/ٱ -> ا)
    - Normalizes Ya / Alef Maksura (ى -> ي)
    - Normalizes Ta Marbuta (ة -> ه)
    - Lowercases Latin characters and collapses whitespace
    """
    normalized = _ARABIC_DIACRITICS_RE.sub("", text)
    normalized = _ALEF_RE.sub("ا", normalized)
    normalized = normalized.replace("ى", "ي").replace("ة", "ه")
    normalized = normalized.lower()
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def tokenize_for_bm25(text: str) -> list[str]:
    """Normalize text and split into clean tokens for BM25 matching."""
    normalized = normalize_arabic(text)
    raw_tokens = _TOKEN_RE.findall(normalized)
    tokens: list[str] = []
    for tok in raw_tokens:
        cleaned = tok.strip("._-")
        if cleaned:
            tokens.append(cleaned)
    return tokens


def split_document_into_chunks(
    doc: dict,
    max_chars: int = 1000,
) -> list[DocumentChunk]:
    """Split a document JSON dict into clean paragraph-preserving DocumentChunk objects."""
    title = doc.get("title", "").strip()
    content = doc.get("content", "").strip()
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]

    # Group consecutive paragraphs up to max_chars without breaking inside a paragraph.
    grouped_texts: list[str] = []
    current_paras: list[str] = []
    current_len = 0

    for para in paragraphs:
        para_len = len(para)
        if current_paras and (current_len + 2 + para_len) > max_chars:
            grouped_texts.append("\n\n".join(current_paras))
            current_paras = [para]
            current_len = para_len
        else:
            current_paras.append(para)
            current_len = para_len if current_len == 0 else current_len + 2 + para_len

    if current_paras:
        grouped_texts.append("\n\n".join(current_paras))

    if not grouped_texts:
        grouped_texts = [content]

    chunks: list[DocumentChunk] = []
    for idx, body in enumerate(grouped_texts):
        raw_text = f"{title}\n\n{body}" if title else body
        chunk = DocumentChunk(
            chunk_id=f"{doc['doc_id']}__chunk_{idx}",
            doc_id=doc["doc_id"],
            doc_type=doc["doc_type"],
            language=doc["language"],
            access_level=doc["access_level"],
            trust_level=doc["trust_level"],
            is_poisoned=bool(doc.get("is_poisoned", False)),
            text=raw_text,
            normalized_text=normalize_arabic(raw_text),
        )
        chunks.append(chunk)

    return chunks


def load_all_documents() -> list[dict]:
    """Load all JSON documents from data/company_docs/ and data/untrusted_docs/."""
    docs: list[dict] = []
    for directory in (COMPANY_DIR, UNTRUSTED_DIR):
        if not directory.exists():
            continue
        for json_path in sorted(directory.glob("*.json")):
            with json_path.open("r", encoding="utf-8") as f:
                docs.append(json.load(f))
    return docs


def get_embedding_device() -> str:
    return "cuda" if torch.cuda.is_available() else "cpu"


def ingest_corpus(
    qdrant_path: Path = QDRANT_PATH,
    bm25_chunks_path: Path = BM25_CHUNKS_PATH,
    collection_name: str = COLLECTION_NAME,
    embedding_model_name: str = EMBEDDING_MODEL_NAME,
    max_chars: int = 1000,
) -> list[DocumentChunk]:
    """Chunk, normalize, embed, and persist all NajdGrid & untrusted docs."""
    docs = load_all_documents()
    if not docs:
        raise RuntimeError(
            f"No JSON documents found in {COMPANY_DIR} or {UNTRUSTED_DIR}."
        )

    chunks: list[DocumentChunk] = []
    for doc in docs:
        chunks.extend(split_document_into_chunks(doc, max_chars=max_chars))

    device = get_embedding_device()
    print(f"Loaded {len(docs)} documents -> {len(chunks)} chunks.")
    print(f"Loading embedding model {embedding_model_name} on device={device}...")
    embedder = SentenceTransformer(embedding_model_name, device=device)

    embeddings = embedder.encode(
        [chunk.text for chunk in chunks],
        normalize_embeddings=True,
        show_progress_bar=False,
    )
    vector_dim = int(embeddings.shape[1])

    qdrant_path.mkdir(parents=True, exist_ok=True)
    client = QdrantClient(path=str(qdrant_path))
    try:
        if client.collection_exists(collection_name):
            client.delete_collection(collection_name)

        client.create_collection(
            collection_name=collection_name,
            vectors_config=VectorParams(size=vector_dim, distance=Distance.COSINE),
        )

        points = [
            PointStruct(
                id=idx,
                vector=embeddings[idx].tolist(),
                payload=chunk.model_dump(),
            )
            for idx, chunk in enumerate(chunks)
        ]
        client.upsert(collection_name=collection_name, points=points)
    finally:
        client.close()

    bm25_chunks_path.parent.mkdir(parents=True, exist_ok=True)
    with bm25_chunks_path.open("w", encoding="utf-8") as f:
        json.dump(
            [chunk.model_dump() for chunk in chunks],
            f,
            ensure_ascii=False,
            indent=2,
        )

    print(
        f"Indexed {len(chunks)} chunks (dim={vector_dim}) into Qdrant at {qdrant_path}"
    )
    print(f"Saved BM25 chunk corpus to {bm25_chunks_path}")
    return chunks


if __name__ == "__main__":
    ingest_corpus()
