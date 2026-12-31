"""Sales ledger, billing exports, and reconciliation of session gross."""

from __future__ import annotations

from collections import Counter

from rcc_graph.core.records import Transaction
from rcc_graph.core.text import cents, clean, day, hashid, minute, norm, safe
from rcc_graph.ingest.adapters.entities import link_product, link_staff
from rcc_graph.ingest.context import IngestContext, Row
from rcc_graph.ingest.vocabulary import is_person, product_code, usable


def ledger_row(ctx: IngestContext, tab: str, row: Row) -> bool:
    if tab in ("purchase data", "recurly data"):
        return _billing_row(ctx, tab, row)
    return _sale_row(ctx, row)


def _billing_row(ctx: IngestContext, tab: str, row: Row) -> bool:
    """Index a billing export row so a sale can later be matched to its plan."""
    on, at, buyer = day(row.get(1)), minute(row.get(2)), ctx.pseudonyms.key(row.get(3))
    if not (on and buyer and at):
        return False
    plan = safe(row.get(12), 95) if tab == "recurly data" else ""
    ctx.billing[buyer, on, at, norm(row.get(4))].append((ctx.graph.ref, plan, cents(row.get(5))))
    return True


def _sale_row(ctx: IngestContext, row: Row) -> bool:
    """A Breakdown Sales row.

    Columns: B session, C webinar date, D purchase date, E time, F email, G offer, H repeat flag,
    J amount, K sales rep, L speaker, M source, N journey, P payment.
    """
    graph = ctx.graph
    on, at, buyer = day(row.get(4)), minute(row.get(5)), ctx.pseudonyms.key(row.get(6))
    code, amount = product_code(row.get(7)), cents(row.get(10))
    if not on or not code or amount is None:
        return False
    if buyer:
        Transaction.model_validate(
            {
                "buyer_key": buyer,
                "purchase_date": on,
                "product": code,
                "amount_cents": amount,
                "evidence": graph.ref,
            }
        )
    else:
        graph.logs["purchase missing a usable customer identifier"] += 1

    offer_key = norm(row.get(7))
    key = hashid(buyer, on, at, offer_key, amount) if buyer and at else graph.ref
    sale = graph.source(
        "Sale",
        f"{code} · {on} · {key[:8]}",
        key=key,
        day=on,
        time=at,
        amountCents=amount,
        payment=safe(row.get(16)),
        repeatFlag=clean(row.get(8)),
    )
    if buyer:
        graph.edge(graph.node("Customer", "Customer " + buyer[:12], key=buyer), "PURCHASED", sale, "rule")
    product = link_product(graph, code)
    graph.edge(sale, "OF_PRODUCT", product)
    offer = graph.node("Offer", safe(row.get(7)))
    graph.edge(sale, "FOR_OFFER", offer)
    graph.edge(product, "HAS_OFFER", offer)
    graph.edge(sale, "IN_MONTH", graph.node("Month", on[:7]))
    link_staff(graph, row.get(11), "Sales rep", sale)
    if is_person(row.get(12)):
        graph.edge(sale, "ATTRIBUTED_TO", graph.node("Presenter", safe(row[12])))
    if usable(row.get(13)):
        graph.edge(sale, "VIA", graph.node("Channel", safe(row[13])))
    if usable(row.get(14)):
        graph.edge(sale, "FOLLOWED", graph.node("Journey", safe(row[14]), key="sales:" + norm(row[14])))

    ctx.sales_to_match.append(((buyer, on, at, offer_key), sale, amount))
    webinar_day = day(row.get(3))
    if norm(row.get(13)) in ("cart", "phone") and webinar_day:
        ctx.attribution[webinar_day, clean(row.get(2)), norm(row.get(12))].append((amount, sale, graph.ref))
    graph.metric("ledger", code, on, sale, amount)
    return True


def reconcile(ctx: IngestContext) -> None:
    """Reproduce the report's Cart + Phone formula per session, then match sales to billing plans."""
    ctx.graph.domain = "Company"
    _reconcile_sessions(ctx)
    _match_plans(ctx)


def _reconcile_sessions(ctx: IngestContext) -> None:
    graph = ctx.graph
    multiplicity = Counter((check.day, check.session, check.speaker) for check in ctx.checks)
    for check in ctx.checks:
        key = (check.day, check.session, check.speaker)
        rows = ctx.attribution.get(key, [])
        total = sum(amount for amount, _, _ in rows)
        unambiguous = multiplicity[key] == 1 and bool(check.session and check.speaker)
        if total == check.amount:
            graph.logs["gross formula reproduced"] += 1
        else:
            graph.logs["gross formula mismatch"] += 1
            graph.conflicts.append(
                {
                    "reason": "cart and phone calculation differs",
                    "ref": check.ref,
                    "day": check.day,
                    "product": "DIT",
                    "reported": check.amount,
                    "calculated": total,
                    "support": [ref for _, _, ref in rows],
                }
            )
            if not rows or not unambiguous:
                continue
            graph.ref = rows[0][2]
            graph.metric("recomputed_gross", "DIT", check.day, check.webinar, total)
        if unambiguous:
            for _, sale, ref in rows:
                graph.ref = ref
                graph.edge(sale, "CREDITED_TO", check.webinar, "rule")


def _match_plans(ctx: IngestContext) -> None:
    graph = ctx.graph
    for key, sale, amount in ctx.sales_to_match:
        matched = ctx.billing.get(key, [])
        if len(matched) != 1:
            graph.logs["ambiguous or missing billing match"] += 1
            continue
        graph.ref, plan, billed = matched[0]
        graph.logs["matched by masked customer, date, minute and offer"] += 1
        if billed != amount:
            graph.logs["billing amount differs from sales amount"] += 1
        if usable(plan):
            graph.edge(sale, "ON_PLAN", graph.node("Plan", plan), "rule")
    ctx.billing.clear()
    ctx.sales_to_match.clear()
