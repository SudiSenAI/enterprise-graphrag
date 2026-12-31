"""The finite set of multi-hop patterns the service may run. No Cypher is ever generated."""

from __future__ import annotations

from typing import Any

from rcc_graph.core.text import norm
from rcc_graph.graphdb.client import GraphClient, Rows
from rcc_graph.ingest.vocabulary import product_code

PATTERNS: dict[str, str] = {
    "roles": "(e:Employee)-[:RESPONSIBLE_FOR|ASSIGNED]->(r:Responsibility)",
    "journeys": "(e:Employee)-[:OWNS]->(j:Journey)-[:PROMOTES]->(p:Product)",
    "journey_projects": "(e:Employee)-[:OWNS]->(j:Journey)-[:PART_OF]->(p:Project)",
    "rooms": "(p:Product)-[:HAS_ROOM]->(r:Room)-[:USES_FUNNEL]->(f:Funnel)",
    "pages": "(p:Product)-[:HAS_ROOM]->(r:Room)-[:USES_PAGE]->(f:Page)",
    "sales": "(e:Employee)-[:SELLS]->(s:Sale)-[:OF_PRODUCT]->(p:Product)",
    "buyers": "(c:Customer)-[:PURCHASED]->(s:Sale)-[:OF_PRODUCT]->(p:Product)",
    "plans": "(c:Customer)-[:PURCHASED]->(s:Sale)-[:ON_PLAN]->(p:Plan)",
    "customers": ("(c:Customer)-[:PURCHASED]->(s:Sale)-[:CREDITED_TO]->(w:Webinar)<-[:REPORTED_FOR]-(t:Presenter)"),
    "presenters": "(t:Presenter)-[:REPORTED_FOR]->(w:Webinar)-[:PROMOTES]->(p:Product)",
    "reported": (
        "(e:Employee)-[:SELLS]->(s:Sale)-[:CREDITED_TO]->(w:Webinar)"
        "<-[:FOR_SESSION]-(f:ReportedRevenue)-[:ROLLS_UP_TO]->(m:MonthlyRevenue)"
    ),
    "moderators": "(e:Employee)-[:MODERATES]->(w:Webinar)-[:PROMOTES]->(p:Product)",
    "staff_and_host": "(e:Employee)-[:MODERATES]->(w:Webinar)<-[:SCHEDULED_FOR]-(t:Presenter)",
    "copies": "(e:Employee)-[:WRITES_COPY_FOR]->(c:Creative)-[:PROMOTES]->(p:Product)",
    "decks": "(e:Employee)-[:WRITES_DECK_FOR]->(w:Webinar)-[:PROMOTES]->(p:Product)",
    "sms_session": "(c:SMSCampaign)-[:ABOUT]->(w:Webinar)<-[:REPORTED_FOR]-(t:Presenter)",
    "sms_sales": "(c:SMSCampaign)-[:ABOUT]->(w:Webinar)<-[:CREDITED_TO]-(s:Sale)<-[:SELLS]-(e:Employee)",
    "targets": "(p:Product)<-[:PITCHES]-(t:Targeting)-[:BASED_ON]->(b:Product)",
    "fulfillment": "(t:Presenter)-[:MENTORS]->(w:Fulfillment)-[:PROMOTES]->(p:Product)",
    "developers": "(e:Employee)-[:SUPPORTS]->(a:DatabaseAsset)",
    "features": "(f:FeatureRequest)-[:REQUESTS]->(c:Capability)",
    "changes": "(c:Change)-[:CHANGES]->(t:Control)",
    "issues": "(o:Position)<-[:OWNED_BY]-(p:Priority)-[:REPORTS]->(i:Issue)",
    "risk": "(o:Position)<-[:OWNED_BY]-(r:Risk)-[:AFFECTS]->(d:Department)",
    "plants": "(p:Product)-[:BUILT_AT]->(t:Plant)-[:IN_REGION]->(r:Region)",
    "kpis": "(u:BusinessUnit)<-[:FOR_UNIT]-(k:KPI)-[:IN_REGION]->(r:Region)",
    "articles": "(a:Article)-[:COVERS]->(t)",
    "documents": "(d:Document)-[:MENTIONS]->(m)",
    "pdf_roles": "(d:Document)-[:MENTIONS]->(e:Employee)-[:ASSIGNED]->(r:Responsibility)",
    "campaign_roles": (
        "(r:Responsibility)<-[:RESPONSIBLE_FOR]-(e:Employee)-[:BROADCASTS]->(c:EmailCampaign)-[:PROMOTES]->(p:Product)"
    ),
}
for _medium in ("Email", "SMS", "Push"):
    for _role, _relations in (("team", "MANAGES|BROADCASTS"), ("manager", "MANAGES"), ("broadcast", "BROADCASTS")):
        PATTERNS[_medium + _role] = f"(e:Employee)-[:{_relations}]->(c:{_medium}Campaign)-[:PROMOTES]->(p:Product)"
    for _use, _relations in (("audience", "TARGETS"), ("excluded", "EXCLUDES")):
        PATTERNS[_medium + _use] = f"(a:Audience)<-[:{_relations}]-(c:{_medium}Campaign)-[:PROMOTES]->(p:Product)"
    PATTERNS[_medium + "all"] = f"(c:{_medium}Campaign)-[:PROMOTES]->(p:Product)"

MAX_PATHS = 250


def trace(
    db: GraphClient,
    build: str,
    pattern: str,
    *,
    product: str = "",
    person: str = "",
    domain: str = "Company",
    start: str = "",
    end: str = "",
    contains: str = "",
    limit: int = 12,
) -> Rows:
    """Run one predefined pattern against one revision. User input only ever travels as parameters."""
    if pattern not in PATTERNS:
        raise ValueError("Unknown pattern. Choose one of " + ", ".join(sorted(PATTERNS)))
    where = ["head(nodes(path)).build = $build", "head(nodes(path)).domain = $domain"]
    if product:
        where.append(
            "any(x IN nodes(path) WHERE (x:Product AND x.name = $sku) OR x.product = $sku OR "
            "(x:Sale AND EXISTS { MATCH (x)-[:OF_PRODUCT]->(:Product {name: $sku}) }))"
        )
    if person:
        where.append("any(x IN nodes(path) WHERE (x:Employee OR x:Presenter OR x:Customer) AND toLower(x.name) = $who)")
    if contains:
        where.append("any(x IN nodes(path) WHERE toLower(x.name) CONTAINS $keyword)")
    if start or end:
        where.append("any(x IN nodes(path) WHERE x.day >= $start AND x.day <= $end)")
    if pattern == "campaign_roles":
        where.append("r.name = 'Broadcaster'")
    parameters: dict[str, Any] = {
        "build": build,
        "domain": domain,
        "sku": product_code(product),
        "who": norm(person),
        "keyword": norm(contains),
        "start": start or "0000",
        "end": end or "9999",
        "limit": max(1, min(MAX_PATHS, limit)),
    }
    return db.read(
        f"MATCH path = {PATTERNS[pattern]} WHERE {' AND '.join(where)} "
        "RETURN [v IN nodes(path) | v.id] AS ids, [e IN relationships(path) | type(e)] AS rels, "
        "[e IN relationships(path) | e.ref] AS refs, [v IN nodes(path) WHERE v.day IS NOT NULL | v.day][0] AS day "
        "ORDER BY coalesce(day, '') DESC, ids LIMIT $limit",
        **parameters,
    )


def neighbours(db: GraphClient, build: str, ids: list[str], limit: int) -> Rows:
    """Business edges around the given nodes, leaving out structural containment."""
    if not ids:
        return []
    return db.read(
        """UNWIND $ids AS id
           MATCH (a:RCCEntity {uid: $prefix + id})-[r]-(b:RCCEntity)
           WHERE NOT type(r) IN ['CONTAINS', 'HAS_BLOCK', 'IN_MONTH', 'HAS_TAB']
           RETURN [a.id, b.id] AS ids, [type(r)] AS rels, [r.ref] AS refs LIMIT $limit""",
        ids=ids,
        prefix=build + "|",
        limit=limit,
    )
