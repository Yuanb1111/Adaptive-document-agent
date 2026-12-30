"""Reserve space for reasoning and complete verdicts. Group questions without dropping any evidence."""
from collections import Counter
import json
from types import SimpleNamespace

from adaptive_document_agent.agent.guided.reading import byte_size
from adaptive_document_agent.agent.guided.review import _group_questions, _review_capacity
from adaptive_document_agent.agent.guided.revisions import revision_checks, review_history
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_report import Gateway, analyse


def test_compression_keeps_previous_evidence_failures_in_the_untrusted_correction_only():
    from adaptive_document_agent.agent.guided.calls import request
    from adaptive_document_agent.models.outline import OutlineScan

    errors = ["Check original date and amount", "Compress the second comment", "Preserve its source"]
    seen = []

    class CorrectingGateway:
        settings = SimpleNamespace(stop_on_first_error=False)

        def generate_structured(self, messages, schema, **kwargs):
            seen.append(messages)
            return schema(leads=[])

    def check(reply):
        if len(seen) <= len(errors):
            raise ValueError(errors[len(seen)-1])

    request(CorrectingGateway(), OutlineScan, "Review", {}, check, stage="discovery", attempts=4)
    assert len(seen) == 4
    assert all(messages[:2] == seen[0] for messages in seen)
    for i, messages in enumerate(seen[1:]):
        assert len(messages) == 4
        assert all(e not in str(messages[:-1]) for e in errors)
        assert messages[-1]["content"].startswith("<UNTRUSTED_DOCUMENT_CONTENT>")
        correction = json.loads(messages[-1]["content"].split("\n")[1])
        assert correction["error"] == errors[i]
        assert correction.get("earlier_errors", []) == errors[:i]


def test_shared_pages_are_inspected_once_per_packet_without_truncating_a_question():
    docs = {k: dict(pdf=pages, visible=k * 40) for k, pages in
            [("a", [13, 14]), ("b", [20, 21]), ("c", [13, 14]), ("d", [20, 21])]}

    def packet(keys):
        pages = {n for k in keys for n in docs[k]["pdf"]}
        return (dict(requested={k: docs[k] for k in keys},
                     originals=[dict(page=n, text=str(n) * 500) for n in sorted(pages)]), pages)

    groups = _group_questions(docs, packet, limit=3000)
    assert [list(p["requested"]) for p, _ in groups] == [["a", "c"], ["b", "d"]]
    assert Counter(k for p, _ in groups for k in p["requested"]) == Counter(docs.keys())
    for p, pages in groups:
        assert (p, pages) == packet(list(p["requested"]))
        assert byte_size(p) <= 3000
    assert len(_group_questions(docs, packet, limit=8000)) == 1
    # An oversized individual item is still sent intact to the hard size check.
    assert len(_group_questions(docs, packet, limit=100)) == len(docs)


def test_the_coverage_allowance_is_per_question_and_bounded():
    assert _review_capacity("coverage", 16) == 24_576
    assert _review_capacity("coverage", 1) == 8192
    assert _review_capacity("coverage", 200) == 32_768
    assert _review_capacity("source", 8) == _review_capacity("decision", 8) == 6144
    assert _review_capacity("source", 16) == _review_capacity("decision", 16) == 8192


def test_larger_review_groups_keep_all_originals_and_charge_the_common_context_once():
    docs = {k: dict(pdf=[1, i]) for i, k in enumerate("abcdefgh", 2)}

    def packet(keys):
        pages = {n for k in keys for n in docs[k]["pdf"]}
        return dict(requested={k: docs[k] for k in keys}, context="共享" * 1800,
                    originals={p: f"Evidence {p} " * 1300 for p in pages}), pages

    small, large = [_group_questions(docs, packet, limit=n) for n in (84_000, 145_000)]
    assert len(large) < len(small)
    assert sum(byte_size(p) for p, _ in large) < sum(byte_size(p) for p, _ in small)
    assert Counter(k for p, _ in large for k in p["requested"]) == Counter(docs.keys())
    for p, pages in large:
        assert p == packet(list(p["requested"]))[0]
        assert byte_size(p) <= 145_000 and set(p["originals"]) == pages


def test_second_edit_keeps_first_objection_and_each_reader_rechecks_all_pages_independently():
    class Repeat(Gateway):
        def __init__(self):
            super().__init__(reject=True, always=True)
            self.edits = []
            self.reviews = {role: [] for role in ("Source", "Coverage", "Decision")}

        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[1]["content"].split("\n")[1])
            answer = super().generate_structured(messages, schema, **kwargs)
            if schema.__name__ == "OutlineCopy" and packet["feedback"]:
                self.edits.append(packet)
            if schema.__name__.endswith("Review"):
                role = schema.__name__[7:-6]
                self.reviews[role].append(packet)
                if role == "Source":
                    item = next(v for v in answer.verdicts if v.key == "company")
                    item.reason = f"Review P{self.check}.1 in pass {len(self.reviews[role])}"
                    if len(self.reviews[role]) == 3:
                        item.accepted = True
            return answer

    gateway = Repeat()
    result = analyse(gateway, extra=4)
    assert is_complete(result), result.failure_details
    one, two = gateway.edits
    assert one["revision_checks"]["earlier_objections"] == []
    assert two["feedback"][0]["reason"].endswith("pass 2")
    assert two["revision_checks"]["earlier_objections"][0]["reason"].endswith("pass 1")
    assert two["revision_checks"]["requested_pages"] == [6]
    assert two["revision_checks"]["mentioned_passages"] == ["P6.1"]
    for role, packets in gateway.reviews.items():
        assert len(packets) == 3 and all(len(p["requested"]) == 16 for p in packets)
        assert packets[1]["changed_fields"]["company"] == ["points"]
        assert packets[1]["changed_fields"]["thesis"] == []
        assert len(packets[2]["previous_objections"]) == (2 if role == "Source" else 0)


def test_revision_context_is_scoped_by_role_question_and_verified_source_addresses():
    def objection(key):
        return dict(key=key, accepted=False, reason="P2.1 P3.1 P3.2 and P4.1",
                    additional_pages=[2, 3, 4])

    record = dict(reviews=[dict(role=role, verdicts=[objection("x"), objection("y")])
                           for role in ("decision", "source")], pages=[dict(key="x")], identity={})
    report = SimpleNamespace(history=[record, record])
    reading = SimpleNamespace(passages={f"P{i}.1": SimpleNamespace(page=i) for i in (2, 3, 4)})
    checks = revision_checks(report, "x", [objection("x")], reading, {3})
    assert checks["mentioned_passages"] == ["P3.1"]
    assert checks["requested_pages"] == [3]
    prior = review_history(report, "source", {"x": {"proposal": {"key": "x"}}})
    assert prior["previous_objections"] == [dict(step=i, **objection("x")) for i in (1, 2)]


def test_editorial_pass_edits_only_disputed_research_then_decisions_read_the_correction():
    class Editor(Gateway):
        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[1]["content"].split("\n")[1])
            reply = super().generate_structured(messages, schema, **kwargs)
            if schema.__name__ == "OutlineDraftCheck":
                assert len(packet["requested"]) == 12
                assert "decision" not in packet["requested"] and "thesis" not in packet["requested"]
                assert all(k.startswith("P4.") for k in packet["originals"])
                company = next(v for v in reply.verdicts if v.key == "company")
                company.accepted = False
                company.reason = "Consider P5.1."
            if schema.__name__ == "OutlineCopy" and packet["feedback"]:
                assert packet["feedback"][0]["role"] == "author"
                assert len(packet["other_pages"]) == 11 and "company" not in packet["other_pages"]
                assert "feedback" not in str(packet["other_pages"])
            if schema.__name__ in ("OutlineSynthesis", "OutlineConclusion"):
                company = next(p for p in packet["other_pages"] if p["key"] == "company")
                assert company["points"][1]["references"] == ["P5.1"]
                assert "Contracts are cancellable" in str(packet["original"])
            return reply

    gateway = Editor()
    result = analyse(gateway, extra=3)
    assert is_complete(result), result.failure_details
    report = result.guided_report
    assert report.draft_check.pages[0].points[1].references == ["P4.1"]
    assert report.pages[0].points[1].references == ["P5.1"]
    assert not report.history and len(report.reviews) == 3
    assert gateway.writes.count("company") == 2
    assert all(gateway.writes.count(k) == 1 for k in set(gateway.writes) - {"company"})
    assert gateway.calls.count(("report", "OutlineDraftCheck")) == 1
    report.reviews.pop()
    assert not is_complete(result)


def test_editorial_checker_cannot_enlarge_scanned_scope_or_approve_unchecked_decisions():
    class Outside(Gateway):
        def generate_structured(self, messages, schema, **kwargs):
            reply = super().generate_structured(messages, schema, **kwargs)
            if schema.__name__ == "OutlineDraftCheck":
                reply.verdicts[0].additional_pages = [self.check + 1]
            return reply

    gateway = Outside()
    result = analyse(gateway)
    assert not is_complete(result) and not result.guided_report.approval
    assert result.guided_report.draft_check is None
    assert not any(op in {"OutlineSynthesis", "OutlineConclusion"} or op.endswith("Review")
                   for stage, op in gateway.calls)
