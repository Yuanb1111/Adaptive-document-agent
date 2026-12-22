# Source qualifications for retained pages in v325

The first source-authored selection can cover several measures or periods
from the same table. Each analytical page needs enough information for a
reader to interpret its own numbers. A definition quoted only for internal
verification can leave the reader unaware of a reporting limitation.

## Reading and writing

1. Build the reading index from the primary observations of selectable
   findings. Group a repeated category by physical page, table, dimension
   and original label. A match in a complete paragraph on that page offers
   a location to inspect. The index preserves the original row label, the
   source spelling, physical page, character offsets and literal paragraph.
   The locator tolerates missing spaces within alphabetic text in a row
   label. It preserves digits, punctuation and existing word boundaries.
2. The model reads the full material, including related pages. It decides
   how a definition, exception, allocation method or comparison limitation
   affects each displayed measure. The index only covers repeated primary
   labels and paragraphs that fit a single quotation. Ordinary source
   context and continuation quotes remain available for the other cases.
3. When there are indexed passages, the fresh author accounts for every
   included finding listed for each passage. A shared description can name
   several eligible findings. An exclusion needs its own reason. A writer
   using a longer, independently quoted explanation should explain that
   choice in the exclusion. A parallel writer receives only its own IDs.
4. Python expands each chosen description into a separate visible
   `source_context` item with the exact original quotation. It rejects
   omitted, foreign, missing and duplicate assignments. Exclusion reasons
   remain in the reading audit, separate from the audience text and verdict.
   Existing page length, citation, quantity, timing and evidence checks run
   on the expanded pages.
5. The coverage reviewer receives the original pages, applicable reading
   locations and proposed content. It assesses each page independently,
   including excluded qualifications and disclosures outside the index.
   The final presentation review still checks what readers actually see.

## Calculation scope

Each selectable finding exposes the existing presentation calculator's
results for its exact primary observation IDs. The original analysis tasks
and narratives remain available. A task result can be ineligible for
publication. For example, percentage series can support a change in
percentage points while the presentation calculation catalog excludes
their relative growth and CAGR. Every new measured claim still needs
eligible rows and the correct period, unit and calculation kind.

## Failure and replay

With `stop_on_first_error` enabled, a local binding failure stops the
selection before coverage review. A rejected coverage verdict stops
before page revision or another selection attempt. Parallel writers,
reviewers and revision workers inherit the enclosing cache validation
scope so a failed stage can evict its unapproved responses.

The new fields use the existing authoring operations and reasoning policy.
The pipeline and presentation versions change. Extraction and analytical
calculation contracts remain unchanged.

## Offline tests

Run these synthetic tests with the project development dependencies.

```powershell
python -m pytest tests/test_retained_category_scope.py tests/test_retained_category_cache.py tests/test_retained_calculation_scope.py
```

The tests distinguish structural validation, visible copy and independent
review. A mock response can exercise a branch without certifying a model's
semantic judgment or a rendered presentation.
