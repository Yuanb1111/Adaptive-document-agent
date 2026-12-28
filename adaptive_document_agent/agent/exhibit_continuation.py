"""Prove a sentence-initial attribution without moving the author's quote boundaries."""
import re

from adaptive_document_agent.services.relation_spans import keys, occurrences, original, words

from .change_evidence import _cut, direction_of
from .change_series import _sequential
from .chart_operating_timing import _CAUSE
from .exhibit_causality import _direction_kind, _statements
from .exhibit_level_evidence import printed_levels
from .exhibit_periods import mentions

COUNTERWEIGHTS = frozenset({"offset", "offsets", "offsetting", "counterbalanced"})


def _reference(link, plan):
    """Separate a directed reference from a genuine predicate within the same link."""
    tokens = words(link.text)
    terms = tuple(token.value for token in tokens)
    if (len(terms) < 4 or terms[0] not in {"this", "these", "the", "those"}
            or direction_of(terms[1]) != plan.direction):
        raise ValueError("The follow-up must resume the same directed change")
    subject = keys(plan.source_subject)
    display = keys(plan.display_subject)
    # A source determiner may be absent in the repeated name only when all
    # remaining words exactly match the independently bound displayed label.
    determiner = subject and subject[0] in {"our", "the", "its", "their"}
    if not display or not (subject == display or determiner and subject[1:] == display):
        raise ValueError("An unqualified continuation cannot introduce a measure alias")
    named = terms[2] == "in"
    start = 2
    if named:
        start += 1
        name = subject if terms[start:start+len(subject)] == subject else display
        if terms[start:start+len(name)] != name:
            raise ValueError("The follow-up names a different measure")
        start += len(name)
    if terms[start:start+1] not in {("was",), ("were",), ("is",), ("are",)}:
        raise ValueError("Expected the complete subject of a follow-up attribution")
    predicate = terms[start+1:]
    if predicate[:1] in {("primarily",), ("mainly",), ("largely",), ("principally",)}:
        predicate = predicate[1:]
    if len(predicate) > 2 or not _CAUSE.fullmatch(" ".join(predicate)):
        raise ValueError("Missing or qualified attribution in the follow-up link")
    return _cut(link, tokens[1].start, tokens[1].end), named


def _covered(statement, link, graph, role):
    """Every list entry must keep its original attachment, including counterweights."""
    branches = sorted((b for b in graph.branches if statement.start <= b.reason.start < statement.end),
                      key=lambda b: b.reason.start)
    cursor = link.end
    previous = None
    for branch in branches:
        gap = statement.text[cursor-statement.start:branch.reason.start-statement.start]
        if branch.reason.start < cursor or branch.reason.end > statement.end:
            raise ValueError("Overlapping or detached reason in a continued attribution")
        if branch.parent:
            # A child can explain the immediately preceding signed item. It
            # cannot bridge a list separator, switch owners or change its role.
            if (not previous or previous.node != branch.parent or not previous.measure
                    or previous.measure.end != cursor or branch.role != "contributes"
                    or not cursor < branch.link.start < branch.link.end < branch.reason.start
                    or gap.strip() != branch.link.text
                    or not re.fullmatch(r"(?:(?:primarily|mainly|largely|principally) )?"
                                        r"(?:arising from|resulting from|due to|because of|attributable to|"
                                        r"driven by|caused by|explained by|owing to)",
                                        " ".join(branch.link.text.casefold().split()))):
                raise ValueError("A continued reason must directly explain its own component")
        elif (branch.link != link or branch.role != role
              or not re.fullmatch(r"\s*[,;]?\s*(?:and\s+)?(?:\((?:[0-9]+|[a-z]|[ivxlcdm]+)\)\s*)?", gap, re.I)):
            raise ValueError("Unbound text or mismatched role in a continued attribution")
        cursor = branch.reason.end
        previous = branch
    if statement.text[cursor-statement.start:].strip() not in {"", ".", "。"}:
        raise ValueError("Unaccounted source material after a continued attribution")


def _backward_comparison(event, names, dates, marker):
    """Two named levels in latest-first order must share one factual change predicate."""
    first, second = names
    later, earlier = (d.source for d in dates)
    if not (first.end <= later.start < later.end <= marker.start < marker.end <= second.start
            and second.end <= earlier.start):
        raise ValueError("The change must connect the two named, dated levels")
    bridge = keys(event.text[later.end-event.start:marker.start-event.start])
    # A parenthetical breakdown can precede the relative clause. It cannot
    # introduce its own subject for the change or qualify it as a forecast.
    if bridge[:1] == (",",):
        bridge = bridge[1:]
    if bridge[:2] == ("consisting", "of") or bridge[:1] in {("including",), ("comprising",)}:
        if "," not in bridge or set(bridge) & {"but", "while", "whereas", ";"}:
            raise ValueError("Detached breakdown in a comparison")
        last_comma = max(i for i, term in enumerate(bridge) if term == ",")
        bridge = bridge[last_comma+1:]
    if bridge[-1:] in {("an",), ("a",)}:
        bridge = bridge[:-1]
    if bridge not in {(), ("representing",), ("which", "represented"), ("which", "was"),
                      ("which", "represents"), ("which", "is")}:
        raise ValueError("An independent or qualified change cannot explain these levels")


def repeated_metric(event, subject, display):
    """A determiner on the second, explicitly repeated name cannot stand for a different metric."""
    if not subject or subject[0] not in {"our", "the", "its", "their"} or subject[1:] != display:
        return False
    names = list(occurrences(event.text, display))
    qualified = list(occurrences(event.text, subject))
    return (len(names) == 2 and len(qualified) == 1 and qualified[0].end == names[1].end
            and keys(event.text[:qualified[0].start])[-1:] == ("from",)
            and keys(event.text[:names[0].start]) in {(), ("we", "had"), ("we", "reported")})


def _directed_event(event, plan):
    """An unnamed reference must not resume a second movement in the same sentence."""
    dates = mentions(event)
    if len(dates) < 2 or keys(event.text[dates[-1].source.end-event.start:]) not in {(), (".",), ("。",)}:
        raise ValueError("Expected a complete comparison ending with its own date")
    subject, display = keys(plan.source_subject), keys(plan.display_subject)
    if repeated_metric(event, subject, display):
        subject = display
    names = [original(event, hit) for hit in occurrences(event.text, subject)]
    amounts = printed_levels(event, [p.source for p in dates])
    if not amounts and len(dates) == 2:
        # Ratios can be printed without a suffix. Here verify only the syntax
        # of the resumed statement. dimensionless_pair still requires both
        # literal decimal cells, their common physical row and the two dates.
        amounts = [_cut(event, *m.span()) for m in re.finditer(
            r'(?<![\w.,])[0-9]+\.[0-9]+(?![\w.,%])', event.text)
            if not any(d.source.start < event.start+m.end() and event.start+m.start() < d.source.end
                       for d in dates)]
    if len(names) == 1 and amounts:
        if len(amounts) != len(dates) or not _sequential(event, names[0], amounts, dates, plan.direction):
            raise ValueError("An intervening measure separates the change from its attribution")
        return
    markers = [t for t in words(event.text) if _direction_kind(t.value)]
    if len(markers) != 1 or len(dates) != 2 or len(names) not in (1, 2):
        raise ValueError("Ambiguous change before a follow-up attribution")
    marker, = markers
    if len(names) == 2:
        _backward_comparison(event, names, dates, _cut(event, marker.start, marker.end))
        return
    # Without printed amounts only a direct connection between dates is provable.
    before = keys(event.text[names[0].end-event.start:dates[0].source.start-event.start])
    between = keys(event.text[dates[0].source.end-event.start:dates[1].source.start-event.start])
    if before != (marker.value, "from") or between not in {("to",), ("to", "the")}:
        raise ValueError("Both dates must belong to the same change")


def _adjacent(proof, earlier, later):
    gap = proof.text[earlier.end-proof.start:later.start-proof.start]
    return not gap.strip() and not re.search(r"\n\s*\n", gap)


def _resumed_offset(statement, plan):
    """An explicit continuation on another measure owns its own offsets."""
    terms = keys(statement.text)
    if not COUNTERWEIGHTS.intersection(terms):
        return False
    if terms[0] in {"this", "it", "these", "those"}:
        return True
    if len(terms) < 3 or terms[0] != "the" or not direction_of(terms[1]):
        return False
    return terms[2] != "in" or any(occurrences(statement.text, keys(plan.display_subject)))


def continued_marker(proof, event, links, graph, plan):
    """Check whole adjacent statements. A direction in a link can only qualify a full list."""
    statements = tuple(_statements(proof))
    # A locator may end immediately before the physical full stop. Do not
    # trim a qualifier, a list item or a competing subject to make it fit.
    sentence = next((s for s in statements if s.start == event.start), None)
    if (not sentence or plan.window or sentence.page != event.page
            or sentence.text[:event.end-event.start] != event.text
            or sentence.text[event.end-event.start:] not in {"", ".", "。"}):
        raise ValueError("The follow-up requires its complete original event")
    following = statements[statements.index(sentence)+1:]
    link = min(links, key=lambda ref: ref.start)
    if (not following or not following[0].start <= link.start < link.end <= following[0].end
            or not _adjacent(proof, sentence, following[0])):
        raise ValueError("The attribution must immediately follow the reported event")
    # Check the complete source opening even when the author separately
    # located the predicate. Keep the declared link and its exact offsets.
    opening = _cut(following[0], 0, link.end-following[0].start)
    marker, named = _reference(opening, plan)
    _covered(following[0], link, graph, "contributes")
    covered = {link}
    if len(following) > 1 and _resumed_offset(following[1], plan):
        next_sentence = following[1]
        offsets = {b.link for b in graph.branches if not b.parent and b.role == 'offsets'
                   and next_sentence.start <= b.link.start < b.link.end <= next_sentence.end}
        if len(offsets) != 1 or not _adjacent(proof, following[0], next_sentence):
            raise ValueError("Missing continued counterweight")
        offset, = offsets
        # The submitted reference remains the exact predicate. Test the real
        # opening from the adjacent sentence, including its pronoun and verb.
        opening = next_sentence.text[:offset.end-next_sentence.start]
        if not re.fullmatch(r"(?:this|it|these) (?:was|were|is|are) (?:(?:partly|partially|fully|entirely) )?"
                            r"(?:offset|counterbalanced) by", " ".join(keys(opening))):
            raise ValueError("An offset cannot change the resumed subject or direction")
        _covered(next_sentence, offset, graph, "offsets")
        covered.add(offset)
    if covered != links:
        raise ValueError("A later statement cannot borrow this attribution")
    if any(_direction_kind(t.value) for t in words(sentence.text)):
        _directed_event(sentence, plan)
        return None  # The reported movement itself must still prove the direction.
    if not named or "respectively" not in keys(event.text):
        raise ValueError("Only a named, paired series can take its direction from a follow-up")
    return marker
