import os
import re

import httpx
import numpy as np
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

import knowledge
from database import Base, KnowledgeChunkDB
from embedding import BATCH, DIMENSIONS, Embedder, EmbeddingError
from eval.knowledge_cases import CASES
from eval.retrieval_metrics import hit_at_k
from fetch_sources import PAPERS, TECHNIQUES, clean, to_markdown
from knowledge import Chunk, chunk_section, load_sources, load_vectors, make_chunks, save_vectors, search, store_chunks


def vector(*first: float) -> list[float]:
    return [*first, *[0.0] * (DIMENSIONS - len(first))]


CHUNKS = [Chunk("a", "Rest", "rest text"), Chunk("b", "Sleep", "sleep text"), Chunk("c", "Load", "load text")]
VECTORS = np.array([vector(1, 0), vector(1, 1), vector(0, 1)], dtype=np.float32)


@pytest.fixture(params=["sqlite", "postgresql"])
def session(request, monkeypatch):
    """The same tests on both databases, because each has its own search. CI sets TEST_POSTGRES_URL."""
    url = "sqlite://" if request.param == "sqlite" else os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is not set")
    monkeypatch.setattr(knowledge, "text_to_embed", lambda chunk: chunk.text)  # these papers do not exist
    engine = create_engine(url)
    if request.param == "postgresql":
        with engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine, tables=[KnowledgeChunkDB.__table__])
    with sessionmaker(bind=engine)() as session:
        yield session
        session.rollback()
    Base.metadata.drop_all(engine, tables=[KnowledgeChunkDB.__table__])
    engine.dispose()


def test_search_returns_the_closest_first(session):
    store_chunks(session, CHUNKS, VECTORS)
    hits = search(session, vector(1, 0.1), limit=2)
    assert [h.source_id for h in hits] == ["a", "b"]
    assert hits[0].score == pytest.approx(0.995, abs=0.001)
    assert (hits[0].section, hits[0].text) == ("Rest", "rest text")


def test_search_leaves_out_results_below_the_threshold(session):
    store_chunks(session, CHUNKS, VECTORS)
    assert [h.source_id for h in search(session, vector(1, 0), min_score=0.9)] == ["a"]
    assert search(session, vector(-1, 0), min_score=0.1) == []


def test_search_in_an_empty_table(session):
    assert search(session, vector(1)) == []


def test_store_writes_only_when_something_changed(session):
    assert store_chunks(session, CHUNKS, VECTORS)
    assert not store_chunks(session, CHUNKS, VECTORS)
    assert store_chunks(session, CHUNKS, VECTORS * 2)          # other vectors, same texts
    assert store_chunks(session, CHUNKS[:2], VECTORS[:2])
    assert session.query(KnowledgeChunkDB).count() == 2


def test_chunks_are_whole_sentences_within_the_limit():
    paragraphs = ("One two three. Four five six.", "Seven eight (Smith et al. Nine) ten.")
    assert chunk_section(paragraphs, 6) == ["One two three. Four five six.", "Seven eight (Smith et al. Nine) ten."]
    assert chunk_section(("A sentence that is far too long.",), 3) == ["A sentence that is far too long."]


@pytest.mark.parametrize("max_words", [150, 350])
def test_chunks_keep_all_text_of_the_papers(max_words):
    words = " ".join(c.text for c in make_chunks(max_words)).split()
    assert words == " ".join(p for s in load_sources().values() for _, ps in s.sections for p in ps).split()


def test_vectors_file_is_refused_after_a_text_change(tmp_path, monkeypatch):
    chunks = make_chunks(350)
    path = tmp_path / "vectors.npz"
    save_vectors(path, chunks, np.ones((len(chunks), 2)), 350)
    assert load_vectors(path)[0] == chunks
    monkeypatch.setattr(knowledge, "make_chunks", lambda n: chunks[1:])
    with pytest.raises(ValueError, match="build_knowledge"):
        load_vectors(path)


@pytest.mark.skipif(not knowledge.VECTORS.exists(), reason="sources/vectors.npz is not made yet")
def test_committed_vectors_fit_the_papers():
    chunks, vectors = load_vectors()
    assert vectors.shape == (len(chunks), DIMENSIONS)


def test_every_paper_has_licence_link_and_changes():
    assert set(load_sources()) == set(PAPERS)
    for source in load_sources().values():
        assert re.fullmatch(r"CC BY \d\.\d", source.license)
        assert source.url.startswith("https://doi.org/10.") and source.authors
        assert "\nchanges: Shortened" in (knowledge.SOURCES / f"{source.id}.md").read_text(encoding="utf-8")


def test_papers_do_not_mention_the_techniques_the_coach_must_not_suggest():
    for chunk in make_chunks(350):
        assert not TECHNIQUES.search(chunk.text), chunk


def test_clean_drops_empty_citations_and_whole_sentences_only():
    assert clean("Rest  longer [ , ]. Use drop sets often. Sleep (Smith et al., 2019) helps [ – ].") == (
        "Rest longer. Sleep (Smith et al., 2019) helps.")


def test_a_paper_without_cc_by_is_refused():
    xml = ('<article><front><article-meta><permissions><license>https://creativecommons.org/licenses/by-nc/4.0/'
           '</license></permissions></article-meta></front></article>')
    with pytest.raises(SystemExit, match="no CC BY"):
        to_markdown("x-2020", "PMC1", xml)


def test_the_question_set():
    kinds = [c["kind"] for c in CASES]
    assert {k: kinds.count(k) for k in set(kinds)} == {"answer": 12, "no answer": 4, "pain": 2, "injection": 2}
    assert len({c["id"] for c in CASES}) == 20


@pytest.mark.parametrize("case", [c for c in CASES if c["kind"] == "answer"], ids=lambda c: c["id"])
def test_the_labelled_paper_really_has_the_answer(case):
    assert set(case["sources"]) <= set(PAPERS)
    assert case["proof"] in (knowledge.SOURCES / f"{case['sources'][0]}.md").read_text(encoding="utf-8")


# Remove xfail once hit_at_k is written. A wrong answer fails already now.
@pytest.mark.xfail(raises=NotImplementedError, reason="Efe writes hit_at_k")
@pytest.mark.parametrize("found, expected, hit", [
    (["a", "b", "c"], ["c"], True),
    (["a", "b", "c", "d"], ["d"], False),      # fourth
    (["a", "a", "a"], ["b", "a"], True),       # one of the expected is enough
    (["a", "b", "c"], ["x", "y"], False),
    ([], ["a"], False),
])
def test_hit_at_k(found, expected, hit):
    assert hit_at_k(found, expected) is hit


def fake_api(handler) -> Embedder:
    return Embedder("account", "secret-token", transport=httpx.MockTransport(handler))


def test_embed_sends_batches_and_keeps_the_order():
    sizes = []

    def handler(request):
        texts = httpx.Response(200, content=request.content).json()["text"]
        assert request.headers["Authorization"] == "Bearer secret-token"
        assert request.url.path.endswith("/accounts/account/ai/run/@cf/baai/bge-m3")
        sizes.append(len(texts))
        return httpx.Response(200, json={"result": {"data": [vector(float(t)) for t in texts]}})

    found = fake_api(handler).embed([str(n) for n in range(BATCH + 5)])
    assert [v[0] for v in found] == list(range(BATCH + 5))
    assert sizes == [BATCH, 5]


@pytest.mark.parametrize("response", [
    httpx.Response(429), httpx.Response(200, text="not json"), httpx.Response(200, json={"result": None}),
    httpx.Response(200, json={"result": {"data": [[1.0, 2.0]]}}), httpx.Response(200, json={"result": {"data": []}}),
])
def test_embed_errors_do_not_leak_the_account(response):
    with pytest.raises(EmbeddingError) as error:
        fake_api(lambda request: response).embed(["text"])
    assert "account" not in str(error.value) and "secret-token" not in str(error.value)


def test_embed_timeout_and_missing_key():
    def slow(request):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(EmbeddingError):
        fake_api(slow).embed(["text"])
    with pytest.raises(EmbeddingError, match="not set"):
        Embedder(None, None).embed(["text"])
