"""Restore a cited dated security disclosure to an already selected collateral explanation."""
import re

from adaptive_document_agent.services.calendar_claims import literal_calendar_dates

_RELATION = r'(?:secured|backed|covered) by'
_TAIL = re.compile(r'(?P<lead>; |\. )(?P<claim>(?:a portion|part of (?:it|the balance)) '
                   rf'(?:was|is) (?P<relation>{_RELATION}) (?:the |our |its )?'
                   r'(?P<asset>[a-z][a-z -]{2,56}))\.$', re.I)
_AMOUNT = (r'(?:RMB|CNY|USD|US\$|HKD|HK\$|SGD|GBP|EUR)\s*'
           r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s+(?:thousand|million|billion|trillion)')
_DISCLOSURE = re.compile(
    r'(?:^|(?<=[.!?])\s+)(?P<sentence>As (?:of|at) (?P<date>[A-Z][a-z]+ \d{1,2},? \d{4}), '
    rf'(?P<subject>[a-z][a-z -]{{2,75}}?) of {_AMOUNT} (?:was|were) (?P<relation>{_RELATION}) '
    rf'(?:our |the |its )?(?P<asset>[a-z][a-z -]{{2,56}}?) of {_AMOUNT}\.)(?=\s|$)', re.I)


def restore_security_disclosures(paragraphs, drivers, result):
    output = list(paragraphs)
    originals = None
    for driver in drivers:
        tail = _TAIL.search(driver.description)
        if not tail:
            continue
        dates = literal_calendar_dates(driver.description + ' ' + driver.scope)
        if len(dates) != 1:
            continue
        if originals is None:
            originals = {page.page_number: page.text for page in result.document.pages}
        candidates = set()
        for quote in driver.proof_quotes:
            full = ' '.join(originals.get(quote.page, '').split())
            proof = ' '.join(quote.text.split())
            if not proof or proof not in full:
                continue
            for m in _DISCLOSURE.finditer(full):
                if (m['sentence'] in proof and m['relation'].casefold() == tail['relation'].casefold()
                        and m['asset'].casefold() == tail['asset'].casefold()
                        and literal_calendar_dates(m['date']) == dates
                        and re.search(r'\b' + re.escape(m['subject']) + r'\b', driver.description, re.I)):
                    candidates.add((quote.page, m['sentence'], m['subject']))
        if len(candidates) != 1:
            continue
        _, sentence, subject = candidates.pop()
        targets = [i for i, text in enumerate(output) if text.endswith(tail[0])
                   and literal_calendar_dates(text) == dates
                   and re.search(r'\b' + re.escape(subject) + r'\b', text, re.I)]
        if len(targets) == 1:
            index, = targets
            output[index] = output[index][:-len(tail[0])] + '. The filing states, “' + sentence + '”'
    return output
