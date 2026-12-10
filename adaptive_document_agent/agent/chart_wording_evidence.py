"""Bind copies of source lines and upgrade only generated, ledger-owned chart captions."""
import re


def aggregate_passages(passages):
    """Point the editor back to literal group operators in the supplied source."""
    marker = r'\b(?:in the total of|in the combined (?:balance|value|amount) of|in aggregate for)\b'
    return [key for key, text in passages.items() if re.search(marker, ' '.join(text.split()), re.I)]


AGGREGATE_GUIDANCE = (
    ' In aggregate_passages the original explicitly groups components. Read the named components '
    'and period in each passage. If citing the movement of that total, describe a change in the '
    'combined balance of those components. A component can move in the opposite direction. '
    'Check the individual table rows before asserting any separate component movement. '
    'Keep each separately listed cause, partial offset and qualification under its original clause.')


def source_lines(driver, index, originals):
    lines = {}
    for n, quote in enumerate(driver.proof_quotes):
        if quote.text not in originals.get(quote.page, ''):
            continue
        for k,line in enumerate(quote.text.splitlines()):
            if line.strip():
                lines[f'd{index}.q{n}.l{k}'] = line.strip()
    return lines


def update_bound_caption(message, rows, rates):
    from .chart_interpretation import exhibit_assurance
    old = exhibit_assurance(rows, legacy=True)
    replacements = {'Calculated '+text[len('The calculated '):]: text for text in rates.values()
                    if text.startswith('The calculated ')}
    # Only match complete generated clauses and the exact old assurance caption
    # before one of them or at end of copy. Author wording is never recast here.
    for before,after in replacements.items():
        if message.endswith(before) and (message==before or message[-len(before)-1].isspace()):
            message = message[:-len(before)] + after
            break
    head,mark,tail = message.rpartition(old) if old else ('','','')
    if mark and (not head or head.rstrip().endswith(('.','!','?'))) and (
            tail in ('','.') or tail.removeprefix('.').lstrip() in rates.values()):
        message = ' '.join(s for s in (head.rstrip(),exhibit_assurance(rows),tail.removeprefix('.').lstrip()) if s)
    return message
