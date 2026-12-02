"""GetMovely MCP server: the demand index as a tool (GM-167).

buyer_demand answers "are buyers looking in this area" from the website's own
index (app/demand.py, built by crawler/gm_build_demand.py): how many distinct
people and how many distinct AI assistants asked GetMovely about a postcode
district in the last 30 days, and what kind of thing they asked. The index
shows a district only at three or more distinct askers, so for most districts
the honest answer is "too little to show", and the tool says that instead of a
small number that could be one person's search.

Loaded by gm_mcp.py through register(core); see gm_mcp_homes.py for why this
module neither imports gm_mcp nor uses stringified annotations.

Wired since 0.7.0 (2026-12-01). The call log keeps `area` for it (_ARG_AREAS).
Asking about demand is not demand: crawler/gm_build_demand.py does not count
this tool.
"""
from typing import Annotated

from pydantic import Field
from mcp.server.mcpserver import Context

SRC_DEMAND = ("GetMovely demand index: distinct people on getmovely.co.uk and distinct AI assistants on its MCP "
              "server asking about a postcode district, last 30 days. Interest on one website, not offers or "
              "sales. Method and limits: https://getmovely.co.uk/demand#method")
NATIONAL = {"england and wales", "england", "wales", "national", "uk", "all", "everywhere"}


def register(core):
    mcp, READ, logged = core.mcp, core.READ, core.logged
    _get, _ok, ToolFailure = core._get, core._ok, core.ToolFailure
    PUBLIC = core.PUBLIC

    NOTES = [
        "A count is a distinct asker, not a number of searches: one asker making a thousand searches is one.",
        "A person is counted once a day (the website keeps no cookie, so the same person on two days counts "
        "twice). An assistant that names itself is counted once for the whole period.",
        "This is interest seen on GetMovely only. It is not the number of buyers in a district, and it is "
        "not offers or sales. Say so when you quote it.",
    ]

    @mcp.tool(title="Buyer demand in a postcode district", annotations=READ)
    @logged("buyer_demand")
    async def buyer_demand(
        area: Annotated[str, Field(
            min_length=2, max_length=60,
            description="A postcode district such as 'SW19', 'BS7' or 'M6' (a full postcode is accepted; only "
                        "the district is used), a place named as a whole ('London', 'Leeds'), or 'England and "
                        "Wales' for the national figures and the districts most asked about.")],
        ctx: Context = None,
    ) -> dict:
        """How much interest GetMovely has seen in an area in the last 30 days: the number of
        distinct people on the website and distinct AI assistants (asking for someone) who asked
        about a postcode district, counted apart, what they asked about (homes for sale there,
        what sold there, one particular home, homes not for sale), where the district ranks among
        the districts shown, and how many of its homes were opened. Use it for "are buyers
        looking in my area", "is there demand for homes in BS7", "which areas are people asking
        about".

        A district is shown only when at least three distinct askers asked about it; below that
        the answer has `shown: false` and no figure, which means too little to show, not zero
        interest. It measures interest on GetMovely alone, not the market: for prices and how
        fast homes sell use area_overview, and for one home's own demand its owner can use
        https://getmovely.co.uk/tools/home-demand."""
        text = area.strip()
        if text.lower() in NATIONAL:
            d = await _get("/api/demand", {}, ctx)
            return _ok(area="England and Wales", window_days=d.get("window_days"),
                       people=d.get("people"), assistants=d.get("assistants"),
                       districts_asked_about=d.get("districts_asked"),
                       districts_asked_about_by_more_than_one=d.get("districts_two_or_more"),
                       districts_shown=d.get("districts_shown"),
                       homes_opened=d.get("homes_opened"),
                       asked_about=d.get("kinds"),
                       districts=[{"postcode_district": r.get("outcode"), "council": r.get("name"),
                                   "people": r.get("people"), "assistants": r.get("assistants"),
                                   "askers": r.get("askers"), "rank": r.get("rank"),
                                   **({"example_in_getmovely_documentation": True} if r.get("example") else {})}
                                  for r in (d.get("districts") or [])[:40]],
                       shown_at_askers=d.get("min_askers"), notes=NOTES,
                       url=f"{PUBLIC}/demand", sources=[SRC_DEMAND])
        d = await _get("/api/demand", {"area": text}, ctx, soft=(400,))
        if d.get("ok") is False:
            raise ToolFailure(f"GetMovely: {d.get('error') or 'give a postcode district, for example SW19'}",
                              status=400)
        base = dict(window_days=d.get("window_days"), shown=bool(d.get("shown")),
                    shown_at_askers=d.get("min_askers"), summary=d.get("say"), notes=NOTES,
                    sources=[SRC_DEMAND])
        if d.get("kind") == "place":
            return _ok(area=d.get("place"), kind="place",
                       people=d.get("people"), assistants=d.get("assistants"), askers=d.get("askers"),
                       hint="A place is counted as itself and never spread over its districts; ask for one "
                            "postcode district for a district figure.",
                       url=f"{PUBLIC}/demand", **base)
        return _ok(area=d.get("outcode"), kind="postcode district", council=d.get("name"),
                   people=d.get("people"), assistants=d.get("assistants"), askers=d.get("askers"),
                   asked_about=d.get("asked_about"),
                   rank=d.get("rank"), districts_shown=d.get("of"),
                   homes_opened=d.get("homes_opened_30"),
                   example_note=d.get("note"),
                   last_90_days=d.get("last_90_days"),
                   url=f"{PUBLIC}/demand?oc={d.get('outcode')}", **base)
