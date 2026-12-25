"""Plan and render the same native introduction, including shared pages and continuations."""
from io import BytesIO
import json

from .summary_export import _PREFIX, bind_summary_pages


def render_reviewed_summary(presentation, result, *, placement='body', decision=False, measuring=False):
    """Decision editions place all reviewed copy in one contiguous introduction."""
    from .presentation_brief import render_profile
    from .summary_visual_layout import summary_brief_items, render_structured_profile_group
    from .localized_summary_copy import localized_label
    plan = result.presentation_plan
    from .slide_budgets import report_budget
    bounded_body = placement == 'body' and report_budget(result) is not None
    paired_index = None
    for index, page in enumerate(plan.company.summary_pages):
        if index == paired_index or (not decision and page.placement != placement):
            continue
        items = summary_brief_items(result, page)
        title = localized_label(result, page.title)
        notes = '' if measuring else page.model_dump_json()
        if index == 0 and not measuring:
            notes += '\n\nComplete Summary reading and decisions:\n' + (
                plan.company.summary_review.model_dump_json())
        if bounded_body and page.compact and index + 1 < len(plan.company.summary_pages):
            following = plan.company.summary_pages[index + 1]
            if following.compact and (decision or following.placement == placement) and following.title == page.title:
                pair_items = items + summary_brief_items(result, following)
                shared = render_structured_profile_group(presentation, title, pair_items,
                    notes='' if measuring else notes + '\n\n' + following.model_dump_json(), compact_pair=True)
                if shared is not None:
                    bind_summary_pages([shared], page, additional_pages=(following,),
                                       texts=[item.text for item in pair_items])
                    shared._ada_section_label = page.title
                    paired_index = index + 1
                    continue
        source_visual = getattr(presentation, '_ada_source_visual', None)
        group = None
        if (decision and len(items)==1 and items[0].display and items[0].display.layout=='paragraphs'
                and not items[0].display.break_after and len(items[0].text)>=600
                and (not source_visual or index or page.compact or plan.company.summary_review.max_intro_slides is not None)):
            from .summary_visual_layout import render_structured_profile
            group = render_structured_profile(presentation,title,items[0],notes=notes,reading_columns=True)
        if group is not None:
            rendered = [group]
        elif page.compact or plan.company.summary_review.max_intro_slides is not None:
            rendered = render_profile(presentation,title,items,notes=notes)
        elif index == 0 and source_visual:
            from .presentation_source_visual import render_profile_with_source
            rendered = render_profile_with_source(presentation, title, items, source_visual, notes=notes)
        else:
            rendered = render_profile(presentation, title, items, notes=notes)
        bind_summary_pages(rendered, page, texts=[item.text for item in items])
        for slide in rendered:
            slide._ada_section_label = page.title
            if placement == 'appendix':
                slide.element.cSld.set('name', 'ada:appendix')


def item_locations(deck):
    """One-based native slide numbers mapped to original items and ordered text segments."""
    locations = {}
    for number,slide in enumerate(deck.slides,1):
        for shape in slide.shapes:
            properties = shape.element.xpath('.//p:cNvPr')
            marker = properties[0].get('descr','') if properties else ''
            if marker.startswith(_PREFIX):
                data = json.loads(marker[len(_PREFIX):])
                locations.setdefault(number,[]).append((data['page_id'],data['item_index'],
                    data.get('segment_index',0),data.get('segment_count',1)))
    return locations


def introduction_pages(result):
    """Use the export template, localized content, native line breaks and actual pair-fit test."""
    from pptx import Presentation
    from .pptx_export import _resolve_template_path
    from .summary_native_capacity import _template_bytes
    company = result.presentation_plan.company
    if not company.summary_pages or getattr(company,'summary_review',None) is None:
        # Unreviewed estimates are never accepted as a verified decision introduction.
        return tuple(() for _ in company.summary_pages)
    path = _resolve_template_path()
    revision = path.stat()
    deck = Presentation(BytesIO(_template_bytes(str(path),revision.st_mtime_ns,revision.st_size)))
    for slide in list(deck.slides._sldIdLst):
        deck.part.drop_rel(slide.rId)
        deck.slides._sldIdLst.remove(slide)
    render_reviewed_summary(deck,result,decision=True,measuring=True)
    locations = item_locations(deck)
    limit = company.summary_review.max_intro_slides
    if len(locations)!=len(deck.slides) or not locations:
        raise ValueError('An introductory slide lacks visible source-bound items.')
    if limit is not None and len(locations)>limit:
        raise ValueError(f'The native introduction exceeds its {limit}-page limit.')
    return tuple(tuple(items) for items in locations.values())
