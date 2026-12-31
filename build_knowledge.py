"""Embed the chunks and write sources/vectors.npz: python build_knowledge.py
Needed only after a change in sources/ or CHUNK_WORDS. The app and CI read the file, not the API."""
from config import settings
from embedding import Embedder
from knowledge import VECTORS, make_chunks, save_vectors, text_to_embed

CHUNK_WORDS = 150


if __name__ == "__main__":
    token = settings.cloudflare_api_token
    embedder = Embedder(settings.cloudflare_account_id, token and token.get_secret_value(), timeout=60)
    chunks = make_chunks(CHUNK_WORDS)
    save_vectors(VECTORS, chunks, embedder.embed([text_to_embed(c) for c in chunks]), CHUNK_WORDS)
    print(f"{len(chunks)} chunks of up to {CHUNK_WORDS} words written to {VECTORS.name}")
