"""Process-isolated page partitions. Only PDF bytes and physical numbers enter each worker."""
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import current_process, get_context, parent_process
import os
import sys

from .table_extractor import TableExtractor


def _extract(data, pages):
    # Never share native page handles or an open document between threads.
    reader = TableExtractor()
    tables = reader.extract(data, page_numbers=set(pages))
    return tables, reader.raw_tables_by_page, reader.source_inventory_by_page, reader.page_errors


def _partitions(data, count, selected, workers):
    pages = [p for p in range(1, count + 1) if selected is None or p in selected]
    # Bound startup, memory for private PDF copies and CPU contention with the text reader.
    size = min(workers, 6, (os.cpu_count() or 1) - 1, len(pages) // 48,
               (96 * 1024**2) // max(1, len(data)))
    if size < 2:
        return []
    return [pages[i::size] for i in range(size)]


def start_tables(stack, data, count, selected, workers):
    """Start before parsing text. On restricted hosts retain ordinary single-process extraction."""
    if (workers <= 1 or current_process().daemon or parent_process() is not None
            or not os.path.isfile(getattr(sys.modules.get("__main__"), "__file__", "") or "")):
        return []
    parts = _partitions(data, count, selected, workers)
    if not parts:
        return []
    try:
        pool = stack.enter_context(ProcessPoolExecutor(len(parts), mp_context=get_context("spawn")))
        return [(part, pool.submit(_extract, data, part)) for part in parts]
    except (OSError, RuntimeError, NotImplementedError):
        return []


def finish_tables(jobs, target, data, selected):
    """Adopt only a complete set of partitions. Keep page-local failures as failures."""
    if jobs:
        merged = [{}, {}, {}, {}]
        try:
            for part, future in jobs:
                records = future.result()
                tables, _, _, errors = records
                if 0 in errors or set(tables) | set(errors) != set(part):
                    break
                for dest, values in zip(merged, records, strict=True):
                    if not values.keys() <= set(part) or dest.keys() & values.keys():
                        raise ValueError("Inconsistent physical pages in table extraction")
                    dest.update(values)
            else:
                tables, target.raw_tables_by_page, target.source_inventory_by_page, target.page_errors = (
                    dict(sorted(entries.items())) for entries in merged)
                return tables
        except (BrokenProcessPool, OSError, EOFError):
            pass
    return target.extract(data, page_numbers=selected)
