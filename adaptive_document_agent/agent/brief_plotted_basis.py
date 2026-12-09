"""Rebuild an ungrounded executive finding around a measure actually plotted in its linked exhibit."""
from pydantic import BaseModel, ConfigDict, Field


def plotted_bases(exhibits):
    bases = {}
    for key, exhibit in exhibits.items():
        for measure in dict.fromkeys(r.get('measure') for r in exhibit.get('rows', [])
                                     if r.get('plotted') is True and r.get('measure')):
            bases[f'basis_{len(bases)+1}'] = dict(exhibit_id=key, measure=measure)
    return bases


class PlottedDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    basis_id: str
    heading: str = Field(min_length=1,max_length=180)
    predicate: str = Field(min_length=5,max_length=650,
        description='Complete the judgment after the exact selected measure as grammatical subject. '
                    'State what its plotted direction, level or risk means to the decision.')
    qualification: str = Field(default='',max_length=850,
        description='Separate complete sentence with material counterevidence or conditions.')
    supporting_exhibit_id: str = Field(default='',description='Optional second exhibit or empty.')
    source_block_ids: list[str] = Field(min_length=1,max_length=6)

    def proposal(self, bases, exhibits):
        from .linked_decision_brief import ProposedPoint
        if self.basis_id not in bases:
            raise ValueError('A revised chart-based judgment must select a supplied plotted basis')
        basis = bases[self.basis_id]
        ids = [basis['exhibit_id']]
        if self.supporting_exhibit_id:
            if self.supporting_exhibit_id not in exhibits:
                raise ValueError('The supporting chart must be a supplied exhibit')
            if self.supporting_exhibit_id not in ids:
                ids.append(self.supporting_exhibit_id)
        main = basis['measure'] + ' ' + self.predicate.strip()
        if main[-1] not in '.!?。！？':
            main += '.'
        return ProposedPoint(heading=self.heading, judgment=(main+' '+self.qualification.strip()).strip(),
                             exhibit_ids=ids, source_block_ids=self.source_block_ids)
