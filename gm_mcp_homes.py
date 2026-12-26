"""GetMovely MCP server: the per-home tools added in 0.2.0, and later ones.

sale_history, energy_performance, price_check, compare_homes and
find_address_from_sale_history (0.2.0), negotiation_brief (0.4.1), buyer_checks
(0.4.4) and price_estimate (0.9.0). Each composes existing public Flask routes
(the address report, the address card, the price-trend series, the address
search, the price estimate); none reads the database or adds a fact the website
does not show.

Loaded by gm_mcp.py through register(core). This module never imports gm_mcp:
run as a script that file runs as __main__, and importing it again under its own
name would build a second server object with half the tools on each.

No `from __future__ import annotations` here on purpose: the tool signatures
use names that exist only inside register() (AKey), which Python 3.14 resolves
lazily through the closure; stringified annotations would look them up in the
module globals and fail.
"""
from typing import Annotated, Literal

from pydantic import Field
from mcp.server.mcpserver import Context

PT_LABEL = {"D": "detached houses", "S": "semi-detached houses", "T": "terraced houses", "F": "flats"}

CAVEATS = [
    "Arithmetic on public sale records, not a valuation.",
    "Floor area comes from the Energy Performance Certificate: a home extended since its certificate reads small, which makes its price per square metre look high.",
    "A district median moves with the mix of homes sold as well as with prices.",
    "Condition, lease length, floor level, outside space and exact position are not in the data.",
]


# The price estimate (0.9.0, GM-280). The kinds of home and the rungs of the
# closest evidence in the website's own words: _EST_PLURAL and _EST_WHERE in
# the website's code, which take theirs from the PDF (estimate/render2.py TIER_WORD),
# so the box, the report and this answer name a figure's source alike.
EST_KINDS = {"flat": "flats", "terraced house": "terraced houses",
             "semi-detached house": "semi-detached houses", "detached house": "detached houses"}
EST_WHERE = {"building": "its building", "street": "its own street",
             "sector": "its postcode area", "district": "its district"}
# Flask's own cap on /api/estimate-report and the PDF, per caller (estimate_report_api).
EST_PER_HOUR = 20
EST_CAVEATS = [
    "An estimate worked out from public sale records, not a valuation: nobody has inspected the home.",
    "For a mortgage, tax, probate or a court the person needs an RICS Registered Valuer.",
    "The records do not know the home's condition, outlook or garden, or any work done since its "
    "energy certificate.",
    "Floor area comes from the Energy Performance Certificate: a home extended since its certificate "
    "reads small, which pulls the band down.",
]


def _round_k(v: float) -> int:
    """To the nearest thousand pounds: an implied price to the pound would claim
    a precision a median times a floor area does not have."""
    return int(round(v / 1000.0)) * 1000


def register(core):
    mcp, READ, AKey, logged = core.mcp, core.READ, core.AKey, core.logged
    _get, _ok, _gather, ToolFailure = core._get, core._ok, core._gather, core.ToolFailure
    _tiles, _home_url, _report_label, _report_address = (core._tiles, core._home_url,
                                                        core._report_label, core._report_address)
    _home_facts, _state, _contact_url = core._home_facts, core._state, core._contact_url
    PUBLIC = core.PUBLIC

    def detail(tiles: dict, key: str) -> dict:
        return (tiles.get(key) or {}).get("detail") or {}

    def verdict(tiles: dict, key: str):
        return (tiles.get(key) or {}).get("verdict")

    # ------------------------------------------------------------ sale history
    @mcp.tool(title="Sale history of one home", annotations=READ)
    @logged("sale_history")
    async def sale_history(akey: AKey, ctx: Context = None) -> dict:
        """Every recorded sale of one home since 1995, from HM Land Registry price paid
        data: price, month and year, the price per square metre each sale works out at on
        the home's current EPC floor area, and the change from the first sale to the last.
        The short answer to "what did this house sell for"; address_report has the rest."""
        rep = await _get("/api/address-report", {"akey": akey}, ctx)
        t = _tiles(rep)
        sold, bld = detail(t, "sold_prices"), detail(t, "building")
        floor = bld.get("floor_m2")
        sales = [{"price_gbp": s.get("price"), "when": s.get("when"), "year": s.get("yr"),
                  "gbp_per_m2": round(s["price"] / floor) if floor and s.get("price") else None}
                 for s in sold.get("sales") or []]
        g = sold.get("growth") or None
        change = ({"from_gbp": g.get("from_price"), "from_year": g.get("from_yr"),
                   "to_gbp": g.get("to_price"), "to_year": g.get("to_yr"),
                   "gbp": g.get("delta"), "pct": g.get("pct")} if g else None)
        # With no sale on record the report explains why a sale can be missing
        # (detail.lines, GM-198); the same sentences ride here, so an assistant
        # does not have to guess at "no sales".
        why_none = [l.get("text") for l in sold.get("lines") or []
                    if l.get("label") == "Why that happens"] if not sales else []
        method = _join(sold.get("note"), *why_none,
                       "Price per square metre divides each sale by the floor area on the home's "
                       "current certificate, so an extension built since a sale reads as a low "
                       "figure for that sale." if floor and sales else
                       None if floor else
                       "No floor area on an Energy Performance Certificate, so no price per square metre.")
        return _ok(akey=akey, address=_report_address(rep), postcode=rep.get("postcode"),
                   property_type=bld.get("property_type"), floor_area_m2=floor,
                   verdict=verdict(t, "sold_prices"), sales_on_record=len(sales), sales=sales,
                   change_first_to_last=change, method=method,
                   url=_home_url(akey, _report_label(rep)), sources=[core.SRC_HMLR, core.SRC_EPC])

    def _join(*parts) -> str:
        return " ".join(p.strip() for p in parts if p and p.strip())

    def _uplift(u):
        """The Energy tile's 'what a better rating has been worth' line, as data."""
        if not u:
            return None
        return {"homes_like_this": PT_LABEL.get(u.get("property_type") or "", "homes in England and Wales"),
                "next_sale_price_difference_pct": u.get("pct"), "homes_whose_rating_rose": u.get("homes"),
                "compared_with_unchanged_homes": u.get("compared_with"),
                "homes_whose_rating_fell_pct": u.get("placebo_pct"), "sales": u.get("years"),
                "sentence": u.get("sentence"),
                "study": f"{PUBLIC}{u['url']}" if u.get("url") else None}

    # ------------------------------------------------------------ energy
    @mcp.tool(title="Energy performance of one home", annotations=READ)
    @logged("energy_performance")
    async def energy_performance(akey: AKey, ctx: Context = None) -> dict:
        """A home's Energy Performance Certificate in plain terms: rating and score now and
        the rating it could reach, modelled running costs a year for heating, hot water and
        lighting, carbon dioxide, which parts of the building are weak (walls, roof,
        windows), and the assessor's own list of improvements with their indicative costs.
        For a flat or maisonette it also gives `floor_level`, which floor the certificate
        records it on and whether that is the top floor; the register carries a floor on
        most flats and on no house, so a missing one is silence, not a ground floor.
        Costs are the assessor's model at the prices of the certificate's date, not bills.

        Use it for "how efficient is this home", "what would it cost to heat" and "what
        should I upgrade", when an `akey` is known (from search_addresses or any row another
        tool returned). address_report carries the same certificate among its ten parts;
        house_age gives only the build era. A home with no certificate returns
        `certificate: false` and a `reason` (one not sold or let since 2008 may never have
        had one); that is missing evidence, not a bad rating. Check `certificate_year`:
        an old certificate may predate later work on the home."""
        rep = await _get("/api/address-report", {"akey": akey}, ctx)
        t = _tiles(rep)
        en, bld = detail(t, "energy"), detail(t, "building")
        # Which floor a flat is on (2026-12-10, GM-209). It belongs to the same
        # certificate as everything else here, so it rides on this tool as well
        # as on address_report's building tile, with the year it was lodged. A
        # house never carries one: the register's field is flats only.
        flr = bld.get("floor") or None
        base = dict(akey=akey, address=_report_address(rep), postcode=rep.get("postcode"),
                    property_type=bld.get("property_type"), floor_area_m2=bld.get("floor_m2"),
                    floor_level=({"says": flr.get("says"), "floor": flr.get("level"),
                                  "floor_number": flr.get("number"),
                                  "top_floor": flr.get("top_floor"),
                                  "from_certificate_year": flr.get("certificate_year")}
                                 if flr else None),
                    verdict=verdict(t, "energy"),
                    url=_home_url(akey, _report_label(rep)), sources=[core.SRC_EPC])
        if not en.get("rating"):
            return _ok(**base, certificate=False,
                       reason="No Energy Performance Certificate on record for this home. "
                              "A home that has not been sold or let since 2008 may never have had one.")
        cost, pot, co2 = en.get("cost") or {}, en.get("potential") or {}, en.get("co2") or {}
        if en.get("uplift"):
            # the upgrade figure is worked out from Land Registry sales too
            base["sources"] = [core.SRC_EPC, core.SRC_HMLR]
        return _ok(
            **base, certificate=True, rating=en.get("rating"), score=en.get("score"),
            potential_rating=pot.get("rating"), potential_score=pot.get("score"),
            running_cost_gbp_per_year=cost.get("year"),
            running_cost_after_improvements_gbp_per_year=cost.get("potential"),
            possible_saving_gbp_per_year=cost.get("saving"),
            running_cost_split=[{"use": s.get("label"), "now_gbp": s.get("now"), "after_gbp": s.get("then")}
                                for s in cost.get("split") or []],
            co2_tonnes_per_year={"now": co2.get("now"), "after_improvements": co2.get("potential")},
            main_fuel=en.get("fuel"), mains_gas=en.get("mains_gas"),
            weakest=en.get("weakest") or [],
            building_elements=[{"part": e.get("label"), "rated": e.get("band"), "description": e.get("desc")}
                               for e in en.get("elements") or []],
            improvements=[{"what": i.get("what"), "indicative_cost": i.get("cost")}
                          for i in en.get("improvements") or []],
            inspected=en.get("inspected"), certificate_year=en.get("lodged_year"),
            better_rating_worth=_uplift(en.get("uplift")),
            method=en.get("note"))

    # ------------------------------------------------------------ price check
    async def _price_check_core(akey: str, price_gbp, ctx, rep: dict | None = None) -> dict:
        """price_check's answer, shared with negotiation_brief, which already holds the report."""
        if rep is None:
            rep = await _get("/api/address-report", {"akey": akey}, ctx)
        t = _tiles(rep)
        bld, trend, local, market = (detail(t, "building"), detail(t, "price_trend"),
                                     detail(t, "local_market"), detail(t, "market_history"))
        sales = detail(t, "sold_prices").get("sales") or []
        floor, pt = bld.get("floor_m2"), trend.get("pt")
        oc = trend.get("outcode") or (rep.get("postcode") or "").split(" ")[0]
        last = sales[0] if sales else None
        asking = market.get("asking_price") if market.get("listing_status") == "active" else None
        price = price_gbp or asking
        base = dict(akey=akey, address=_report_address(rep), postcode=rep.get("postcode"),
                    property_type=bld.get("property_type"), floor_area_m2=floor,
                    last_sale=({"price_gbp": last.get("price"), "when": last.get("when")} if last else None),
                    url=_home_url(akey, _report_label(rep)), sources=[core.SRC_HMLR, core.SRC_EPC])
        if not floor:
            return _ok(**base, comparable=False, caveats=CAVEATS[:1],
                       reason="No floor area on an Energy Performance Certificate for this home, so a "
                              "price per square metre cannot be worked out. sale_history gives its past "
                              "prices and street_price_per_m2 what neighbours sold for.")
        tr = (await _get("/api/price-trends", {"oc": oc, "pt": pt, "factor": "all"}, ctx, soft=(404,))
              if pt and oc else {"ok": False})
        series = tr.get("baseline") or []
        if tr.get("ok") is False or not series:
            return _ok(**base, comparable=False, caveats=CAVEATS[:1],
                       reason=f"Too few sales of this type of home in {oc or 'the district'} with a floor "
                              "area on record to give a district median. street_price_per_m2 shows "
                              "what homes on the street sold for.")
        label = PT_LABEL.get(pt, "homes")
        latest = series[-1]
        med, q1, q3, yr = latest["med"], latest["q1"], latest["q3"], latest["yr"]
        district = {"outcode": oc, "property_type": label, "year": yr, "median_gbp_per_m2": med,
                    "lower_quartile_gbp_per_m2": q1, "upper_quartile_gbp_per_m2": q3, "sales": latest.get("n")}
        ytd, part = tr.get("baseline_partial"), tr.get("partial")
        if ytd and part:
            district["year_to_date"] = {"year": ytd.get("yr"), "months": part.get("months"),
                                        "median_gbp_per_m2": ytd.get("med"), "sales": ytd.get("n"),
                                        "change_vs_same_months_a_year_earlier_pct": ytd.get("pct")}
        implied = {"low_gbp": _round_k(q1 * floor), "mid_gbp": _round_k(med * floor),
                   "high_gbp": _round_k(q3 * floor),
                   "basis": f"{yr} lower quartile, median and upper quartile price per square metre "
                            f"for {label} in {oc}, multiplied by {floor} m2"}
        moved = None
        if last and last.get("price") and last.get("yr"):
            then = next((b for b in series if b.get("yr") == last["yr"]), None)
            if then and then.get("med"):
                moved = {"last_sale_gbp": last["price"], "last_sale": last.get("when"),
                         "district_median_then_gbp_per_m2": then["med"],
                         "district_median_now_gbp_per_m2": med,
                         "district_change_pct": round(100 * (med / then["med"] - 1), 1),
                         "moved_gbp": _round_k(last["price"] * med / then["med"])}
            else:
                moved = {"last_sale_gbp": last["price"], "last_sale": last.get("when"), "moved_gbp": None,
                         "reason": f"the district series runs from {series[0]['yr']} to {yr}"}
        # The street's own figure (GM-252): the median per m2 of this home's type on
        # its street, in its newest period with 5 or more sales, by the method of the
        # district figure above (street_price_per_m2 has every period and factor).
        typ = local.get("typical") or {}
        now = typ.get("now") or {}
        street = ({"street": typ.get("street"), "property_type": typ.get("property_type_label"),
                   "period": now.get("label"), "median_gbp_per_m2": now.get("med"),
                   "lower_quartile_gbp_per_m2": now.get("q1"), "upper_quartile_gbp_per_m2": now.get("q3"),
                   "sales": now.get("n")}
                  if now.get("med") else None)
        # Comparable sales (GM-353): the report's own comp set rides along, so
        # "is this price fair" carries the like-for-like sales themselves, not
        # just the medians. Same selection as /api/comparables and the report's
        # Comparable sales tile (app/comparables.py); comps are evidence, and
        # adjusted figures appear only where the method was back-tested.
        cs = detail(t, "comparables")
        comp_sales = ({"n": cs.get("n"), "comps": cs.get("comps"),
                       "median_gbp_per_m2": cs.get("median_gbp_per_m2"),
                       "window_months": (cs.get("window") or {}).get("months"),
                       "rings_searched": cs.get("rings_searched"),
                       "adjusted_basis": cs.get("adjusted_basis"),
                       "own_last_sale": cs.get("own_last_sale"),
                       "own_last_sale_note": cs.get("own_sale_note"),
                       "method": cs.get("note")}
                      if cs.get("comps") else None)
        out = dict(base, comparable=True, district=district, implied_range_for_this_floor_area=implied,
                   last_sale_moved_with_district=moved, street=street, comparable_sales=comp_sales)
        if not street and typ.get("sentence"):
            out["street_note"] = typ["sentence"]
        caveats = list(CAVEATS)
        if price:
            ppsm = round(price / floor)
            pct = round(100 * (ppsm / med - 1), 1)
            where = ("below the lower quartile" if ppsm < q1 else
                     "between the lower quartile and the median" if ppsm < med else
                     "between the median and the upper quartile" if ppsm <= q3 else
                     "above the upper quartile")
            chk = {"price_gbp": price,
                   "price_is": ("the price given" if price_gbp else
                                "the asking price in the advert GetMovely has seen"),
                   "gbp_per_m2": ppsm, "vs_district_median_pct": pct, "position_in_district": where}
            if street:
                chk["vs_street_median_pct"] = round(100 * (ppsm / street["median_gbp_per_m2"] - 1), 1)
            if moved and moved.get("moved_gbp"):
                chk["vs_last_sale_moved_with_district_pct"] = round(100 * (price / moved["moved_gbp"] - 1), 1)
            out["price"] = chk
            gap = ("in line with" if abs(pct) < 0.5 else
                   f"{abs(pct):.0f}% {'above' if pct > 0 else 'below'}")
            out["summary"] = (f"£{price:,} is £{ppsm:,} per square metre, {gap} the {yr} median for "
                              f"{label} in {oc} (£{med:,}), {where} of that year's sales.")
            if not price_gbp:
                caveats.append("The asking price is from a public advert GetMovely has seen and can lag it.")
        else:
            out["summary"] = (f"{label.capitalize()} in {oc} sold for a median £{med:,} per square metre in "
                              f"{yr} (middle half £{q1:,} to £{q3:,}). At {floor} m2 that implies about "
                              f"£{implied['mid_gbp']:,}, within £{implied['low_gbp']:,} to "
                              f"£{implied['high_gbp']:,}.")
        out["caveats"] = caveats
        return _ok(**out)

    @mcp.tool(title="Check a price against the district and the street", annotations=READ)
    @logged("price_check")
    async def price_check(
        akey: AKey,
        price_gbp: Annotated[int | None, Field(
            ge=10_000, le=100_000_000,
            description="The price to check, in pounds: an asking price, an offer, a valuation. "
                        "Leave out to get what the district's prices imply for a home this size "
                        "(and, when the home is advertised for sale, to check its asking price).")] = None,
        ctx: Context = None,
    ) -> dict:
        """Is a price in line? Works out the price per square metre from the home's EPC
        floor area and sets it against three things: what homes of the same type sold for
        per square metre in the same postcode district in the latest whole year, with the
        quartiles; the median for the same type on the home's own street (`street`, from
        5 sales; street_price_per_m2 has its periods and breakdowns); and the home's own
        last sale moved by the district's change since. Also gives the price range the
        district's quartiles imply for this floor area, and the like-for-like sold
        comparables themselves (`comparable_sales`: same type, freehold or leasehold and size band,
        found by expanding rings from the home - building, street, 250 m, postcode
        sector - each with its date, price, size, price per square metre and distance,
        and, where the method has been back-tested, that sale brought to this home's
        date and size). Arithmetic on public medians, not a
        valuation, and the answer carries the caveats to pass on. Shares the address
        report's limit of 60 an hour per caller.

        Use it for "is this price fair" about a price the person already has (an asking
        price, an offer, a figure they were given), on one home with an `akey` (from
        search_addresses or any row another tool returned). For "what is this home worth"
        use price_estimate: a band, the closest recorded sales and the band's tested hit
        rate. For a home on the market, negotiation_brief adds the asking-price cuts and
        time on the market.
        When the home has no floor area on record, or its district too few sales of its
        type, the answer has `comparable: false` and a `reason` naming the tool to use
        instead, and no figure is given."""
        out, step = await _gather([_price_check_core(akey, price_gbp, ctx), core._next_step_for(akey, ctx)])
        if isinstance(out, Exception):
            raise out
        if isinstance(step, dict):
            out["next_step"] = core._finish(step)
        return out

    # ------------------------------------------------------------ price estimate
    # The free price estimate the website launched on 2026-12-15 (GM-262; the
    # method is ../ESTIMATE.md), for assistants (GM-280). Every figure and the
    # sentences in `words` are /api/estimate-report's, so the box, the PDF and
    # this answer cannot disagree; this tool only adds words around them.
    # The address report is read first, as price_check reads it: it gives the
    # address and the link, and it counts against the 60 an hour per caller
    # that every per-home tool shares, before a report that may cost a
    # Chromium render is asked for. Flask counts the estimate's own 20 an hour
    # on the CF-Connecting-IP _backend_headers forwards, as it counts the
    # report's, so each assistant's caller has a budget of its own and none
    # spends this server's for everyone.
    async def _estimate(akey: str, ctx) -> dict:
        try:
            est = await _get("/api/estimate-report", {"akey": akey}, ctx, soft=(503,))
        except ToolFailure as e:
            # Flask's 429; this server's own budgets say "GetMovely MCP:" and stand.
            # `from None`: the REST mirror answers with a failure's __cause__ first.
            if e.status == 429 and not str(e).startswith("GetMovely MCP:"):
                raise ToolFailure(f"GetMovely: this caller has reached the limit of {EST_PER_HOUR} price "
                                  "estimates an hour, as on the website; wait an hour and ask again.",
                                  status=429, retry_after=3600) from None
            raise
        if est.get("ok") is False:          # the 503: the report could not be built
            core._note("estimate 503")
            raise ToolFailure("GetMovely could not build the price estimate for this home just now; "
                              "try again in a minute.", status=503, retry_after=60)
        return est

    def _estimate_answer(akey: str, rep: dict, est: dict) -> dict:
        label = _report_label(rep)
        cls, sqm = est.get("class_name"), est.get("floor_area_m2")
        words = {k: v for k, v in (est.get("words") or {}).items() if v}
        base = dict(akey=akey, address=_report_address(rep), postcode=rep.get("postcode"),
                    property_type=cls, floor_area_m2=sqm)
        # The estimate page reads address TEXT from ?q= and never an akey (GM-270):
        # it finds the home by that text, as a visitor's typing would.
        links = dict(report_ref=est.get("ref"),
                     report_pdf_url=f"{PUBLIC}{est['pdf']}" if est.get("pdf") else None,
                     tool_url=(f"{PUBLIC}/tools/house-price-estimate?q={core._q(label)}" if label
                               else f"{PUBLIC}/tools/house-price-estimate"),
                     url=_home_url(akey, label), sources=[core.SRC_HMLR, core.SRC_EPC])
        b, m = est.get("band"), est.get("marker") or {}
        if est.get("context_only") or not b:
            tool, then = (("sale_history", "sale_history gives its past prices and street_price_per_m2 "
                                           "what homes on its street sold for per square metre.")
                          if not sqm or not cls else
                          ("street_price_per_m2", "street_price_per_m2 gives what homes of its kind on its "
                                                  "street sold for per square metre, and recent_sales "
                                                  "what sold nearby."))
            why = words.get("no_figure") or "GetMovely has no price band for this home."
            return _ok(**base, estimate=False, reason=f"{why} {then}",
                       instead={"tool": tool, "arguments": {"akey": akey}},
                       words=words, caveats=EST_CAVEATS[:1], **links)
        kinds = EST_KINDS.get(cls or "", "homes")
        lo, hi, mid, hit = b["lo"], b["hi"], b["midpoint"], b.get("hit_rate_pct")
        oc, med, n_band, pct = b.get("district"), b.get("median_ppm") or 0, b.get("sales") or 0, b.get("pct")
        band = {"low_gbp": lo, "high_gbp": hi, "midpoint_gbp": mid, "either_side_pct": pct,
                "district": oc, "median_gbp_per_m2": med, "sales": n_band,
                "basis": (f"The median price per square metre of {kinds} sold in {oc} ({n_band:,} sales) "
                          f"times {sqm or 0:g} m2 from the home's energy certificate, {pct}% either side."),
                "tested_hit_rate_pct": hit,
                "tested_hit_rate": (f"About {hit} in 100 sales of {kinds} landed inside a band drawn this "
                                    "way when the method was tested on past sales across England and "
                                    "Wales, so any one home can sit outside it." if hit else None)}
        summary = (f"A band of £{lo:,} to £{hi:,}, midpoint £{mid:,}: {kinds} in {oc} sold at a median "
                   f"£{med:,} per square metre and this home has {sqm or 0:g} m2 on its energy certificate.")
        evidence = None
        if m.get("figure"):
            fig, n = m["figure"], m.get("sales") or 0
            side = "above" if fig > hi else "below" if fig < lo else "inside"
            evidence = {"figure_gbp": fig, "source": m.get("source"),
                        "where": EST_WHERE.get(m.get("source"), "its district"), "sales": n,
                        "against_band": side}
            summary += (f" The closest evidence, {n:,} {'sale' if n == 1 else 'sales'} in "
                        f"{evidence['where']}, points to £{fig:,}, {side} the band.")
        if hit:
            summary += f" About {hit} in 100 sales of {kinds} landed inside a band drawn this way when tested."
        summary += " An estimate from public sale records, not a valuation."
        return _ok(**base, estimate=True, summary=summary, band=band, closest_evidence=evidence,
                   words=words, caveats=list(EST_CAVEATS), **links)

    @mcp.tool(title="Price estimate for one home", annotations=READ)
    @logged("price_estimate")
    async def price_estimate(akey: AKey, ctx: Context = None) -> dict:
        """A price estimate for one home, from public sale records: a price band, the figure
        its closest recorded sales point to, and how often a band drawn this way has held.
        The band (`band`) is the median price per square metre of the same kind of home (a
        flat, or a terraced, semi-detached or detached house) sold in its postcode district,
        times the floor area on its Energy Performance Certificate, 20% either side. The
        closest evidence (`closest_evidence`) comes from the nearest place with enough sales:
        the same building for a flat, then the street, the postcode sector (the website's
        "postcode area"), the district; the answer says which, from how many sales, and
        whether the figure sits inside, above or below the band. `band.tested_hit_rate` says how many sales in 100 of that kind of
        home landed inside a band drawn this way when the method was tested on past sales
        across England and Wales. `words` holds the sentences the website prints, to quote as
        they are; `report_pdf_url` is the PDF report with the sales behind each figure,
        and `tool_url` the estimate page on GetMovely. An estimate, not a valuation: the
        answer carries the caveats to pass on.

        Use it for "what is my house worth", "how much would this home sell for" or "estimate
        a price for this flat", once search_addresses (or any row another tool returned) has
        given the home's `akey`. For "is this price fair" about a price the person already
        has (an asking price, an offer) use price_check; for an offer on a home advertised
        for sale, negotiation_brief; for what homes on its street sold for per square metre,
        street_price_per_m2. A home with no floor area on record, no recorded kind of home,
        or too few recent sales of its kind in its district answers `estimate: false` with a
        `reason`, `instead` (the tool to use) and no figure. The first estimate of a home
        takes a few seconds while its report is built; after that it is cached. Each call
        counts against the address report's limit of 60 an hour per caller, shared with
        address_report and price_check, and against 20 estimates an hour per caller, as on
        the website."""
        rep = await _get("/api/address-report", {"akey": akey}, ctx)
        est, step = await _gather([_estimate(akey, ctx), core._next_step_for(akey, ctx)])
        if isinstance(est, Exception):
            raise est
        out = _estimate_answer(akey, rep, est)
        if isinstance(step, dict):
            out["next_step"] = core._finish(step)
        return out

    # ------------------------------------------------------------ negotiation brief
    @mcp.tool(title="Negotiation brief for a home for sale", annotations=READ)
    @logged("negotiation_brief")
    async def negotiation_brief(akey: AKey, ctx: Context = None) -> dict:
        """The evidence a buyer brings to an offer on one home that is advertised for
        sale: the asking price now, every change to it GetMovely has seen on the advert
        (with dates and the total cut), how long it has been on the market, the asking
        price per square metre against what the same type of home sold for in the postcode
        district, against the street's median for that type, and against the home's own last sale
        moved by the district's change since, with the like-for-like sold comparables
        themselves (`price_check.comparable_sales`), then the points that follow, in plain
        sentences. Evidence, not a valuation or advice on what to offer. For a home that
        is not on the market use price_check. Shares the address report's limit of 60 an
        hour per caller."""
        rep, step = await _gather([_get("/api/address-report", {"akey": akey}, ctx),
                                   core._next_step_for(akey, ctx)])
        if isinstance(rep, Exception):
            raise rep
        step = step if isinstance(step, dict) else None
        t = _tiles(rep)
        mh = detail(t, "market_history")
        label = _report_label(rep)
        if mh.get("listing_status") != "active" or not mh.get("asking_price"):
            return _ok(akey=akey, address=_report_address(rep), postcode=rep.get("postcode"),
                       listed_for_sale=False, url=_home_url(akey, label), **({"next_step": step} if step else {}),
                       reason="GetMovely has not seen this home advertised for sale now, so there is no "
                              "asking price to brief on. price_check sets any price you give it against "
                              "the district and the street.")
        asking = mh["asking_price"]
        changes = [{"asking_gbp": c.get("price"), "seen": c.get("seen") or "on the advert now"}
                   for c in mh.get("price_changes") or []]
        history = None
        if len(changes) > 1:
            first = changes[0]["asking_gbp"]
            history = {"changes_seen": len(changes) - 1, "first_seen_asking_gbp": first,
                       "first_seen": changes[0]["seen"], "asking_now_gbp": asking,
                       "total_change_gbp": asking - first,
                       "total_change_pct": round(100 * (asking / first - 1), 1) if first else None,
                       "prices": changes}
        days = mh.get("days_on_market")
        pc = await _price_check_core(akey, None, ctx, rep=rep)   # None: price_check falls back to the asking price and says so
        chk = pc.get("price") or {}
        points = []
        if history and history["total_change_gbp"] < 0:
            points.append(f"The asking price has been cut {'once' if history['changes_seen'] == 1 else str(history['changes_seen']) + ' times'} "
                          f"since {history['first_seen']}, from £{history['first_seen_asking_gbp']:,} to "
                          f"£{asking:,} ({history['total_change_pct']:g}%).")
        elif history and history["total_change_gbp"] > 0:
            points.append(f"The asking price has gone up since {history['first_seen']}, from "
                          f"£{history['first_seen_asking_gbp']:,} to £{asking:,}.")
        elif days is not None:
            points.append("GetMovely has not seen the asking price change.")
        if days is not None:
            points.append(f"On the market for {days} days, first seen advertised in {mh.get('first_visible')}."
                          if mh.get("first_visible") else f"On the market for {days} days.")
        if pc.get("comparable") and chk:
            pct = chk.get("vs_district_median_pct")
            d = pc.get("district") or {}
            points.append(f"The asking price works out at £{chk['gbp_per_m2']:,} per square metre, "
                          f"{abs(pct):g}% {'above' if pct > 0 else 'below'} the {d.get('year')} median for "
                          f"{d.get('property_type')} in {d.get('outcode')} (£{d.get('median_gbp_per_m2'):,}), "
                          f"{chk.get('position_in_district')} of that year's sales." if pct else
                          f"The asking price per square metre is in line with the {d.get('year')} district median.")
            sp = chk.get("vs_street_median_pct")
            st = pc.get("street") or {}
            if sp is not None:
                points.append(f"It is {abs(sp):g}% {'above' if sp > 0 else 'below'} the median price per square "
                              f"metre of {(st.get('property_type') or 'homes of its type').lower()} on "
                              f"{st.get('street') or 'the street'} ({st.get('period')}, {st.get('sales')} sales).")
            mp = chk.get("vs_last_sale_moved_with_district_pct")
            mv = pc.get("last_sale_moved_with_district") or {}
            if mp is not None:
                points.append(f"It last sold for £{mv['last_sale_gbp']:,} ({mv.get('last_sale')}); moved by the "
                              f"district's change since, that is about £{mv['moved_gbp']:,}, and the asking price is "
                              f"{abs(mp):g}% {'above' if mp > 0 else 'below'} that.")
        elif pc.get("reason"):
            points.append(pc["reason"])
        # How this advert's time on the market sits against the district's
        # adverts of the same type right now (/api/market-now, the trends tool's
        # "market now" card). Aggregates only; the district is withheld when its
        # adverts have not been re-read for a week.
        trd = detail(t, "price_trend")
        oc = trd.get("outcode") or (rep.get("postcode") or "").split(" ")[0]
        mn = await _get("/api/market-now", {"oc": oc}, ctx, soft=(400, 503)) if oc else {}
        district_market = None
        if mn.get("ok") and not mn.get("stale"):
            ptc = trd.get("pt") if trd.get("pt") in PT_LABEL else "*"
            a = (mn.get("adverts") or {}).get(ptc)
            if a and a.get("days_on_the_market"):
                who = PT_LABEL.get(ptc, "homes")
                dom, ttr = a["days_on_the_market"], a.get("days_until_it_came_down") or {}
                district_market = {"outcode": oc, "property_type": who, "as_seen": mn.get("as_seen"),
                                   "adverts_on_the_market": a.get("adverts_on_the_market"),
                                   "median_days_on_the_market": dom.get("median"),
                                   "median_days_until_adverts_came_down": ttr.get("median"),
                                   "price_cut_pct": a.get("price_cut_pct")}
                line = (f"Among the {a['adverts_on_the_market']:,} {who} advertised in {oc}, the median "
                        f"has been on the market {dom['median']} days")
                if days is not None:
                    line += (f"; at {days} days this one has been up longer than three in four of them"
                             if days > (dom.get("upper_quartile") or 10 ** 6) else
                             f"; at {days} days this one is newer than three in four of them"
                             if days < (dom.get("lower_quartile") or -1) else
                             f"; at {days} days this one is in the middle half")
                if ttr.get("median"):
                    line += (f"; those that came down in the last 90 days, by an accepted offer or a "
                             f"withdrawal, took a median {ttr['median']} days")
                if a.get("price_cut_pct") is not None:
                    line += f". For {a['price_cut_pct']}% of them the latest change was a price cut"
                points.append(line + ".")
        caveats = list(CAVEATS) + [
            "Asking-price changes are the ones GetMovely's crawl has seen: it started recording on 4 October "
            "2026 and re-reads adverts every one to two days, so an earlier price or a change in the last "
            "day or two may be missing.",
            "Evidence for a conversation with the agent, not advice on what to offer."]
        return _ok(akey=akey, address=_report_address(rep), postcode=rep.get("postcode"),
                   listed_for_sale=True, asking_price_gbp=asking, days_on_market=days,
                   first_listed=mh.get("first_visible_date"), agent=mh.get("portal_agent"),
                   portal=mh.get("portal"), advert_url=mh.get("portal_url"),
                   asking_price_history=history,
                   asking_price_changes_seen=len(changes) - 1 if changes else 0,
                   property_type=pc.get("property_type"), floor_area_m2=pc.get("floor_area_m2"),
                   price_check=({k: pc.get(k) for k in ("price", "district", "street",
                                                        "last_sale_moved_with_district",
                                                        "implied_range_for_this_floor_area",
                                                        "comparable_sales")}
                                if pc.get("comparable") else None),
                   district_market_now=district_market,
                   points=points, caveats=caveats, **({"next_step": step} if step else {}),
                   url=_home_url(akey, label), sources=[core.SRC_HMLR, core.SRC_EPC])

    # ------------------------------------------------------------ buyer's checks
    @mcp.tool(title="Buyer's checks for one home", annotations=READ)
    @logged("buyer_checks")
    async def buyer_checks(akey: AKey, ctx: Context = None) -> dict:
        """The things a buyer should look into before offering on one home, in one call:
        flood risk from rivers and the sea and from surface water (Environment Agency
        bands, England only); ground risks (former landfill within 500 m, contaminated land special
        sites within 1 km, the radon class of the 1 km square, coastal erosion zones
        within 300 m where the National Coastal Erosion Risk Map covers the coast);
        transport noise at the home (road, rail and aircraft against the WHO 2018
        guidelines, Defra's Round 4 maps, England only); planning protections (conservation area, listed building entries at or
        next to it, article 4 direction, green belt, national park, National Landscape,
        World Heritage Site, scheduled monument); the nearest primary and secondary
        schools with their last published Ofsted grade and their latest Department for
        Education results; broadband availability in the postcode and mobile coverage in
        the council; the neighbourhood's deprivation rank and Census 2021 profile; council
        tax by band and metered energy use; private rents in the council; recorded crime
        and air quality; the weak parts of the building and the upgrades its Energy
        Performance Certificate lists; the planning applications filed nearby in the last
        two years as one line with register coverage stated (planning_nearby lists them);
        and freehold or leasehold, then the questions those facts raise.

        Use it for "is there anything I should worry about with this house", "does it
        flood", "is it listed or in a conservation area", "what are the schools like near
        it", "what is the broadband like". Takes an `akey` from search_addresses or any row
        another tool returned. `flags` lists only what stood out; an empty list means
        nothing in this open data did, not that the home has been surveyed or searched.
        The flood maps stop at the English border: a home in Wales that no mapped area
        reaches is answered "not covered", with Natural Resources Wales's own service to
        check instead, and `summary` says flood risk was not checked.
        Flood bands and the neighbourhood describe the area, not the building; a listed
        building entry is a point, so "at or next to" means check the record; conservation
        areas and article 4 directions are only as complete as each council has published
        them. Shares the address report's limit of 60 an hour."""
        got = await _gather([_get("/api/home-checks", {"akey": akey}, ctx, unit=akey),
                             _get("/api/address-report", {"akey": akey}, ctx, unit=akey),
                             _get("/api/address", {"akey": akey}, ctx, soft=(404,), unit=akey)])
        chk, rep, card = got
        for g in (chk, rep):
            if isinstance(g, Exception):
                raise g
        row = card.get("row") if isinstance(card, dict) else None
        t = _tiles(rep)
        en, bld = detail(t, "energy"), detail(t, "building")
        # The flags/worth-asking derivation below is a DELIBERATE twin of
        # app/checks.py worth_asking (GM-362), which the printed report's
        # closing page uses; this server runs on another Python and reads the
        # blocks over HTTP, so it cannot import that one. Change a rule in
        # both in the same commit.
        flood, schools = chk["flood"], chk["schools"]
        grd, noi = chk.get("ground") or {}, chk.get("noise") or {}
        tenure = (row or {}).get("tenure")
        flags, ask = [], []
        if flood.get("status") == "flag":
            flags.append(flood["verdict"] + ".")
            ask.append("Ask the seller whether the home has ever flooded or had a flood insurance "
                       "claim, and get a buildings insurance quote before exchange.")
        elif flood.get("covered") is False and flood.get("ask"):
            # GM-405: the flood maps do not answer for this home (Wales, or no
            # known country); the block carries where to check instead
            ask.append(flood["ask"])
        if schools.get("covered") is False and schools.get("ask"):
            # GM-127: the school data does not answer for this home (Wales, or
            # no known country); the block carries where to look instead
            ask.append(schools["ask"])
        if grd.get("status") == "flag":
            flags.append(grd["verdict"] + ".")
            if (grd.get("landfill") or {}).get("n"):
                ask.append("A former landfill is recorded within 500 m: ask the conveyancer to "
                           "cover it in the environmental search, which is the record that counts.")
            if (grd.get("contaminated_land") or {}).get("n"):
                ask.append("A contaminated land special site is recorded within 1 km: ask the "
                           "conveyancer what the environmental search says about it.")
            if (grd.get("radon") or {}).get("class_of_6", 0) >= 3:
                ask.append("The square is in a radon Affected Area: ask the seller whether the "
                           "home has been tested for radon and what the reading was.")
            if (grd.get("coastal_erosion") or {}).get("n"):
                ask.append("Coastal erosion is mapped near this home: ask the conveyancer and an "
                           "insurer about it before exchange.")
        if noi.get("status") == "flag":
            flags.append("Transport noise well over a WHO guideline on the noise maps.")
            ask.append("The noise maps put this home 10 dB or more over a WHO guideline, about "
                       "twice as loud: visit at different times of day and ask the seller about it.")
        for k in ("crime", "air"):
            if chk[k]["status"] == "flag":
                flags.append(chk[k]["verdict"] + ".")
        plan = chk.get("planning") or {}
        if plan.get("status") == "flag":
            flags.append(plan["verdict"] + ".")
        st = lambda k: (plan.get(k) or {}).get("status")
        if st("listed_building") in ("named", "at_or_next_to"):
            ask.append("Check the listed building entry: if the home is listed, alterations need listed "
                       "building consent, and work done without it stays the owner's problem after a sale. "
                       "Ask the seller what was done and with which consents.")
        if st("conservation_area") == "inside":
            ask.append("It is inside a conservation area: ask whether work since the seller bought "
                       "(windows, doors, extensions, trees) had the consents it needed.")
        if st("article_4") == "inside":
            ask.append("An article 4 direction applies here: check what it removes before planning any "
                       "change, for example conversion to shared housing or an extension.")
        if st("green_belt") == "inside":
            ask.append("It is in the green belt: extensions and outbuildings face stricter limits, so ask "
                       "what planning permissions exist.")
        if st("national_park") == "inside":
            ask.append("Planning decisions here are made by the national park authority, under tighter rules.")
        # GM-354 Phase B: what has been applied for around the home, as one
        # line with the register's coverage stated; planning_nearby lists them.
        papps = chk.get("planning_apps") or {}
        if papps.get("status") == "flag":
            flags.append(papps["verdict"])
            ask.append("A major development (10 or more homes) is awaiting a decision nearby: "
                       "read the application on the council's register (planning_nearby links "
                       "it) and comment before the deadline if it matters to you.")
        bb = chk.get("broadband") or {}
        if bb.get("status") == "flag":
            flags.append(bb["verdict"] + ".")
            ask.append("Broadband looks limited in this postcode: check this exact address on the "
                       "providers' own availability checkers and ask the seller what they have.")
        rating = en.get("rating")
        if rating in ("F", "G"):
            flags.append(f"Energy rating {rating}.")
            ask.append("A home rated F or G cannot be let privately in England or Wales unless it "
                       "is brought up to E or an exemption is registered; ask what upgrades the "
                       "seller has done since the certificate.")
        if not rating:
            ask.append("There is no Energy Performance Certificate on record; the seller must provide "
                       "one for the sale.")
        if tenure == "leasehold":
            ask.append("It was sold leasehold last time: ask how many years are left on the lease, "
                       "and for the ground rent and service charge.")
        weak = en.get("weakest") or []
        if weak:
            ask.append("The certificate rates these parts of the building poorly: "
                       + ", ".join(weak) + ". Ask the surveyor to look at them.")
        energy = ({"rating": rating, "potential_rating": (en.get("potential") or {}).get("rating"),
                   "weakest_parts": weak,
                   "improvements": [{"what": i.get("what"), "indicative_cost": i.get("cost")}
                                    for i in en.get("improvements") or []],
                   "certificate_year": en.get("lodged_year")}
                  if rating else {"certificate": False})
        label = _report_label(rep)
        def part(block, *drop):
            return {k: v for k, v in (block or {}).items()
                    if k not in ("lines", "sources", "known", "status") + drop}
        out = dict(akey=akey, address=_report_address(rep), postcode=rep.get("postcode"),
                   property_type=bld.get("property_type"), floor_area_m2=bld.get("floor_m2"),
                   tenure_at_last_sale=tenure, area=chk.get("area"), flags=flags, worth_asking=ask,
                   flood={k: flood.get(k) for k in ("verdict", "covered", "rivers_and_sea",
                                                    "surface_water", "note", "check_instead")
                          if k in flood},
                   ground=part(grd),
                   noise={k: noi.get(k) for k in ("verdict", "covered", "readings", "note")
                          if k in noi},
                   planning=part(plan),
                   planning_applications=({k: papps.get(k) for k in
                                           ("line", "n", "within_m", "since", "nearest",
                                            "awaiting_decision", "major_developments", "covered")}
                                          if papps.get("line") else None),
                   # GM-127: a home the school data does not answer for carries
                   # covered false and where to look, and no list to read as none
                   schools={k: schools.get(k) for k in ("verdict", "covered", "primary", "secondary",
                                                        "england", "note", "results_note",
                                                        "check_instead", "inspections")
                            if k in schools},
                   broadband=part(bb), neighbourhood=part(chk.get("neighbourhood")),
                   running_costs=part(chk.get("costs")), private_rents=part(chk.get("rent")),
                   crime=chk["crime"], air=chk["air"], energy=energy,
                   # GM-405: a flood check that did not cover the home is said in the
                   # one line an assistant is likeliest to repeat, flags or none
                   summary=(("Nothing in this open data stood out." if not flags else
                             "Stood out: " + " ".join(flags))
                            + (f" Flood risk was not checked: {flood['why']}."
                               if flood.get("covered") is False and flood.get("why") else "")
                            # GM-127: the same for schools, for the same reason
                            + (f" Schools were not checked: {schools['why']}."
                               if schools.get("covered") is False and schools.get("why") else "")),
                   caveats=["Open data about the area and the certificate, not a survey, a search or "
                            "legal advice: a conveyancer's searches and a surveyor's report are the "
                            "checks that count."],
                   url=_home_url(akey, label),
                   # the publishers' lines for every block, as the website shows them
                   sources=[*(chk.get("sources") or []), core.SRC_CRIME_AIR, core.SRC_EPC,
                            core.SRC_HMLR])
        if row:
            out["next_step"] = core._next_step(akey, label, _state(row), _home_facts(row),
                                                core._certificate_record(row))
        return _ok(**out)

    # ------------------------------------------------------------ compare homes
    @mcp.tool(title="Compare two to four homes", annotations=READ)
    @logged("compare_homes")
    async def compare_homes(
        akeys: Annotated[list[AKey], Field(min_length=2, max_length=4,
                                           description="Two to four address keys from search_addresses.")],
        ctx: Context = None,
    ) -> dict:
        """Two to four homes side by side, one row each: type and floor area, tenure, last
        sale and its price per square metre, energy rating and modelled running cost, the
        street's median price per square metre for its type, the district trend, whether it is
        owner-occupied, whether it is listed for sale and its response likelihood (High =
        both), the nearest supermarket, primary school, station and park, recorded crime
        and air quality. Each row links its own report and the page
        that opens a letter to its owner. Counts as one address report per home against the
        60 an hour limit.

        Use it for "which of these is the better buy" once the homes are chosen; for one
        home use address_report, for areas rather than homes compare_areas, and for many
        homes' surroundings at once whats_nearby with `akeys`. Each key appears once; a key
        that is not found comes back as a row with `error`, and the call fails only when
        none is found."""
        if len(set(akeys)) != len(akeys):
            raise ToolFailure("Each address key should appear once.")
        got = await _gather([_get("/api/address-report", {"akey": a}, ctx, unit=a) for a in akeys]
                            + [_get("/api/address", {"akey": a}, ctx, soft=(404,), unit=a) for a in akeys])
        reports, cards = got[:len(akeys)], got[len(akeys):]
        rows, failed = [], []
        for ak, rep, card in zip(akeys, reports, cards):
            if isinstance(rep, Exception):
                failed.append(rep)
                rows.append({"akey": ak, "error": str(rep)})
                continue
            t = _tiles(rep)
            bld, en, local = detail(t, "building"), detail(t, "energy"), detail(t, "local_market")
            sales = detail(t, "sold_prices").get("sales") or []
            last, floor = (sales[0] if sales else {}), bld.get("floor_m2")
            crow = (card.get("row") or {}) if isinstance(card, dict) else {}
            facts = _home_facts(crow) if crow else {}
            row = {
                "akey": ak, "address": _report_address(rep), "postcode": rep.get("postcode"),
                "property_type": bld.get("property_type"), "floor_area_m2": floor,
                "tenure_at_last_sale": crow.get("tenure"), **facts,
                "last_sale_gbp": last.get("price"), "last_sale": last.get("when"),
                "last_sale_gbp_per_m2": round(last["price"] / floor) if floor and last.get("price") else None,
                "sales_on_record": len(sales),
                "energy_rating": en.get("rating"), "energy_score": en.get("score"),
                "energy_potential_rating": (en.get("potential") or {}).get("rating"),
                "energy_cost_gbp_per_year": (en.get("cost") or {}).get("year"),
                # the street's median for this home's type (GM-252), not an average of mixed sales
                "street_median_gbp_per_m2": ((local.get("typical") or {}).get("now") or {}).get("med"),
                "street_median_period": ((local.get("typical") or {}).get("now") or {}).get("label"),
                "street": (local.get("typical") or {}).get("street") or local.get("scope_label"),
                "district_trend": verdict(t, "price_trend"),
                "market": verdict(t, "market_history"),
                "nearest": {i.get("label"): {"name": i.get("name"), "metres": i.get("dist")}
                            for i in detail(t, "nearby").get("items") or []},
                # GM-127: a home in Wales has no "Primary school" in `nearest`
                # because the school data is England's, not because none is near
                **({"nearest_not_covered": {
                        (detail(t, "nearby").get("not_covered") or {}).get("label") or "Primary school":
                        (detail(t, "nearby").get("not_covered") or {}).get("note")}}
                   if detail(t, "nearby").get("not_covered") else {}),
                "crime": verdict(t, "crime"), "crime_flagged": (t.get("crime") or {}).get("status") == "flag",
                "air_quality": verdict(t, "air"),
                "summary": rep.get("summary"),
                "url": _home_url(ak, _report_label(rep)),
            }
            if crow:
                row["contact_owner_url"] = _contact_url(ak, _report_label(rep), _state(crow))
            if bld.get("bedrooms"):
                row["bedrooms"] = bld["bedrooms"]
            rows.append(row)
        if len(failed) == len(akeys):
            raise failed[0]
        return _ok(homes=rows, compared=len(akeys) - len(failed),
                   method="Each row is that home's address report in brief. Price per square metre uses "
                          "the floor area on the current Energy Performance Certificate. Tenure is as "
                          "recorded at the last sale.",
                   about_these_fields=core.ABOUT_HOME_FACTS,
                   caveats=CAVEATS[1:], url=f"{PUBLIC}/tools/address-report",
                   sources=[core.SRC_HMLR, core.SRC_EPC, core.SRC_OS, core.SRC_POI, core.SRC_CRIME_AIR])

    # ------------------------------------------------------------ the founding trick
    @mcp.tool(title="Find the address behind a listing from its sale history", annotations=READ)
    @logged("find_address_from_sale_history")
    async def find_address_from_sale_history(
        area: Annotated[str, Field(
            min_length=2, max_length=160,
            description="Where the listing says the home is: a street with its district ('Merton Road, "
                        "SW19'), a postcode or its first half ('SW19 1'), or a town.")],
        sales: Annotated[list[str], Field(
            min_length=1, max_length=6,
            description="Past sales shown on the listing, each as 'price:year' in pounds, for example "
                        "['450000:2019', '310000:2012']. More sales narrow it faster.")],
        match: Annotated[Literal["any", "last", "only"], Field(
            description="'any' (default): the home has these sales, possibly among others. 'last': the "
                        "newest sale given is the home's most recent sale. 'only': the home has exactly "
                        "these sales and no others.")] = "any",
        ctx: Context = None,
    ) -> dict:
        """Property portals often hide the house number but show the home's past sale
        prices. HM Land Registry records every sale by exact address, so the sale history
        identifies the home: give the area and the sales, get the address or addresses that
        match. One match is the answer. Several means add another sale or a tighter area.
        None means check the year (portals show the year the sale completed) or widen the
        area. The returned `akey` works with every per-address tool."""
        data = await _get("/api/addresses", {"q": area, "pairs": core._sale_pairs(sales),
                                             "pairs_mode": match, "sort": "recent"}, ctx)
        guide = f"{PUBLIC}/guides/find-address-of-rightmove-listing"
        if data.get("streets") is not None:
            return _ok(matches=None, area=area, sales=sales,
                       outcome="That street name exists in several places. Add the town or the "
                               "postcode district and try again.",
                       places=[{"street": (s.get("street") or "").title(), "outcode": s.get("outcode"),
                                "homes": s.get("n")} for s in data["streets"][:20]],
                       guide=guide, url=guide)
        if data.get("need_filter"):
            raise ToolFailure("Add a street, postcode or town to search in.")
        raw = data.get("rows") or []
        total = data.get("total") or len(raw)
        rows = [core._address_row(r) for r in raw[:20]]
        if total == 1:
            outcome = "One home in that area has this sale history: this is the address."
        elif total:
            outcome = (f"{total} homes in that area have this sale history. Add another past sale, "
                       "or narrow the area to the street or the postcode.")
        else:
            outcome = ("No home in that area has this sale history. Check the year (the year the "
                       "sale completed), try match='any', or widen the area to the whole district.")
        return _ok(matches=total, area=area, sales=sales, match=match, outcome=outcome, rows=rows,
                   guide=guide, url=rows[0]["url"] if total == 1 and rows else guide,
                   sources=[core.SRC_HMLR, core.SRC_EPC, core.SRC_OS])
