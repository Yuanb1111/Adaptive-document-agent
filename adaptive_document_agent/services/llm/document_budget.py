"""Document-level Standard API ledger. Use integer nanodollars for all decisions.

Rate snapshot 2026-12-24, https://developers.openai.com/api/docs/pricing
Only text requests at Standard tier without chargeable tools are supported.
A lost response leaves its entire reservation outstanding across restarts.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
import sqlite3

from .request_priority import is_optional

USD = 1_000_000_000
STRICT = 4 * USD
LIMIT = 5 * USD
LUNA = "gpt-6-luna"
TERRA = "gpt-6.1-terra"
SOL = "gpt-6.2-sol"
WINDOW = 1_050_000
BREAK = 272_000
# Per-token nanodollars, in ordinary input, read, 30-minute write, 12-hour write, output order.
RATES = {
    LUNA: (100, 10, 125, 250, 500),
    TERRA: (1000, 50, 1250, 2500, 5000),
    SOL: (2000, 100, 2500, 5000, 10000),
}
TARGETS = {LUNA: 800_000_000, TERRA: USD, SOL: 1_400_000_000}
PRICE_VERSION = "openai-standard-text-2026-12-24"


class BudgetStop(RuntimeError):
    """Do not transmit. Preserve the funded work already captured."""


class InsufficientFunds(BudgetStop):
    """There is not enough headroom for this request under the current policy."""


class StrictModeStop(InsufficientFunds):
    """There is room in the ledger, but strict mode excludes this kind of work."""


def _count(n: int) -> int:
    if type(n) is not int or n < 0:
        raise ValueError("Missing or invalid token count")
    return n


@dataclass(frozen=True)
class Usage:
    inputs: int
    outputs: int  # Includes reasoning. Never add it again.
    reads: int = 0
    writes: int | None = None  # Unknown is distinct from zero.
    long_writes: int = 0

    def price(self, model: str, *, conservative: bool = False) -> int:
        if model not in RATES:
            raise BudgetStop("No Standard text price for this model")
        inputs, outputs = _count(self.inputs), _count(self.outputs)
        read, extended = _count(self.reads), _count(self.long_writes)
        write = (_count(self.writes) if self.writes is not None
                 else (inputs - read - extended if conservative else 0))
        regular = _count(inputs - read - write - extended)
        if write < 0 or inputs > WINDOW or outputs > 128_000:
            raise ValueError("Inconsistent usage breakdown")
        plain, cached, short, long, generated = RATES[model]
        source = regular * plain + read * cached + write * short + extended * long
        if inputs > BREAK:
            return 2 * source + 3 * generated * outputs // 2
        return source + generated * outputs


class Ledger:
    """One account per document, including retries, comparisons and unsettled calls."""

    def __init__(self, path: Path, document: str):
        if not document:
            raise ValueError("Missing source identity")
        self.path, self.document = Path(path), document
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY, doc TEXT, price TEXT)")
            db.execute("INSERT OR IGNORE INTO account VALUES (1,?,?)", (document, PRICE_VERSION))
            if tuple(db.execute("SELECT doc,price FROM account WHERE id=1").fetchone()) != (document, PRICE_VERSION):
                raise BudgetStop("Document or price snapshot does not match this comparison")
            db.execute("""CREATE TABLE IF NOT EXISTS calls (
                run TEXT, seq INTEGER, arm TEXT, stage TEXT, operation TEXT, model TEXT,
                state TEXT, reserved INTEGER, estimate INTEGER, upper INTEGER,
                input_bound INTEGER, output_bound INTEGER, inputs INTEGER, outputs INTEGER,
                reads INTEGER, writes INTEGER, long_writes INTEGER, strict INTEGER,
                PRIMARY KEY(run, seq))""")

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            db.row_factory = sqlite3.Row
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    @staticmethod
    def _spent(db):
        return db.execute("SELECT coalesce(sum(upper),0) FROM calls").fetchone()[0]

    def reserve(self, run, seq, arm, stage, operation, model, input_bound, output_bound, *,
                protected=0, essential=True, extended=False):
        """Atomically fund one physical request plus remaining required work."""
        if not run or not stage or not operation or _count(seq) < 1 or arm not in {"A", "B"}:
            raise ValueError("A request needs run, sequence, arm, stage and operation")
        if arm == "A" and model != LUNA:
            raise BudgetStop("Baseline requires Luna")
        if not _count(input_bound) or not _count(output_bound):
            raise BudgetStop("An uncapped call is not eligible")
        hold = Usage(input_bound, output_bound, long_writes=input_bound if extended else 0).price(
            model, conservative=True)
        with self._transaction() as db:
            used = self._spent(db)
            if used + hold + _count(protected) > LIMIT:
                raise InsufficientFunds("Shared USD 5 ceiling or protected review funds would be exceeded")
            strict = used + hold >= STRICT
            if strict and (not essential or is_optional()):
                raise StrictModeStop("Only required work is allowed in strict mode")
            if db.execute("SELECT 1 FROM calls WHERE run=? AND seq=?", (run,seq)).fetchone():
                raise BudgetStop("Request identity already reserved or settled")
            db.execute("""INSERT INTO calls
                (run,seq,arm,stage,operation,model,state,reserved,upper,input_bound,output_bound,strict)
                VALUES (?,?,?,?,?,?,'pending',?,?,?,?,?)""",
                (run,seq,arm,stage,operation,model,hold,hold,input_bound,output_bound,int(strict)))
        return hold

    def settle(self, run, seq, usage: Usage):
        """Use actual counters even on failed validation. Never release unknown usage."""
        problem = False
        with self._transaction() as db:
            row = db.execute("SELECT * FROM calls WHERE run=? AND seq=?", (run, seq)).fetchone()
            if not row or row["state"] != "pending":
                raise BudgetStop("No outstanding reservation for this response")
            estimate = usage.price(row["model"])
            upper = usage.price(row["model"], conservative=True)
            problem = (usage.inputs > row["input_bound"] or usage.outputs > row["output_bound"]
                       or upper > row["reserved"])
            db.execute("""UPDATE calls SET state=?,estimate=?,upper=?,inputs=?,outputs=?,
                          reads=?,writes=?,long_writes=? WHERE run=? AND seq=?""",
                       ("disputed" if problem else "settled", estimate, max(upper,LIMIT) if problem else upper,
                        usage.inputs,usage.outputs,usage.reads,usage.writes,usage.long_writes,run,seq))
        if problem:
            raise BudgetStop("Usage exceeded its bound. Further spending blocked for reconciliation")

    def import_observed(self, rows):
        """Idempotent import of verified usage from prior attempts on this same PDF."""
        with self._transaction() as db:
            for run, seq, stage, op, usage in rows:
                estimate = usage.price(LUNA)
                upper = usage.price(LUNA, conservative=True)
                expected = (run,seq,"A",stage,op,LUNA,"historical",upper,estimate,upper,
                            usage.inputs,usage.outputs,usage.inputs,usage.outputs,
                            usage.reads,usage.writes,usage.long_writes,0)
                db.execute("INSERT OR IGNORE INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",expected)
                saved = db.execute("SELECT * FROM calls WHERE run=? AND seq=?",(run,seq)).fetchone()
                if tuple(saved) != expected:
                    raise BudgetStop("Prior usage changed")

    def report(self):
        with self._transaction() as db:
            total = self._spent(db)
            items = [dict(row) for row in db.execute(
                """SELECT arm,run,model,state,count(*) AS requests,sum(inputs) AS inputs,
                   sum(outputs) AS outputs,sum(reads) AS cached_input,sum(writes) AS writes,
                   count(*)-count(writes) AS unknown_writes,sum(estimate) AS estimate_nusd,
                   sum(upper) AS committed_nusd FROM calls GROUP BY arm,run,model,state
                   ORDER BY arm,run,model,state""")]
        return dict(document_sha256=self.document, price_snapshot=PRICE_VERSION, unit="USD",
                    estimated_usd=sum(r["estimate_nusd"] or 0 for r in items)/USD,
                    committed_usd=total/USD, available_usd=max(0, LIMIT-total)/USD,
                    strict=total>=STRICT, hard_limit_usd=LIMIT/USD, entries=items)
