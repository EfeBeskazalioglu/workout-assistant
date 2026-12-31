"""The papers the coach may quote: reading, cutting into chunks, storing and searching them."""
import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from database import KnowledgeChunkDB
from fetch_sources import sentences

SOURCES = Path(__file__).parent / "sources"
VECTORS = SOURCES / "vectors.npz"


@dataclass(frozen=True)
class Source:
    id: str
    title: str
    authors: str
    year: str
    url: str
    license: str
    sections: tuple[tuple[str, tuple[str, ...]], ...]  # (heading, paragraphs)


@dataclass(frozen=True)
class Chunk:
    source_id: str
    section: str
    text: str


@dataclass(frozen=True)
class Hit:
    source_id: str
    section: str
    text: str
    score: float  # cosine similarity, 1 = same direction


def read_source(path: Path) -> Source:
    _, head, body = path.read_text(encoding="utf-8").split("---\n", 2)
    meta = dict(line.split(": ", 1) for line in head.strip().splitlines())
    sections = []
    for part in body.split("\n## ")[1:]:
        heading, *paragraphs = [p.strip() for p in part.split("\n\n") if p.strip()]
        sections.append((heading, tuple(paragraphs)))
    return Source(**{k: meta[k] for k in ("id", "title", "authors", "year", "url", "license")}, sections=tuple(sections))


@lru_cache
def load_sources() -> dict[str, Source]:
    return {s.id: s for s in (read_source(p) for p in sorted(SOURCES.glob("*.md")) if p.name != "README.md")}


def chunk_section(paragraphs: tuple[str, ...], max_words: int) -> list[str]:
    """Whole sentences, up to max_words in each chunk. A chunk never crosses a section."""
    chunks, current, count = [], [], 0
    for sentence in (s for p in paragraphs for s in sentences(p)):
        words = len(sentence.split())
        if current and count + words > max_words:
            chunks.append(" ".join(current))
            current, count = [], 0
        current.append(sentence)
        count += words
    return chunks + [" ".join(current)] if current else chunks


def make_chunks(max_words: int) -> list[Chunk]:
    return [
        Chunk(source.id, heading, piece)
        for source in load_sources().values()
        for heading, paragraphs in source.sections
        for piece in chunk_section(paragraphs, max_words)
    ]


def text_to_embed(chunk: Chunk) -> str:
    """With title and heading: a paragraph often does not say what it is about."""
    return f"{load_sources()[chunk.source_id].title}\n{chunk.section}\n{chunk.text}"


def digest(chunks: list[Chunk]) -> str:
    return hashlib.sha256("\n".join(text_to_embed(c) for c in chunks).encode()).hexdigest()


def save_vectors(path: Path, chunks: list[Chunk], vectors, max_words: int) -> None:
    # float16 is a quarter of the size and does not change the order of the results
    np.savez_compressed(path, vectors=np.asarray(vectors, dtype=np.float16), digest=digest(chunks), max_words=max_words)


def load_vectors(path: Path = VECTORS) -> tuple[list[Chunk], np.ndarray]:
    """The chunks and their vectors. Raises ValueError when the texts changed after embedding."""
    with np.load(path) as file:
        chunks, vectors = make_chunks(int(file["max_words"])), file["vectors"].astype(np.float32)
        if str(file["digest"]) != digest(chunks):
            raise ValueError("sources/ changed after its vectors were made: run python build_knowledge.py")
    return chunks, vectors


def store_chunks(session: Session, chunks: list[Chunk], vectors: np.ndarray) -> bool:
    """Make the table hold exactly these chunks. Returns whether anything had to be written."""
    version = hashlib.sha256(digest(chunks).encode() + np.asarray(vectors, dtype=np.float32).tobytes()).hexdigest()
    if session.get_bind().dialect.name == "postgresql":
        # Render can start two copies at once; the second waits here until the first commits
        session.execute(text("SELECT pg_advisory_xact_lock(20261231)"))
    stored = session.scalars(select(KnowledgeChunkDB.version)).all()
    if len(stored) == len(chunks) and set(stored) == {version}:
        return False
    session.query(KnowledgeChunkDB).delete()
    session.add_all(
        KnowledgeChunkDB(source_id=c.source_id, section=c.section, text=c.text, embedding=v.tolist(), version=version)
        for c, v in zip(chunks, vectors, strict=True)
    )
    session.commit()
    return True


def rank(vectors: np.ndarray, query: list[float]) -> tuple[np.ndarray, np.ndarray]:
    """Row numbers from the most to the least similar, and the similarity of every row."""
    query = np.asarray(query, dtype=np.float32)
    scores = vectors @ query / (np.linalg.norm(vectors, axis=1) * np.linalg.norm(query))
    return np.argsort(-scores, kind="stable"), scores


def search(session: Session, query: list[float], limit: int = 3, min_score: float = 0.0) -> list[Hit]:
    """The chunks closest to the query vector, best first. Anything below min_score is left out."""
    if session.get_bind().dialect.name == "postgresql":
        distance = KnowledgeChunkDB.embedding.cosine_distance(query)
        found = [(row, 1 - d) for row, d in session.execute(
            select(KnowledgeChunkDB, distance).order_by(distance).limit(limit))]
    else:  # SQLite has no vector type; for a few hundred rows numpy is fast enough
        rows = session.scalars(select(KnowledgeChunkDB).order_by(KnowledgeChunkDB.id)).all()
        if not rows:
            return []
        order, scores = rank(np.array([r.embedding for r in rows], dtype=np.float32), query)
        found = [(rows[i], float(scores[i])) for i in order[:limit]]
    return [Hit(r.source_id, r.section, r.text, score) for r, score in found if score >= min_score]
