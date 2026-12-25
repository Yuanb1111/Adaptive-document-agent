"""Build one reader-facing exhibit representation from checked native PowerPoint cells."""
from io import BytesIO

from pptx import Presentation

from .decision_render import (
    _charts, _chinese, _exhibit_frame, _pages, _table, verified_charts, verified_table,
)
from .decision_statements import statement
from .decision_assurance import common_qualifications


def _read_table(slide, exhibit, rows, chinese):
    tables = [shape.table for shape in slide.shapes if shape.has_table]
    if len(tables)!=1:
        raise ValueError('Missing or duplicate native review table.')
    return verified_table(tables[0],exhibit,rows,chinese)


def _native_views(exhibits, rows, chinese):
    """Serialize once with the production writers and verify the reopened displays."""
    from .pptx_export import BUNDLED_TEMPLATE_PATH
    deck = Presentation(BUNDLED_TEMPLATE_PATH)
    offset = len(deck.slides)
    for n,exhibit in enumerate(exhibits, 1):
        slide,top,bottom,_ = _exhibit_frame(deck,n,exhibit)
        if exhibit.chart_measures:
            _charts(slide,exhibit,rows,top,bottom)
        if exhibit.layout != 'charts':
            _table(slide,exhibit,rows,top,bottom,chinese)
    data = BytesIO()
    deck.save(data)
    saved = list(Presentation(BytesIO(data.getvalue())).slides)[offset:]
    grids, panels = {}, {}
    for n,(exhibit,slide) in enumerate(zip(exhibits,saved,strict=True), 1):
        if slide.name!=f'composed_decision_{n}':
            raise ValueError('Unmatched native review exhibit.')
        panels[n] = verified_charts(slide,exhibit,rows)
        if exhibit.layout != 'charts':
            grids[n] = _read_table(slide,exhibit,rows,chinese)
    return grids, panels


def native_tables(exhibits, rows, chinese):
    return _native_views(exhibits, rows, chinese)[0]


def _statement_sources(exhibit, rows, matrix):
    """Bind each printed symbol to its visible row, exact period and source coordinate."""
    view = statement(exhibit,rows)
    symbols, sources = [],[]
    if matrix[0][2:]!=view['periods']:
        raise ValueError('Review dates changed in the native statement.')
    comparison = view.get('rate_comparison')
    visible = iter(matrix[1:])
    for item in view['rows']:
        cells = next(visible)
        if comparison and item.get('series')==comparison['source_rate']:
            computed = next(visible)
            if cells[1] not in ('Reported %','披露值 %') or computed[2:]!=comparison['calculated']:
                raise ValueError('A reported or recalculated percentage changed.')
            cells = [cells[0],item['unit'],*cells[2:]]
        if cells!=[item['label'],item['unit'],*item['values']]:
            raise ValueError('Misaligned statement row in review.')
        # Keep source metadata separate from the sole display matrix. Include
        # direct cell and label evidence for single-observation adjustments.
        sources.append({k:v for k,v in item.items() if k not in ('values','dashes')})
        for proof in item['dashes']:
            col = view['periods'].index(proof['period'])+2
            if cells[col]!=proof['raw']:
                raise ValueError('Changed source symbol in review.')
            symbols.append(dict(label=cells[0],series=item.get('series'),**proof))
    if next(visible,None) is not None:
        raise ValueError('Unexpected statement row.')
    return dict(row_sources=sources,printed_symbols=symbols,
                **({'rate_comparison':comparison} if comparison else {}))


def visible_exhibits(result,draft,rows):
    """Table-only sources carry metadata, never a second sparse grid of numeric cells."""
    exhibits = draft.exhibits
    localized = any(e.layout!='charts' or common_qualifications(e,rows,False) for e in exhibits)
    chinese = _chinese(result) if localized else False
    grids, panels = _native_views(exhibits, rows, chinese)
    visible = {}
    for n,e in enumerate(exhibits,1):
        view = dict(title=e.title,pdf=_pages(e,rows))
        if qualifications := common_qualifications(e,rows,chinese):
            view['visible_period_qualifications'] = qualifications
        if e.chart_measures:
            view['charts'] = [dict(rows[m.series].record(), label=panel['label'],
                                   caption=panel['unit'], displayed_change=panel['change'],
                                   source_row=rows[m.series].source_label)
                              for m,panel in zip(e.chart_measures,panels[n],strict=True)]
        if n in grids:
            view['native_table'] = grids[n]
            sources = []
            for m in e.measures[len(e.chart_measures):]:
                s = rows[m.series]
                meta = s.record()
                sources.append(dict(series=m.series,label=m.label,source_row=s.source_label,
                                    **{k:meta[k] for k in ('section','context','column','entity','pages')}))
            view['table_sources'] = sources
            if e.layout in ('balances','annual_and_balances'):
                from .decision_balances import split_rows, balance_window, balance_cells
                _,balances = split_rows(e,rows)
                dates,_ = balance_window([rows[m.series] for m in balances])
                view['dated_balances'] = []
                for m in balances:
                    cells = balance_cells(rows[m.series],dates)
                    gaps = [c['proof'] for c in cells if 'proof' in c]
                    view['dated_balances'].append(dict(series=m.series,dates=dates,
                        assurance=[c['status'] for c in cells],observations=[c['observation'] for c in cells],
                        **({'printed_symbols':gaps} if gaps else {})))
            if e.layout=='statement':
                view.update(_statement_sources(e,rows,grids[n]))
        visible[str(n)] = view
    return visible
