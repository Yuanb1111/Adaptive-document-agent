"""High-throughput reviews retain every assignment and every reader's evidence."""
from collections import Counter, defaultdict
from contextvars import ContextVar
import json
from threading import Event, Lock, get_ident
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.calls import research_workers, together
from adaptive_document_agent.agent.guided.checks import check_questions, question_packets
from adaptive_document_agent.agent.guided.publication import require_approved
from adaptive_document_agent.models.outline import OutlineRevisionCheck
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_report import Gateway, analyse


def test_slot_refill_keeps_input_order_and_carries_request_context():
    context = ContextVar("request-test")
    context.set("active")
    advanced = Event()

    def long_task():
        assert advanced.wait(timeout=5)
        return context.get()

    def next_task():
        advanced.set()
        return "third"

    recorded = []
    assert together(SimpleNamespace(discovery_workers=2), [long_task, lambda: "short", next_task],
                    on_completed=lambda value: recorded.append((get_ident(), value))) == [
        "active", "short", "third"]
    assert recorded[0] == (get_ident(), "short")
    assert {tid for tid, _ in recorded} == {get_ident()} and len(recorded) == 3


def test_no_remaining_requests_are_prequeued_after_an_exception():
    def reject():
        raise ValueError("missing receipt")

    gateway = SimpleNamespace(discovery_workers=8, using_review_reserve=True)
    assert research_workers(gateway) == 3
    with pytest.raises(ValueError, match="missing receipt"):
        together(gateway, [reject] * 3 + [lambda: pytest.fail("unexpected send")])


@pytest.mark.parametrize("count", [1, 4, 5, 9, 12, 16, 18])
def test_partitions_cover_each_key_once_while_retaining_the_exact_other_questions(count):
    requested = {str(k): {"visible": f"wording {k}"} for k in range(count)}
    packet = dict(requested=requested, originals={"P8.1": "10 m"}, leads=[1, 5])
    assert list(question_packets(packet, 3)) == [packet]
    groups = list(question_packets(packet, 8))
    assert [k for p in groups for k in p["requested"]] == list(requested)
    assert 1 <= len(groups) <= 4
    for p in groups:
        others = p.get("context_questions", {})
        assert not (p["requested"].keys() & others.keys())
        assert p["requested"] | others == requested
        assert p["originals"] == packet["originals"] and p["leads"] == packet["leads"]


def test_invalid_verdict_in_one_batch_cannot_be_borrowed_from_another():
    class Misrouted:
        discovery_workers = 8
        settings = SimpleNamespace(stop_on_first_error=True)

        def generate_structured(self, messages, schema, **kwargs):
            record = json.loads(messages[1]["content"].split("\n")[1])
            keys = list(record["requested"])
            keys[-1] = next(iter(record["context_questions"]))
            return schema(verdicts=[dict(key=k, accepted=True, reason="Checked") for k in keys])

    with pytest.raises(ValueError, match="each requested key"):
        check_questions(Misrouted(), OutlineRevisionCheck, "Check",
                        dict(requested={str(i): {} for i in range(12)}), {2})


def test_split_editorial_and_whole_deck_coverage_rejoin_before_any_release():
    class Parallel(Gateway):
        discovery_workers = 8

        def __init__(self):
            super().__init__(reject=True)
            self.records = defaultdict(list)
            self.lock = Lock()

        def generate_structured(self, messages, schema, **kwargs):
            name = schema.__name__
            if name in {"OutlineCoverageReview", "OutlineDraftCheck"}:
                record = json.loads(messages[1]["content"].split("\n")[1])
                if name == "OutlineDraftCheck":
                    assert "context_questions" in messages[0]["content"]
                    assert Counter(record["verdict_order"]) == Counter(record["requested"].keys())
                else:
                    assert "context_questions" not in record
                with self.lock:
                    self.records[name].append(record)
            return super().generate_structured(messages, schema, **kwargs)

    gw = Parallel()
    result = analyse(gw)
    assert is_complete(result), result.failure_details
    require_approved(result)
    report = result.guided_report
    assert len(report.history) == 1 and report.history[0]["repair_keys"] == ["company"]
    assert len(report.draft_check.verdicts) == 12
    keys = [s.key for s in report.outline.sections]
    assert len(report.reviews) == 3 and len({r.digest for r in report.reviews}) == 1
    for review in report.reviews:
        assert [v.key for v in review.verdicts if v.accepted] == keys
    drafts = gw.records["OutlineDraftCheck"]
    assert len(drafts) == 3
    assert Counter(k for p in drafts for k in p["requested"]) == Counter(s.key for s in report.outline.research)
    groups = gw.records["OutlineCoverageReview"]
    assert len(groups) == 2
    for group in groups:
        assert set(group["requested"]) == set(keys)
        assert group["verdict_order"] == keys
        assert group["leads"] == [v.model_dump() for v in report.leads]
        for route in report.routes:
            assert group["requested"][route.key]["priorities"] == route.priorities
    assert groups[0]["originals"].items() <= groups[1]["originals"].items()
    assert groups[1]["changed_fields"]["company"] == ["points"]
