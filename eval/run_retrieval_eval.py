"""Does the search find the right paper? python -m eval.run_retrieval_eval

Compares two chunk sizes. Calls only the embedding API, not the LLM. Vectors are kept in
eval/.cache, so a second run embeds nothing again. Copy the output to eval/retrieval_results.md."""
import json
from pathlib import Path

import numpy as np

from config import settings
from embedding import Embedder
from eval.knowledge_cases import CASES
from eval.retrieval_metrics import hit_at_k
from knowledge import digest, make_chunks, rank, save_vectors, text_to_embed

SIZES = (150, 350)
CACHE = Path(__file__).parent / ".cache"


def cached_vectors(embedder: Embedder, max_words: int):
    chunks, path = make_chunks(max_words), CACHE / f"chunks-{max_words}.npz"
    if path.exists():
        with np.load(path) as file:
            if str(file["digest"]) == digest(chunks):
                return chunks, file["vectors"].astype(np.float32)
    vectors = np.asarray(embedder.embed([text_to_embed(c) for c in chunks]), dtype=np.float32)
    save_vectors(path, chunks, vectors, max_words)
    return chunks, vectors


def cached_questions(embedder: Embedder, questions: list[str]) -> dict[str, list[float]]:
    path = CACHE / "questions.json"
    known = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if missing := [q for q in questions if q not in known]:
        known.update(zip(missing, embedder.embed(missing)))
        path.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")
    return known


def main() -> None:
    CACHE.mkdir(exist_ok=True)
    token = settings.cloudflare_api_token
    embedder = Embedder(settings.cloudflare_account_id, token and token.get_secret_value(), timeout=60)
    cases = [c for c in CASES if c["kind"] in ("answer", "no answer")]
    questions = cached_questions(embedder, [c["question"] for c in cases])
    for size in SIZES:
        chunks, vectors = cached_vectors(embedder, size)
        print(f"\n## Up to {size} words per chunk ({len(chunks)} chunks)\n")
        print("| Question | Hit@3 | Best score | First 3 results |\n|---|---|---|---|")
        hits, best = [], {"answer": [], "no answer": []}
        for case in cases:
            order, scores = rank(vectors, questions[case["question"]])
            found = [chunks[i].source_id for i in order[:3]]
            best[case["kind"]].append(float(scores[order[0]]))
            mark = "-"
            if case["kind"] == "answer":
                hits.append(hit_at_k(found, case["sources"]))
                mark = "yes" if hits[-1] else "**no**"
            print(f"| {case['id']} | {mark} | {scores[order[0]]:.3f} | {', '.join(found)} |")
        print(f"\nHit@3: {sum(hits)}/{len(hits)}. Best score with an answer: {min(best['answer']):.3f} to "
              f"{max(best['answer']):.3f}; without: {min(best['no answer']):.3f} to {max(best['no answer']):.3f}.")


if __name__ == "__main__":
    main()
