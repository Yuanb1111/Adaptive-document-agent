"""Validate writer inputs and resume an actual preflight without inventing model output."""
from copy import deepcopy

from adaptive_document_agent.models.decision import DecisionAgenda, Disclosure
from .decision_compiler import budget_for, source_pages
from .decision_evidence import digest
from .decision_passages import passage_directory
from .decision_references import writer_references


def migrate_agenda(payload, qualitative):
    """An explicit selection can migrate only an empty, unambiguously non-numeric entry."""
    data = deepcopy(payload)
    if not qualitative or len(set(qualitative))!=len(qualitative):
        raise ValueError('Select distinct historical qualitative entries explicitly.')
    for number in qualitative:
        if type(number) is not int or not 1<=number<=len(data['disclosures']):
            raise ValueError('Unknown historical disclosure.')
        item = data['disclosures'][number-1]
        if set(item)!={'topic','series','references'} or item['series']!=[] or item['references']!=[]:
            raise ValueError('Cannot reclassify quantitative evidence.')
        owners = [t for t in data['topics'] if number in t['disclosures']]
        if len(owners)!=1 or not owners[0]['source_pages']:
            raise ValueError('Unclear or missing qualitative page scope.')
        pages = owners[0]['source_pages']
        matched = [p for p in data['priorities'] if set(p['pages'])==set(pages)]
        if len(matched)!=1 or matched[0]['quote_values'] is not False:
            raise ValueError('Only an explicitly non-numeric priority can be migrated.')
        data['disclosures'][number-1] = dict(topic=item['topic'],kind='qualitative',source_pages=pages)
    return DecisionAgenda.model_validate(data)


def writer_inputs(result,rows,focus,additional=()):
    pages = source_pages(result)
    refs = set(focus.pages)|set(additional)|{p for t in focus.topics for p in t.source_pages}
    if not focus.relevant or not refs<=pages.keys():
        raise ValueError('Unsupported agenda or missing preflight page.')
    context = {n:pages[n] for n in sorted(refs)}
    references = writer_references(result,context)
    known = {key:n for n,entries in references['prose_by_page'].items() for key,_ in entries}
    known.update({c[0]:c[1] for c in references['cells']})
    quantitative = [t for t in focus.disclosures if isinstance(t,Disclosure)]
    for target in quantitative:
        if not set(target.series)<=rows.keys() or not set(target.references)<=known.keys():
            raise ValueError(f'Unknown or out-of-scope disclosure evidence for {target.topic}.')
    planned = {known[key] for target in quantitative for key in target.references}
    if any(p.quote_values and not planned.intersection(p.pages) for p in focus.priorities):
        raise ValueError('A numeric priority lacks named preflight evidence.')
    book = passage_directory(result,focus)
    passages = {key:dict(page=item['page'],text=item['quote']) for key,item in book.items()}
    # Put the exact requested IDs and display values next to one another so
    # the writer can plan capacity without re-keying similar raw numbers.
    spans = {key:literal for entries in references['prose_by_page'].values() for key,literal in entries}
    spans.update({c[0]:c[2] for c in references['cells']})
    required = []
    for number,target in enumerate(focus.disclosures,1):
        if isinstance(target,Disclosure):
            required.append(dict(disclosure=number,series=target.series,
                tokens=[[f'[[{key}]]',known[key],spans[key]] for key in target.references]))
        else:
            required.append(dict(disclosure=number,eligible_passages=[
                key for key,p in passages.items() if p['page'] in target.source_pages]))
    return dict(additional_context=context,references=references,source_paragraphs=passages,
                required_evidence=required)


def agenda_checkpoint(result,rows,focus,archive_hash):
    inputs = writer_inputs(result,rows,focus)
    basis = dict(source_sha256=result.document.sha256,agenda=focus.model_dump(),
                 budget=budget_for(result),archive_sha256=archive_hash,
                 evidence_sha256=digest(inputs),
                 catalogue_sha256=digest([row.record() for row in rows.values()]))
    return dict(state='awaiting_draft',version=1,basis=basis,checksum=digest(basis))


def restore_agenda(result,rows,checkpoint):
    basis = checkpoint['basis']
    focus = DecisionAgenda.model_validate(basis['agenda'])
    if checkpoint!=agenda_checkpoint(result,rows,focus,basis['archive_sha256']):
        raise ValueError('Changed agenda, evidence, source, budget or catalogue.')
    return focus
