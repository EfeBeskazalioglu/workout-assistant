"""Turns text into vectors with bge-m3 on Cloudflare Workers AI. It handles Turkish questions
about English text, and needs no torch, which would not fit in Render's 512 MB."""
import httpx

MODEL = "@cf/baai/bge-m3"
DIMENSIONS = 1024
BATCH = 50


class EmbeddingError(RuntimeError):
    """The embedding service is not set up, can't be reached or gave no usable answer."""


class Embedder:
    def __init__(self, account_id: str | None, api_token: str | None, timeout: float = 15,
                 transport: httpx.BaseTransport | None = None):
        self.ready = bool(account_id and api_token)
        self.client = httpx.Client(
            base_url=f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/",
            headers={"Authorization": f"Bearer {api_token}"}, timeout=timeout, transport=transport,
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        """One vector per text, in the same order. Raises EmbeddingError."""
        if not self.ready:
            raise EmbeddingError("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are not set")
        vectors = []
        for start in range(0, len(texts), BATCH):
            batch = texts[start:start + BATCH]
            try:
                response = self.client.post(MODEL, json={"text": batch})
                response.raise_for_status()
                found = response.json()["result"]["data"]
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                # Only the kind of error: the message has the account id in its URL
                status = f" {e.response.status_code}" if isinstance(e, httpx.HTTPStatusError) else ""
                raise EmbeddingError(f"embedding failed: {type(e).__name__}{status}") from None
            if len(found) != len(batch) or any(len(v) != DIMENSIONS for v in found):
                raise EmbeddingError("embedding failed: wrong number or size of vectors")
            vectors += found
        return vectors
