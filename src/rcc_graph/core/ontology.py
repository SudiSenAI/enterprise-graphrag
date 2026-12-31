"""The graph contract: every node label and every legal (source, relation, target) triple.

This is a one-to-one transcription of the notebook's schema (54 labels, 59 relation
types, 219 triples) and is pinned by tests/golden/ontology.json. Changing it changes
the graph, so treat an edit here as a schema migration.
"""

from __future__ import annotations

from collections.abc import Iterable

NAMESPACE = "rcc_company_v3"
SNAPSHOT_SCHEMA = 3

CAMPAIGN_KINDS = ("EmailCampaign", "SMSCampaign", "PushCampaign")
_CAMPAIGNS = " ".join(CAMPAIGN_KINDS)
_WORK = f"{_CAMPAIGNS} Webinar Product Sale Journey Creative DatabaseAsset Project Fulfillment"

# (source labels, relation, target labels). Labels are space separated.
_TRIPLES: tuple[tuple[str, str, str], ...] = (
    # Provenance
    ("Dataset", "INCLUDES", "Workbook"),
    ("Workbook", "HAS_TAB", "Worksheet"),
    ("Worksheet Document", "HAS_BLOCK", "SourceBlock"),
    (
        "Worksheet",
        "CONTAINS",
        f"{_WORK} Audience ProductMetric Document Change FeatureRequest Article KPI Risk Priority Scenario "
        "Region Plant Page Offer Room Targeting ReportedRevenue Spend Performance",
    ),
    # People
    ("Employee", "RESPONSIBLE_FOR", "Responsibility"),
    ("Employee", "ASSIGNED", "Responsibility"),
    ("Employee", "MANAGES", _WORK),
    ("Employee", "BROADCASTS", _WORK),
    ("Employee", "WRITES_COPY_FOR", _WORK),
    ("Employee", "MODERATES", _WORK),
    ("Employee", "SELLS", _WORK),
    ("Employee", "SUPPORTS", _WORK),
    ("Employee", "OWNS", _WORK),
    ("Employee", "WRITES_DECK_FOR", _WORK),
    ("Presenter", "SCHEDULED_FOR", "Webinar"),
    ("Presenter", "REPORTED_FOR", "Webinar"),
    ("Presenter", "HOST_LISTED_FOR", "Webinar"),
    ("Presenter", "MENTORS", "Fulfillment"),
    ("Presenter", "FEATURED_IN", _CAMPAIGNS),
    # Products and rooms
    ("Product", "BELONGS_TO", "Brand BusinessUnit"),
    ("Product", "HAS_OFFER", "Offer"),
    ("Product", "HAS_ROOM", "Room"),
    ("Room", "USES_FUNNEL", "Funnel"),
    ("Room Funnel", "USES_PAGE", "Page"),
    ("Room", "USES_LIST", "Audience"),
    ("CampaignLabel", "IDENTIFIES", "Product"),
    ("Page", "LINKS_TO", "Offer"),
    ("Targeting", "PITCHES", "Product"),
    ("Targeting", "BASED_ON", "Product"),
    # Campaigns and sessions
    (f"{_CAMPAIGNS} Webinar Journey Creative Fulfillment", "PROMOTES", "Product"),
    (f"{_CAMPAIGNS} Webinar", "TARGETS", "Audience"),
    (f"{_CAMPAIGNS} Webinar", "EXCLUDES", "Audience"),
    (_CAMPAIGNS, "HAS_LABEL", "CampaignLabel"),
    (_CAMPAIGNS, "ABOUT", "Webinar"),
    ("Journey", "PART_OF", "Project"),
    ("Webinar", "IN_ROOM", "Room"),
    # Sales and revenue
    ("Customer", "PURCHASED", "Sale"),
    ("Sale", "OF_PRODUCT", "Product"),
    ("Sale", "CREDITED_TO", "Webinar"),
    ("Sale", "FOR_OFFER", "Offer"),
    ("Sale", "ON_PLAN", "Plan"),
    ("Sale", "VIA", "Channel"),
    ("Sale", "FOLLOWED", "Journey"),
    ("Sale", "ATTRIBUTED_TO", "Presenter"),
    ("Sale ReportedRevenue Performance Spend MonthlyRevenue", "IN_MONTH", "Month"),
    ("ReportedRevenue", "FOR_SESSION", "Webinar"),
    ("ReportedRevenue Spend Performance MonthlyRevenue", "FOR_PRODUCT", "Product"),
    ("ReportedRevenue", "ROLLS_UP_TO", "MonthlyRevenue"),
    # Engineering, editorial and text claims
    ("FeatureRequest", "REQUESTS", "Capability"),
    ("Change", "CHANGES", "Control"),
    ("Priority", "REPORTS", "Issue"),
    ("Article", "COVERS", "Topic Ticker"),
    ("Employee Capability Control", "USES", "Tool"),
    ("Capability Control Responsibility", "AFFECTS", "Tool Product Audience"),
    ("Document", "MENTIONS", "Capability Control Issue Responsibility Topic Product Employee Tool Audience"),
    # Aurora planning
    ("Risk", "AFFECTS", "Department"),
    ("Risk Priority", "OWNED_BY", "Position"),
    ("Product", "BUILT_AT", "Plant"),
    ("Plant Product KPI", "IN_REGION", "Region"),
    ("KPI", "FOR_UNIT", "BusinessUnit"),
)


def _build_rules(triples: Iterable[tuple[str, str, str]]) -> dict[str, frozenset[tuple[str, str]]]:
    rules: dict[str, set[tuple[str, str]]] = {}
    for sources, relation, targets in triples:
        pairs = {(a, b) for a in sources.split() for b in targets.split()}
        rules.setdefault(relation, set()).update(pairs)
    return {relation: frozenset(pairs) for relation, pairs in rules.items()}


RULES = _build_rules(_TRIPLES)
KINDS = frozenset(kind for pairs in RULES.values() for pair in pairs for kind in pair)

# Set by the loader; an adapter may never write them.
RESERVED_PROPERTIES = frozenset({"id", "name", "kind", "ref", "domain", "build", "uid", "embedding", "namespace"})

# Labels that always receive a vector embedding.
CORE_LABELS = frozenset(
    """Product Brand Employee Presenter Responsibility Capability Control Tool Issue
    Risk Priority Department Position Plant Region Project Journey Room Funnel FeatureRequest Change
    CampaignLabel Channel Offer Plan Page Topic Ticker Audience Worksheet BusinessUnit Document""".split()
)


def is_legal(source_kind: str, relation: str, target_kind: str) -> bool:
    return (source_kind, target_kind) in RULES.get(relation, frozenset())
