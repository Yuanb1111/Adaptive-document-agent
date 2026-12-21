"""Resolve a repeated name by its roles in a declared decision predicate."""
from dataclasses import replace

from .claim_facts import DecisionComparison, Fact, Role, WordingSpan
from .relation_spans import keys, occurrences, original, words
from .subject_references import _names


# These are comparison operators, not historical trends. A direction word
# cannot reverse its operator or turn a dated assertion into an objective.
_ORDER = {"below": "decrease", "above": "increase", "under": "decrease",
          "exceed": "increase", "exceeds": "increase"}
_MOVEMENT = {"fall": "decrease", "drop": "decrease", "decline": "decrease",
             "rise": "increase", "grow": "increase", "climb": "increase"}
_TIME_UNITS = {"year", "quarter", "month", "period", "half", "week", "day", "cycle",
               "annual", "interim", "quarterly", "monthly", "reported", "reporting",
               "fiscal", "financial", "full", "calendar", "-"}
_FORWARD = {"next", "following", "upcoming"}
_BENCHMARK = {"latest", "current", "last"}


def check_counterpart(owner, argument):
    """Changing one operand must not downgrade a comparison to a single-name predicate."""
    if (owner.comparison or not argument.predicate or argument.relation != "intended_outcome"
            or argument.text.casefold() not in _ORDER):
        return
    mention = owner.mention
    pre = keys(owner.text[:mention.start])
    post = keys(owner.text[argument.end:argument.predicate.end])
    if post[:1] == ("the",):
        post = post[1:]
    if not post or post[0] not in _BENCHMARK:
        return
    pivot = next((i for i, token in enumerate(pre) if token in _FORWARD), None)
    if pivot is None or any(t not in _TIME_UNITS for t in pre[pivot+1:]):
        return
    basis = pre[pivot+1:]
    other = post[len(basis)+1:]
    if not other or post[1:1+len(basis)] != basis:
        return
    # A bare head can abbreviate a named operand. An independently
    # qualified benchmark cannot inherit the first operand's identity.
    if other != keys(mention.text)[-len(other):] and other not in {("result",), ("level",), ("amount",)}:
        raise ValueError("Comparison benchmark names a different subject")


def _period(text, first, end, *, tested):
    phrase = words(text[first:end])
    if phrase and phrase[0].value == "the":
        phrase = phrase[1:]
    anchors = _FORWARD if tested else _BENCHMARK
    if not phrase or phrase[0].value not in anchors or any(t.value not in _TIME_UNITS for t in phrase[1:]):
        raise ValueError("Expected distinct forward and benchmark periods of the same measure")
    a, b = first + phrase[0].start, first + phrase[-1].end
    return WordingSpan(a, b, text[a:b])


def _relation(owner, tested, benchmark, predicate, term, passage):
    body = owner.text
    if (owner.role != Role.DECISION or owner.relation not in {"decision_criterion", "risk_test", "feasibility_test"}
            or tested.link not in {"name", "paraphrase"} or tested.text != benchmark.text
            or tested.link != benchmark.link or not tested.text.strip() or not owner.subject.strip()
            or not 0 <= tested.start < tested.end <= predicate.start <= term.start < term.end <= benchmark.start
            or not benchmark.start < benchmark.end == predicate.end <= len(body)
            or any(body[x.start:x.end] != x.text for x in (tested, benchmark, term, predicate))
            or body[tested.end:predicate.start].strip()
            or [(s.start, s.end) for s in occurrences(body, keys(tested.text))]
            != [(m.start, m.end) for m in (tested, benchmark)]):
        raise ValueError("Expected one tested subject and one benchmark in the declared predicate")
    prefix = words(body[:tested.start])
    if not prefix or prefix[0].value not in {"does", "do", "will", "can", "could", "would", "should", "might"}:
        raise ValueError("A repeated subject needs a prospective decision question")
    left = _period(body, prefix[0].end, tested.start, tested=True)
    right = _period(body, term.end, benchmark.start, tested=False)
    if keys(left.text)[1:] != keys(right.text)[1:]:
        raise ValueError("Comparison operands have different period bases")
    operator = WordingSpan(predicate.start, term.end, body[predicate.start:term.end])
    parts = keys(operator.text)
    direction = _ORDER.get(term.text.casefold())
    if not direction or len(parts) not in (1, 2) or (len(parts) == 2 and
            parts[0] not in {"be", "remain", "stay"} and _MOVEMENT.get(parts[0]) != direction):
        raise ValueError("The comparison term and change direction must agree")
    tail = keys(body[benchmark.end:])
    subject, visible = keys(owner.subject), keys(tested.text)
    if not subject or not visible or not tail or tail[-1] != "?":
        raise ValueError("Incomplete decision comparison")
    basis = ()
    if len(tail) > 1:
        if (len(tail) < 5 or tail[0] != "on" or tail[1] not in {"a", "an", "the"} or tail[-2] != "basis"):
            raise ValueError("Independent text cannot share a comparison predicate")
        basis = tail[2:-2]
    display_subject = owner.subject
    if subject != visible:
        if (tested.link != "paraphrase" or not basis or subject[:len(basis)] != basis
                or len(subject) <= len(basis)):
            raise ValueError("Unverified subject of a repeated comparison")
        display_subject = owner.subject[words(owner.subject)[len(basis)].start:]
    elif basis and subject[:len(basis)] != basis:
        raise ValueError("Unverified comparison basis")
    if passage not in owner.passage_ids:
        raise ValueError("Missing comparison proof")
    proof = owner.evidence[owner.passage_ids.index(passage)]
    hits = list(_names(proof.text, visible))
    if len(hits) != 1 or not owner.owns(passage, proof):
        raise ValueError("Both comparison operands need the same original named evidence")
    return DecisionComparison(owner.subject, display_subject, tested, benchmark, left, right, operator, direction,
                              passage, original(proof, hits[0]))


def bind_comparison(owner: Fact, tested, benchmark, predicate, term, passage):
    edge = _relation(owner, tested, benchmark, predicate, term, passage)
    return replace(owner, mention=tested, comparison=edge)


def validate_comparison(owner, arguments):
    edge = owner.comparison
    if not edge:
        return
    if len(arguments) != 1:
        raise ValueError("Stale comparison argument count")
    arg, = arguments
    arg.validate_predicate(owner)
    if (edge.tested != owner.mention or arg.relation != "intended_outcome"
            or not owner.owns(edge.passage, arg.evidence[0])
            or _relation(owner, edge.tested, edge.benchmark, arg.predicate, arg, edge.passage) != edge):
        raise ValueError("Stale decision comparison")
