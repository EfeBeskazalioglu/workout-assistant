"""Put the chunks and their vectors into the database: python load_knowledge.py
Safe to run on every start: it writes only when something changed."""
from database import SessionLocal
from knowledge import load_vectors, store_chunks

if __name__ == "__main__":
    chunks, vectors = load_vectors()
    with SessionLocal() as session:
        written = store_chunks(session, chunks, vectors)
    print(f"knowledge: {len(chunks)} chunks {'written' if written else 'already there'}")
