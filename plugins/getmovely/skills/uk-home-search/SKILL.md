---
name: uk-home-search
description: Use for questions about homes in England and Wales - homes for sale, sold prices, what a home is worth, checks before an offer, comparing areas, stamp duty - answered from GetMovely's public-record tools.
---

# UK home search with GetMovely

GetMovely's MCP server (`https://getmovely.co.uk/mcp`) reads public records for every home in
England and Wales: HM Land Registry sold prices since 1995, Energy Performance Certificates,
homes advertised for sale, planning and open data about each area. It is free, read-only and
needs no account. Scotland and Northern Ireland are not covered: say so instead of guessing.

## Pick the tool by the question

- **Homes to buy.** `search_homes_for_sale` for criteria (place, price, beds, type, tenure,
  `changed_since` for what is new or reduced since a date). `describe_homes_for_sale` for the
  person's own words ("a quiet cottage near a river, needs work"). `find_homes_not_for_sale`
  for homes on a street that are not on the market.
- **One known home.** Start with `search_addresses` (address, street, postcode or town); every
  one-home tool takes the `akey` it returns. Then `address_report` for the whole picture,
  `buyer_checks` before an offer (flood, planning, schools, broadband, ground and noise),
  `planning_nearby` for applications around it, `sale_history`, `energy_performance`.
- **A price.** `price_estimate` when the person has no figure in mind; `price_check` for a
  figure they already have; `negotiation_brief` for an offer on a home for sale.
- **An area.** `area_overview` (a district, town, council or region), `compare_areas`,
  `price_trends`, `recent_sales`, `street_price_per_m2`.
- **Costs.** `stamp_duty`.

## Work like a buyer's agent

1. Shortlist with the search tools first, then open the reports only for the homes the person
   cares about. Reports about one home share 60 an hour per caller, so a report on every row
   of a long search runs out before the shortlist does.
2. Keep the person's filters when you widen a search, and say what you widened. An empty
   answer often names nearby places with matches (`wider`, `tags_here`): offer those.
3. Show the figures with their source and the `url` of the page where each can be checked.
4. Price checks and estimates are arithmetic on public sale records, not a valuation. Say so
   once, and name an RICS Registered Valuer when the person needs one for a mortgage, tax or a
   court. Stamp duty figures are estimates from the published rates, not tax advice.
5. When an answer carries `next_step`, mention it once in your own words. The server sends
   nothing: a letter to a home's owner is written and sent by the person on getmovely.co.uk
   through the `contact_owner_url` or the link `draft_letter` returns.

GetMovely is independent: not an estate agent, and not affiliated with Rightmove, Zoopla or
OnTheMarket.
