"""Divide the verdicts, never the evidence or the other pages being compared."""
from functools import partial

from .calls import by_key, request, research_workers, together


def question_packets(packet, workers):
    """At higher configured parallelism share one frozen comparison across bounded requests."""
    requested = packet["requested"]
    # Reserve enough lanes for all three readers. Small jobs and the paced
    # reserve use the original single request and incur no extra input cost.
    if workers < 6 or len(requested) <= 4:
        yield packet
        return
    groups = min(4, (len(requested) + 3) // 4)
    keys = list(requested)
    for i in range(groups):
        subset = keys[i * len(keys) // groups:(i + 1) * len(keys) // groups]
        yield dict(packet, requested={k: requested[k] for k in subset},
                   context_questions={k: v for k, v in requested.items() if k not in subset})


def check_questions(gateway, schema, task, packet, scanned):
    """Require exactly the assigned keys on every response before exposing any edits."""
    scope = set(scanned)
    # Each reader still compares the entire manuscript. Dividing the output
    # keys must not also divide the room to reason over that shared input.
    tokens = max(8192, 1536 * len(packet["requested"]))

    def check(part):
        keys = part["requested"]

        def verify(answer):
            by_key(answer.verdicts, keys)
            for verdict in answer.verdicts:
                if not set(verdict.additional_pages) <= scope:
                    raise ValueError("Use only original pages in the scanned scope")

        return request(gateway, schema, task, part, verify, stage="report", tokens=tokens).verdicts

    jobs = [partial(check, part) for part in question_packets(packet, research_workers(gateway))]
    votes = [v for batch in together(gateway, jobs) for v in batch]
    indexed = by_key(votes, packet["requested"])
    return [indexed[k] for k in packet["requested"]]
