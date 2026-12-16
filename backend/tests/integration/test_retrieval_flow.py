"""Index small documents, then hybrid retrieval against the Supabase test project.

Same requirements as test_indexing_flow.py. Removes every row and object it creates.
"""

from uuid import UUID, uuid4

import pytest

from app.core.config import RetrievalConfig, Settings
from app.core.documents import DocumentRecord
from app.core.retrieval import RetrievalFilters, RetrievalResult
from app.db.documents import HYBRID_SEARCH, PostgresDocumentRepository, search_params
from app.embedding.fastembed import FastEmbedEmbedder
from app.embedding.reranker import FastEmbedReranker
from app.retrieval.hybrid import HybridRetriever, sort_keyword

pytestmark = pytest.mark.integration

ZEPHYR = "How often is the Zephyr pump serviced?"
E4012 = "What does error E-4012 mean on the pump?"


def stage_ids(result: RetrievalResult, name: str) -> list[UUID]:
    (stage,) = [s for s in result.trace.stages if s.stage == name]
    return [i.chunk_id for i in stage.items]


def all_stage_ids(result: RetrievalResult) -> set[UUID]:
    return {i.chunk_id for s in result.trace.stages for i in s.items}


def test_question_finds_the_right_chunk(
    repo: PostgresDocumentRepository,
    embedder: FastEmbedEmbedder,
    reranker: FastEmbedReranker,
    document: DocumentRecord,
    user_id: UUID,
) -> None:
    retriever = HybridRetriever(embedder, repo, reranker)
    only_doc = RetrievalFilters(document_ids=[document.id])

    result = retriever.retrieve(user_id, ZEPHYR, RetrievalConfig(), only_doc)
    assert 0 < len(result.chunks) <= 5
    assert all(c.document_id == document.id for c in result.chunks)
    best = result.chunks[0]
    assert "Zephyr" in best.text
    assert best.filename == "pump-manual.txt"
    assert best.char_end - best.char_start == len(best.text)
    assert best.token_count > 0
    dense_scores = [i.score for s in result.trace.stages if s.stage == "dense" for i in s.items]
    assert dense_scores == sorted(dense_scores, reverse=True)  # similarity, best first

    # Without a document filter, the user's own document still ranks.
    unfiltered = retriever.retrieve(user_id, ZEPHYR, RetrievalConfig(), RetrievalFilters())
    assert document.id in {c.document_id for c in unfiltered.chunks}


def test_error_code_beats_a_chunk_repeating_pump(
    repo: PostgresDocumentRepository,
    embedder: FastEmbedEmbedder,
    reranker: FastEmbedReranker,
    error_code_document: DocumentRecord,
    user_id: UUID,
) -> None:
    filters = RetrievalFilters(document_ids=[error_code_document.id])
    found = repo.search(user_id, embedder.embed_query(E4012), E4012, filters, 20, 20)
    keyword = sort_keyword(found.keyword)
    code_rank = next(i for i, r in enumerate(keyword) if "E-4012" in r.chunk.text)
    pump_rank = next(
        i
        for i, r in enumerate(keyword)
        if r.chunk.text.count("pump") >= 10 and "E-4012" not in r.chunk.text
    )
    assert code_rank < pump_rank
    pump_row = keyword[pump_rank]
    print(f"\ncode={keyword[code_rank].matched_terms} terms, pump={pump_row.matched_terms} terms")

    result = HybridRetriever(embedder, repo, reranker).retrieve(
        user_id, E4012, RetrievalConfig(), filters
    )
    assert "E-4012" in result.chunks[0].text  # after RRF and the real reranker
    (rerank_stage,) = [st for st in result.trace.stages if st.stage == "rerank"]
    assert rerank_stage.status == "ok", rerank_stage.reason


def test_another_user_gets_nothing_in_any_stage(
    repo: PostgresDocumentRepository,
    embedder: FastEmbedEmbedder,
    reranker: FastEmbedReranker,
    document: DocumentRecord,
    error_code_document: DocumentRecord,
    user_id: UUID,
) -> None:
    retriever = HybridRetriever(embedder, repo, reranker)
    other_user = uuid4()
    for question in (ZEPHYR, E4012):
        for filters in (
            RetrievalFilters(),
            RetrievalFilters(document_ids=[document.id, error_code_document.id]),
        ):
            result = retriever.retrieve(other_user, question, RetrievalConfig(), filters)
            assert result.chunks == []
            assert all_stage_ids(result) == set()

    # And the owner's stages hold only the owner's chunks.
    seen = set()
    for question in (ZEPHYR, E4012):
        seen |= all_stage_ids(
            retriever.retrieve(user_id, question, RetrievalConfig(), RetrievalFilters())
        )
    assert seen
    with repo._transaction() as conn:
        row = conn.execute(
            "select count(*) from public.chunks where id = any(%s) and user_id <> %s",
            (list(seen), user_id),
        ).fetchone()
    assert row == (0,)


@pytest.mark.parametrize(
    "question",
    ["", "the of and", "\U0001f642\U0001f642", "' & | ! : * ( ) \\ '' <-> !!", "a' | 'b"],
    ids=["empty", "stopwords", "emoji", "operators", "quotes"],
)
def test_keyword_edge_inputs_return_nothing_without_error(
    repo: PostgresDocumentRepository,
    embedder: FastEmbedEmbedder,
    document: DocumentRecord,
    user_id: UUID,
    question: str,
) -> None:
    found = repo.search(user_id, embedder.embed_query("pump"), question, RetrievalFilters(), 5, 20)
    if question == "a' | 'b":  # "a" is a stopword, "b" a real lexeme: may match, must not fail
        return
    assert found.keyword == []
    assert found.dense  # the dense half is unaffected


def test_gin_index_settings_and_explain(
    settings: Settings,
    repo: PostgresDocumentRepository,
    embedder: FastEmbedEmbedder,
    user_id: UUID,
) -> None:
    params = search_params(user_id, embedder.embed_query(E4012), E4012, RetrievalFilters(), 20, 20)
    with repo._transaction(iterative_scan=True) as conn:
        index = conn.execute(
            "select indexdef from pg_indexes where schemaname = 'public' "
            "and indexname = 'chunks_tsv_gin_idx'"
        ).fetchone()
        version = conn.execute(
            "select extversion from pg_extension where extname = 'vector'"
        ).fetchone()
        scan = conn.execute("select current_setting('hnsw.iterative_scan')").fetchone()
        timeout = conn.execute(
            "select setting from pg_settings where name = 'statement_timeout'"
        ).fetchone()
        plan = conn.execute("explain " + HYBRID_SEARCH, params).fetchall()

    assert index is not None and "USING gin (tsv)" in index[0]
    assert version is not None
    # Iterative scans need pgvector >= 0.8.0; older versions would accept the setting
    # as an unknown placeholder and silently ignore it.
    assert tuple(int(p) for p in version[0].split(".")[:2]) >= (0, 8)
    assert scan == ("strict_order",)
    assert timeout is not None and int(timeout[0]) == round(settings.db_timeout_seconds * 1000)
    # A tiny test table may be seq-scanned; this only proves the statement plans.
    assert plan
    print("\n".join(row[0] for row in plan))


def test_file_type_filter_is_inside_both_searches(
    repo: PostgresDocumentRepository,
    embedder: FastEmbedEmbedder,
    document: DocumentRecord,
    user_id: UUID,
) -> None:
    vector = embedder.embed_query(ZEPHYR)
    only_doc = [document.id]
    pdf = repo.search(
        user_id, vector, ZEPHYR, RetrievalFilters(document_ids=only_doc, file_types=["pdf"]), 20, 20
    )
    assert pdf.dense == [] and pdf.keyword == []  # the document is a .txt
    txt = repo.search(
        user_id, vector, ZEPHYR, RetrievalFilters(document_ids=only_doc, file_types=["txt"]), 20, 20
    )
    assert txt.dense and txt.keyword
