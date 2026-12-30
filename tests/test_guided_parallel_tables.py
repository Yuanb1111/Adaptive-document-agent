"""Identical physical table evidence across partition boundaries and restricted hosts."""
from concurrent.futures import Future
from concurrent.futures.process import BrokenProcessPool
from types import SimpleNamespace

import pytest

from adaptive_document_agent.extraction import parallel_tables
from adaptive_document_agent.extraction.pdf_parser import PDFParser
from tests.test_guided_interim_export import mixed_paper


def test_partition_coverage_scales_down_with_pages_cpus_and_input_size(monkeypatch):
    monkeypatch.setattr(parallel_tables.os, "cpu_count", lambda: 5)
    plan = parallel_tables._partitions
    selected = set(range(2, 503, 2))
    parts = plan(b"tiny", 500, selected, 8)
    assert len(parts) == 4
    assert sorted(p for group in parts for p in group) == list(range(2, 501, 2))
    assert not plan(b"tiny", 28, None, 4)
    assert len(plan(b"tiny", 120, None, 8)) == 2
    assert len(plan(b"tiny", 500, selected, 3)) == 3
    assert not plan(range(50 * 1024**2), 500, None, 8)
    monkeypatch.setattr(parallel_tables.os, "cpu_count", lambda: None)
    assert not plan(b"tiny", 500, None, 8)


def ready(data):
    future = Future()
    if isinstance(data, Exception):
        future.set_exception(data)
    else:
        future.set_result(data)
    return future


@pytest.mark.parametrize("failure", [BrokenProcessPool("stopped"), ({}, {}, {}, {0: "closed"})])
def test_partition_interruption_retries_whole_selected_scope_locally(failure):
    seen = []

    def extract(raw, *, page_numbers):
        seen.append((raw, page_numbers))
        return {3: [], 7: []}

    first = ready(({3: ["partial"]}, {}, {}, {}))
    jobs = [([3], first), ([7], ready(failure))]
    target = SimpleNamespace(extract=extract)
    assert parallel_tables.finish_tables(jobs, target, b"raw", {3, 7}) == {3: [], 7: []}
    assert seen == [(b"raw", {3, 7})] and not hasattr(target, "raw_tables_by_page")


def test_merge_preserves_page_failure_inventory_and_source_order():
    a = ready(({1: [], 3: []}, {3: ["original"]}, {3: {"status": "checked"}}, {}))
    b = ready(({2: []}, {}, {4: {"status": "failed"}}, {4: "PageFault"}))
    target = SimpleNamespace()
    tables = parallel_tables.finish_tables([([1, 3], a), ([2, 4], b)], target, b"raw", None)
    assert list(tables) == [1, 2, 3]
    assert target.raw_tables_by_page == {3: ["original"]} and target.page_errors == {4: "PageFault"}
    assert target.source_inventory_by_page[4] == {"status": "failed"}


def test_parallel_reader_matches_single_reader_on_scoped_pdf(monkeypatch):
    content = mixed_paper(4)
    selected = {1, 3, 5, 6}
    reference = PDFParser().parse(content, table_pages=selected)
    seen = []

    def partitions(data, count, scope, workers):
        seen.append((data == content, count, scope, workers))
        return [[1, 5], [3, 6]]

    monkeypatch.setattr(parallel_tables, "_partitions", partitions)
    actual = PDFParser().parse(content, table_pages=selected, table_workers=2)
    assert seen == [(True, 6, selected, 2)]
    assert any(p.tables for p in reference.pages)
    assert actual.model_dump() == reference.model_dump()
