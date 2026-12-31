"""Seventeen small synthetic workbooks that exercise every adapter and tab mode.

All people, amounts and addresses are invented. Shapes follow the real tabs.
"""

from __future__ import annotations

from datetime import date, datetime, time

from rcc_graph.ingest.context import Row, Rows, SheetTab


def _row(*cells: object) -> Row:
    return {i: v for i, v in enumerate(cells, 1) if v is not None and str(v).strip()}


def _tab(title: str, *rows: Row, visibility: str = "visible", url: str = "") -> SheetTab:
    numbered: Rows = [(i, r) for i, r in enumerate(rows, 1) if r]
    return SheetTab(title, visibility, numbered, url)


def _reporting() -> list[SheetTab]:
    header = _row("Ref", "Session", "Date", "Time", "Speaker", "Comments", None, None, None, None, None, "Cart", "Phone",
                  "Gross Revenue")  # fmt: skip
    stats = _tab(
        "Summary Webinar Stats",
        _row("Title"),
        _row("note"),
        _row("x"),
        header,
        {1: "a", 2: "S1", 3: datetime(2026, 1, 5), 4: "8:15 AM", 5: "Nora Vale", 6: "strong close", 14: 5990},
        {1: "b", 2: 2.0, 3: "2026-01-06", 4: time(10, 30), 5: "Nora Vale and Otis Finch", 14: "$1,000.50"},
        {1: "c", 2: "S3", 3: "01/07/2026", 4: "3:30 PM ET", 5: "Otis Finch", 14: 0},
        {1: "d", 2: "S4", 3: "2026-01-08", 5: "Otis Finch", 14: 100},
        {1: "e", 2: "S5", 3: "2026-01-09", 4: "09:00", 5: "DIT", 14: 0},
        {1: "f", 2: "S6", 3: "2026-02-10", 4: "09:00", 5: "Otis Finch", 14: 0},
        {1: "g", 2: "S7", 3: "2026-02-11", 4: "09:00", 5: "Otis Finch"},
        {1: "h", 2: "S8", 3: "2026-01-12", 4: "09:00", 5: "Otis Finch", 14: 700},
        {1: "i", 2: "S8", 3: "2026-01-12", 4: "09:00", 5: "Otis Finch", 14: 800},
        {1: "j", 2: "S9", 3: "2026-01-13", 4: "11:00", 5: "Otis Finch", 14: 50},
        {1: "j", 2: "S9", 3: "2026-01-13", 4: "11:00", 5: "Otis Finch", 14: 50},
        {1: "k", 2: "S10", 3: "2026-03-01", 4: "11:00", 5: "Otis Finch", 14: 0},
        {1: "l", 2: "S11", 3: "2025-01-05", 4: "11:00", 5: "Otis Finch", 14: 4000},
        url="https://docs.google.com/spreadsheets/d/x/edit#gid=401389969",
    )
    sales_header = _row("#", "Session", "Webinar Date", "Purchase Date", "Time", "Email", "Offer", "Repeat", "x", "Amount",
                        "Sales Rep", "Speaker", "Source", "Journey", "y", "Payment")  # fmt: skip

    def sale(session: object, webinar: object, bought: object, at: object, email: object, offer: str, amount: object,
             rep: object = "Kira Stone", speaker: str = "Nora Vale", source: str = "Cart",
             journey: object = "Winter Flow") -> Row:  # fmt: skip
        return _row("1", session, webinar, bought, at, email, offer, "No", None, amount, rep, speaker, source, journey, None,
                    "Card 4111")  # fmt: skip

    sales = _tab(
        "Breakdown Sales",
        sales_header,
        sale("S1", "2026-01-05", "2026-01-05", "9:01 AM", "ann@example.com", "Daily Income Trader Annual", 2995),
        sale(
            "S1",
            "2026-01-05",
            "2026-01-05",
            "9:05 AM",
            "bob@example.com",
            "DIT",
            2995,
            "Kira Stone, Lev Marsh",
            source="Phone",
        ),
        sale(
            2.0,
            "2026-01-06",
            "2026-01-06",
            "11:00",
            "cat@example.com",
            "DIT UNL",
            1000.50,
            speaker="Nora Vale and Otis Finch",
        ),
        sale("S3", "2026-01-07", "2026-01-07", "16:00", "dan@example.com", "DIT", 400, speaker="Otis Finch"),
        sale("S6", "2026-02-10", "2026-02-10", "16:00", None, "DIT", 0, speaker="Otis Finch"),
        sale("S3", "2026-01-07", "2026-01-08", None, "eve@example.com", "ZDM", 50, source="Email", journey="n/a"),
        sale(
            "S1",
            "2026-01-05",
            "2026-01-05",
            "9:01 AM",
            "ann@example.com",
            "Daily Income Trader Annual",
            2995,
            source="Other",
        ),
        sale("S1", "bad", "bad", "9:01", "x@example.com", "DIT", 1),
        sale("S1", "2026-01-05", "2026-01-05", "9:01", "x@example.com", "DIT", "n/a"),
        visibility="hidden",
    )
    recurly = _tab(
        "Recurly Data",
        _row("Date", "Time", "Email", "Offer", "Amount"),
        {
            1: "2026-01-05",
            2: "9:01 AM",
            3: "ann@example.com",
            4: "Daily Income Trader Annual",
            5: 2995,
            12: "Annual Plan",
        },
        {1: "2026-01-05", 2: "9:05 AM", 3: "BOB@example.com ", 4: "dit", 5: 2990, 12: "n/a"},
        {1: "2026-01-06", 2: "11:00", 3: "cat@example.com", 4: "DIT UNL", 5: 1000.5, 12: "Unlimited"},
        {1: "2026-01-06", 2: "11:00", 3: "cat@example.com", 4: "DIT UNL", 5: 1000.5, 12: "Unlimited"},
        {1: "not a date", 3: "cat@example.com"},
    )
    purchase = _tab(
        "Purchase Data",
        _row("Date", "Time", "Email", "Offer", "Amount"),
        {1: "2026-01-07", 2: "16:00", 3: "dan@example.com", 4: "DIT", 5: 400},
    )
    notes = _tab(
        "Loose Notes",
        _row("Product", "Email Address", "Note", "Flag"),
        _row("DIT", "zed@example.com", "call +1 555-123-4567 or www.example.com", True),
        _row("NOPE", None, "#N/A", "password: hunter2"),
    )
    return [stats, sales, recurly, purchase, notes, _tab("Empty Tab", visibility="hidden")]


def _tracking() -> list[SheetTab]:
    header = _row("Product", "Date", "Time", "Host", "Co-host", "List", "Suppress", "Deck Copywriter",
                  "Cart Rev (Estimated)", "Telesales Rev (Estimated)", "Total Rev")  # fmt: skip
    january = _tab(
        "January",
        header,
        _row(
            "DIT",
            "2026-01-05",
            "8:15 AM",
            "Nora Vale",
            "Otis Finch",
            "VIP List",
            "Refund List",
            "Mia Reed",
            3000,
            2900,
            5900,
        ),
        _row("ZDM", datetime(2026, 1, 6), "14:00", "Danny Quill", None, "Options + IRA", None, None, 100, 50, 150),
        _row("JKT", "2026-01-07", "16:00", "JKT", "TDL", None, None, None, 100, 50, 900),
        _row("DIT", "2026-01-07", "3:30 PM", "Otis Finch", None, None, None, None, 500, 0, 500),
        _row("DIT", "2026-01-20", "3:30 PM", "Otis Finch", None, "Ghost", None, "Mia Reed", None, None, 0),
        _row("DIT", "2026-01-21", None, "Otis Finch"),
        _row("Monday"),
        _row("DIT", "2026-01-12", "09:00", "Otis Finch", None, None, None, None, 10, 10, 20),
    )
    march = _tab(
        "March",
        header,
        _row("DIT", "2026-03-01", "11:00", "Otis Finch", None, None, None, None, 250, 0, 250),
        _row("DIT", "2026-03-02", "11:00", "Otis Finch", None, None, None, None, 75.25, 0, 75.25),
    )
    legend = _tab(
        "Legend",
        _row("Code", "Name", "Brand"),
        _row("ZDM (daily)", "Zero Day Example", "Example Brand"),
        _row("QRS", "Quick Return Service", "none"),
        _row("Product", "x"),
    )
    mirror = _tab(
        "DIT - Import",
        _row("a"),
        _row("b"),
        _row("c"),
        _row("header"),
        {3: "2026-01-05", 4: "8:15 AM", 14: 5990},
        {3: "2026-01-06", 4: "10:30", 14: 999},
        {3: "2026-01-25", 4: "10:30", 14: 1234.56},
        {3: "2026-01-26", 4: "10:30", 14: 0},
        {3: "2026-01-27", 14: 5},
    )
    evergreen = _tab(
        "Evergreen",
        _row("Date", "x", "Product"),
        {1: "2026-01-02", 3: "DIT", 10: "Evergreen Replay v2"},
        {1: "2026-01-03", 3: "ZDM"},
        {1: "2026-01-04"},
    )
    return [january, march, legend, mirror, evergreen]


def _broadcast() -> list[SheetTab]:
    guide = _tab(
        "Promo Reference Guide",
        _row("Brand", "Manager", "Copywriter", "Code", "Title"),
        _row("Example Brand", "Pia Holt", "Mia Reed", "DIT", "Daily Income Example"),
        _row("Other Brand", "Pia Holt & Ravi Lund", "TBD", "NEW1", "New One"),
        _row("Other Brand", "Pia", "x", "NEW 2", "Spaced"),
        _row("Other Brand"),
    )
    bible = _tab(
        "2026 Bible Matrix",
        {2: "Pia Holt", 3: "Sent", 5: "Sol Beck", 7: "2026-07-04", 8: "7:00 AM", 9: "DIT holiday promo NEW1", 11: "VIP List",
         12: "Trial List", 14: "Refund List", 15: "DIT Label", 17: "Email"},
        {2: "Pia Holt", 5: "Sol Beck", 7: "2026-07-05", 9: "ZDM text", 11: "VIP List", 17: "SMS"},
        {7: "no date", 9: "ignored"},
        {2: "Pia Holt", 7: "2026-07-06", 9: "mail bob@example.com"},
    )  # fmt: skip
    archive = _tab(
        "2025 SMS Matrix Archive",
        _row(
            "2025-07-04",
            "Pia Holt",
            "Sent",
            "Sol Beck",
            "9:00",
            "JKT text today",
            None,
            "Trial List",
            "Refund List",
            "Label A",
        ),
    )
    push = _tab(
        "Mobile App Push",
        _row("Date"),
        {1: "2026-05-01", 2: "Pia Holt", 3: "Sol Beck", 4: "Live", 5: "12:00", 6: "DIT", 11: "Push title", 15: "App Users",
         16: "Muted", 17: "Label B"},
        {1: "2026-05-02", 6: "??", 12: "Fallback ZDM body"},
    )  # fmt: skip
    journeys = _tab(
        "Journey Tracker",
        _row("Journey", "Owner", "Project", "Status", "x", "From", "Modified"),
        _row("DIT Welcome", "Kira Stone", "Onboarding", "Active", None, "2026-01-01", "2026-02-01"),
        _row("Winter Flow", "Tess", "none", "Paused"),
        _row("n/a"),
    )
    labels = _tab("Campaign Labels", _row("h"), _row(None, "DIT Label", None, None, "ZDM and JKT label"), _row("x"))
    copy = _tab("2026 Copy", _row("Writer", "Title"), _row("Mia Reed", "DIT spring sequence"), _row("Mia Reed"))
    change = _tab(
        "Changelog",
        _row("2026-02-02", "Email", "Moved the suppression list to the new sync tool"),
        _row("2026-02-03", "SMS", "12"),
        _row("2026-02-04"),
    )
    sms = _tab(
        "SMS",
        _row("Date", "Send Time", "Message", "List", "Suppression", "Brand Manager", "Broadcaster", "Campaign Label",
             "Speaker", "Status"),
        _row("2026-04-01", "10:00", "TDL flash", "Trial List", "Refund List", "Pia Holt", "Sol Beck", "Label A", "Nora Vale",
             "Sent"),
        _row("2026-04-02", None, None, "Trial List"),
    )  # fmt: skip
    dit_sms = _tab(
        "DIT SMS",
        _row("Date", "Session", "x", "Send", "Message", "List"),
        _row("2026-01-05", "8:15 AM", None, "7:45 AM", "Join us live", "VIP List"),
        _row("2026-01-19", "8:15 AM", None, "7:45 AM", "No such session", "VIP List"),
        _row("2026-01-19", None, None, "7:45 AM", None),
    )
    template = _tab("SMS Matrix Template", _row("Date", "Message"), _row("2026-01-01", "DIT placeholder"))
    directory = _tab("SMS List Directory", _row("Name", "Code"), _row("Trial List", "998877"))
    return [guide, bible, archive, push, journeys, labels, copy, change, sms, dit_sms, template, directory]


def _aurora() -> list[SheetTab]:
    return [
        _tab("Product Line Mapping", _row("Product", "Unit", "Category", "x", "Plant", "Region", "y", "Stage"),
             _row("Gear A", "Drives", "Core", None, "Plant One", "North", None, "Mature"),
             _row("Gear B", "Drives", "Core", None, "Plant One", None)),
        _tab("KPI Targets", _row("Month", "Quarter", "Region", "Unit", "KPI", "Target", "Note"),
             _row("Jan", "Q1", "North", "Drives", "Yield", 0.95, "stretch"), _row("Feb", "Q1", "North", "Drives", "Scrap", 3)),
        _tab("Manufacturing Plant Status", _row("Plant", "Region", "x", "Risk", None, None, None, "Constraint"),
             _row("Plant One", "North", None, "High", None, None, None, "Labour"), _row("Plant Two", "South", None, "Low")),
        _tab("Regional Forecast Assumptions", _row("Region", "Outlook"), _row("North", "Growing"), _row("East", "Flat")),
        _tab("Risk Flags", _row("Risk", "Severity", "Department", "x", "Status", "Owner"),
             _row("Supplier delay", "High", "Procurement", None, "Open", "VP Supply")),
        _tab("Executive Priority Tracker", _row("Priority", "Owner", "Status", "x", "y", "Note"),
             _row("Stabilise output", "COO", "Red", None, None, "Line two keeps stopping after sensor faults")),
        _tab("Scenario Assumptions", _row("Scenario", "Growth"), _row("Base case", 0.04)),
        _tab("Unmapped", _row("Product"), _row("DIT")),
    ]  # fmt: skip


def _schedule() -> list[SheetTab]:
    header = _row("Product", "Date", "Time (EST)", "Presenter", "Sales Rep", "Moderator", "Lists", "Email Lists", "Suppressions",
                  "Webinar Room Name")  # fmt: skip
    return [
        _tab("Live Schedule 2026", header,
             _row("DIT", "2026-01-05", "8:15 AM", "Nora Vale", "Kira Stone", "Tess Moor", "VIP List", "Trial List", "Refund List",
                  "Room Blue"),
             _row("DIT?", "2026-02-03", "11:00 PM", "Otis Finch"),
             _row("SHOW TIME", "2026-02-03", "11:00 PM", "Otis Finch"),
             _row("A VERY LONG PRODUCT", "2026-02-03", "11:00 PM", "Otis Finch"),
             _row("DIT", "2026-02-04", None, "Otis Finch")),
        _tab("Cart QC", _row("x", "QC", "y", "Date", "Product", "z", "Offer"),
             {2: "Pass", 4: "2026-01-02", 5: "DIT", 7: "Annual Bundle", 13: "none"}, {5: "ZDM"}, {2: "Pass"}),
        _tab("Room Links", _row("Product", "Room"), _row("DIT", "https://example.com/room")),
    ]  # fmt: skip


def _calendar() -> list[SheetTab]:
    """The date row comes first and the "List" header sits in a later row, as in the real calendar."""
    return [
        _tab(
            "Week 1",
            {3: datetime(2026, 1, 5), 4: "2026-01-06", 5: date(2026, 1, 7), 6: "1/8/2026"},
            {1: "x", 2: "List", 3: "Monday", 4: "Tuesday"},
            {2: "VIP List", 3: "DIT morning note", 4: "No send", 5: "ZDM recap", 6: "off"},
            {2: "Trial List", 3: "DIT morning note", 4: "Monday", 6: "TDL and JKT double send"},
            {2: "tbd", 3: "ignored, no audience"},
            {2: "VIP List", 3: "see https://example.com/x"},
            {2: "VIP List"},
        ),
        _tab(
            "Week 2",
            {4: datetime(2026, 1, 12), 5: datetime(2026, 1, 13)},
            {3: "List"},
            {3: "App Users", 2: "ignored", 4: "IRA replay", 5: "DIT morning note"},
        ),
        _tab("Notes", _row("free text")),
    ]


def synthetic_workbooks() -> dict[int, list[SheetTab]]:
    kpis = [
        _tab("January DIT by day 2026", _row("t"), _row("u"), _row("Date", "Net Rev", "Daily Spend"),
             _row("2026-01-01", 500, 400), _row("2026-01-02", 600.25), _row("2026-01-03", None, 100), _row("2026-02-01", 9, 9),
             _row("Total", 1, 1)),
        _tab("Summary", _row("Metric"), _row("Total")),
    ]  # fmt: skip
    return {
        1: _reporting(),
        2: [_tab("CTA Links", _row("Page", "Placement", "Offer"), _row("Home hero", "Top", "Annual Bundle"), _row("Footer", "Bottom"),
                 _row("https://example.com")), _tab("Other", _row("x"), _row("DIT"))],
        3: _aurora(),
        4: _broadcast(),
        5: _tracking(),
        6: [_tab("Live Room Info", _row("Product"), _row("sub"), _row("DIT", "Room Blue", "Daily", None, None, None, "Zoom", None,
                 "VIP List", "Funnel A", "Landing A"), _row("ZDM", None, "Backup Room"), _row("n/a")),
            _tab("Feature Requests", _row("Request"), _row("Add calendar reminders to the room portal", None, None, "Planned"))],
        7: _schedule(),
        8: kpis,
        9: [_tab("Push Stats", _row("Product", "Opens"), _row("DIT", 12), _row("Unknown", 1))],
        10: _calendar(),
        11: [_tab("Schedule", _row("Class"), _row("DIT Office Hours", "DIT and ZDM", "Coaching", "Nora Vale", "Weekly"))],
        12: [_tab("DBs", _row("h"), _row("1", "x", "prod-db-main", "Yes", "No", "Ravi Lund"), _row("2"))],
        13: [_tab("News", _row("Action", "Link", "Title", "Ticker"), _row("Publish", "l", "Rates steady", "SPY"), _row("Hold", "l2"))],
        14: [_tab("Challenge SMS", _row("Date", "Time", "Message", "List"), _row("2026-06-01", "9:00", "MTS challenge", "Trial List")),
             _tab("App Notifications", _row("Date", "Time", "Title", "Segment"), _row("2026-06-02", "9:00", "TWW alert", "App Users"))],
        15: [_tab("KPIs 2026", _row("Date", "Time EST", "Host"), _row("2026-01-05", "8:15 AM", "Nora Vale"),
                  _row("2026-01-15", "8:15 AM", "Tim")),
             _tab("SMS Schedule", _row("banner"), _row("Date", "Time", "Message", "List"), _row("2026-01-05", "8:00", "Starts soon",
                  "VIP List")),
             _tab("STTLive Email KPIs", _row("Date", "Time", "Subject", "List"), _row("2026-01-05", "6:00", "DIT opens today",
                  "VIP List"))],
        16: [_tab("October", _row("Pitch", "Based on"), _row("DIT", "ZDM"), _row("DIT"))],
        17: [_tab("Tracker", _row("Topic", "Action", "Title"), _row("Risk control", "Edit", "Three rules"), _row(None, "Edit", "Untagged"),
                  _row("Lonely topic"))],
    }  # fmt: skip


CUSTOMER_KEY = "synthetic-key-for-tests-only"

# Deterministic stand-in for the local model, keyed by job kind.
CANNED_CLAIMS = {
    "change": {"feature": "suppression list", "system": "sync tool"},
    "request": {"feature": "calendar reminders", "system": "room portal"},
    "issue": {"feature": "sensor faults", "system": ""},
}

PROSE_CLAIM = {
    "entities": [{"label": "Tool", "name": "Klaviyo"}, {"label": "Topic", "name": "absent from the text"}],
    "relationships": [
        {
            "source": {"label": "Employee", "name": "Nora Vale"},
            "predicate": "ASSIGNED",
            "target": {"label": "Responsibility", "name": "Moderator"},
            "quote": "Nora Vale is assigned to Moderator",
        },
        {
            "source": {"label": "Tool", "name": "Klaviyo"},
            "predicate": "ASSIGNED",
            "target": {"label": "Responsibility", "name": "Moderator"},
            "quote": "Nora Vale is assigned to Moderator",
        },
    ],
}
