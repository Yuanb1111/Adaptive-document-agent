import pytest

from adaptive_document_agent.validation.claim_validator import associate_clause_directions


@pytest.mark.parametrize('copy,associations', [
    ('Service revenue % decreased.', [('share', 'decreased')]),
    ('Service revenue increased.', [('amount', 'increased')]),
    ('Service revenue increased while service revenue % decreased.',
     [('amount', 'increased'), ('share', 'decreased')]),
    ('Service revenue % increased while service revenue decreased.',
     [('share', 'increased'), ('amount', 'decreased')]),
])
def test_exact_percent_suffix_owns_its_predicate(copy, associations):
    candidates = {'amount': ['service revenue'], 'share': ['service revenue %']}
    assert associate_clause_directions(copy, candidates) == associations
