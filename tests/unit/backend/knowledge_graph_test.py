"""Unit tests for KnowledgeGraph edge cases and bounded queries."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))

from knowledge_graph import KnowledgeGraph


def test_knowledge_graph_prevents_self_loops_and_autolinks_notes(tmp_path):
    kg = KnowledgeGraph(db_path=str(tmp_path / "kg.db"))
    try:
        n1 = kg.add_note("Raspberry Pi 5", "Deploy Jarvis mirror on Raspberry Pi hardware")
        n2 = kg.add_note("Pi Hardware", "Configure Raspberry microphone and speaker")
        kg.link_nodes(n1, n1, "self")

        stats = kg.get_stats()
        assert stats["notes"] == 2
        assert stats["edges"] >= 1

        node = kg.get_node(n1)
        assert all(neighbor["id"] != n1 for neighbor in node["neighbors"])
        assert any(neighbor["id"] == n2 for neighbor in node["neighbors"])
    finally:
        kg.close()


def test_knowledge_graph_truncates_oversized_top_rag_match_and_bounds_graph(tmp_path):
    kg = KnowledgeGraph(db_path=str(tmp_path / "kg.db"))
    try:
        big_body = "quantum " + ("details " * 200)
        kg.add_note("Quantum Research", big_body)
        kg.add_note("Second Note", "Another note for graph limit")
        kg.add_note("Third Note", "Third note for graph limit")

        context = kg.get_relevant_context("quantum", max_tokens=20)
        assert "Quantum Research" in context
        assert context.endswith("--- End Context ---")

        bounded = kg.get_graph_data(limit=2)
        assert len(bounded["nodes"]) == 2
    finally:
        kg.close()


def test_knowledge_graph_configures_bounded_sqlite_pragmas(tmp_path):
    kg = KnowledgeGraph(db_path=str(tmp_path / "kg_pragmas.db"))
    try:
        cache_size = kg._conn.execute("PRAGMA cache_size").fetchone()[0]
        synchronous = kg._conn.execute("PRAGMA synchronous").fetchone()[0]
        journal_limit = kg._conn.execute("PRAGMA journal_size_limit").fetchone()[0]
        assert cache_size == -1024
        assert synchronous == 1  # NORMAL
        assert journal_limit == 1048576
    finally:
        kg.close()
        assert kg._conn is None
