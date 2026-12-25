"""Present the session's own API receipts. Never read a cross-session budget here."""
from collections import defaultdict
from html import escape

from adaptive_document_agent.services.llm.costs import summarize_usage
from adaptive_document_agent.services.llm.document_budget import LUNA, SOL, TERRA

TEAM = {LUNA: "Luna", TERRA: "Terra", SOL: "Sol"}


def receipt_currency(records, *, sponsored):
    # The funded transport admits only the USD rate card. Older timeout
    # entries lacked a currency, so keep them with that model's other calls.
    # Never infer a price, token count or billing currency for another provider.
    if not sponsored:
        return records
    return [
        {**row, "cost_currency": "USD"}
        if row.get("model") in TEAM and not row.get("cost_currency")
        and not (row.get("cost_details") or {}).get("currency")
        else row for row in records
    ]


def _money(entry):
    if not entry["priced_calls"]:
        return "—" if entry["calls"] else "0.0000"
    low, high = entry["known_cost_min"], entry["known_cost_max"]
    digits = 4 if low >= 0.0001 or not high else 8
    value = f"{low:,.{digits}f}"
    if high != low:
        upper = f"{high:,.{digits}f}"
        if upper == value:
            value, upper = f"{low:,.8f}", f"{high:,.8f}"
        if upper != value:
            value += "–" + upper
    return value if entry["complete"] else "≥ " + value


def _tokens(records, key):
    counted = [r[key] for r in records if r.get(key) is not None]
    if records and not counted:
        return "—"
    partial = len(counted) < len(records) or any(
        a.get("status") == "failed" for r in records for a in r.get("attempts", []))
    return ("≥ " if partial else "") + f"{sum(counted):,}"


def _line(model, records, currency):
    # The stage/call download and the displayed amounts use the same rates
    # and cached-input discounts, including paid validation failures.
    if records:
        entry, = summarize_usage(records)["by_currency"]
        amount = _money(entry)
        complete = entry["complete"]
    else:
        amount, complete = "0.0000", True
    return dict(model=model, calls=len(records), currency=currency,
                inputs=_tokens(records, "input_tokens"), outputs=_tokens(records, "output_tokens"),
                amount=amount, complete=complete)


def usage_breakdown(records, *, sponsored=False):
    """One subtotal per currency. A cache hit is never a provider receipt."""
    groups = defaultdict(list)
    for row in receipt_currency(records, sponsored=sponsored):
        if not row.get("cache_hit"):
            currency = row.get("cost_currency") or (row.get("cost_details") or {}).get("currency") or "unknown"
            groups[currency].append(row)
    if not groups and sponsored:
        groups["USD"] = []
    tables = []
    for currency, items in groups.items():
        models = {key: [] for key in TEAM} if sponsored and currency == "USD" else {}
        for row in items:
            model = row.get("resolved_model") or row.get("model") or "—"
            if sponsored and row.get("model") in TEAM and str(model).startswith(row["model"] + "-"):
                model = row["model"]
            models.setdefault(str(model), []).append(row)
        rows = [_line(name, calls, currency) for name, calls in models.items()]
        tables.append((rows, _line(None, items, currency)))
    return tables


def _cells(row):
    return "".join(f"<td>{escape(str(row[key]))}</td>" for key in ("calls", "inputs", "outputs", "amount"))


def usage_html(records, *, sponsored=False):
    sections = []
    for rows, total in usage_breakdown(records, sponsored=sponsored):
        name = escape(str(total["currency"]))
        heading = ("模型用量" if sponsored else "Model usage")
        titles = ("模型", "调用", "输入 Token", "输出 Token", "费用估算") if sponsored else (
            "Model", "Calls", "Input tokens", "Output tokens", "Est. cost")
        label = ("合计" if sponsored else "Total") if total["complete"] else (
            "已知小计" if sponsored else "Known subtotal")
        body = []
        for row in rows:
            model = row["model"]
            title = escape(TEAM.get(model, model))
            if not row["calls"]:
                title += '<small>未调用</small>'
            elif model in TEAM:
                title += f' <small>{escape(model)}</small>'
            body.append(f'<tr><th scope="row">{title}</th>{_cells(row)}</tr>')
        fields = "".join(f'<th scope="col">{c}</th>' for c in titles)
        sections.append(
            f'<div class="fourier-usage"><table><caption>{heading} <span>{name}</span></caption>'
            f'<thead><tr>{fields}</tr></thead><tbody>{"".join(body)}</tbody>'
            f'<tfoot><tr><th scope="row">{label}</th>{_cells(total)}</tr></tfoot></table></div>')
    return "".join(sections)
