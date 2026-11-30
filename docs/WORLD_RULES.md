# Harbor Town world rules

Harbor Town is a deterministic, single-writer Mesa model. One engine tick is
one completed simulated hour. The engine accepts resident intentions, then
commits them in a second phase after checking time, routes, stock and cash.
Residents never mutate the world directly.

The versioned source configuration is
`scenarios/harbor_town_v001/scenario.json`. A new run has 50 residents, nine
businesses, six job kinds, ten locations and three districts (`port`,
`residential`, and `market`). Roads are a graph. The port-to-market artery can
close while the north and south roads remain available as alternatives.

## Hourly rules

At the start of an hour the clock advances, interventions are applied, needs
rise, and supplier deliveries are transferred from the finite supplier stock.
Each resident then produces exactly one intention from their bounded local
observation. Road edge weights specify the exact hours spent on each trip.
Ongoing travel is persisted and excludes other activities. Work,
eating, resting and social interaction apply only after all intentions have
been collected. A transaction requires positive stock and enough buyer cash.
Buying food immediately consumes one unit; `eaten_units` records that unit.
Daily wages transfer business cash to employees at tick hours ending in 18.
Grocers and cafes hold food; repair shops do not. Suppliers have initial cash
and stock. They sell finite deliveries for the configured wholesale price;
the shop pays and the supplier receives that amount. Across all shops, at most 60 units can be delivered at 06:00, in stable business-ID order.

Hunger, fatigue, social pressure and economic pressure are all bounded from 0
to 100. Prices are integer cents and are derived from demand and stock within
the configured minimum and maximum. No action can create cash or food. The
engine checks cash conservation including supplier funds, active stock,
supplier stock, entrant reserve stock and eaten units after every tick.

## Interventions

Day 8 begins at tick 169 and day 15 at tick 337. `food_shortage` limits each
shop's delivery to 4 units instead of 12 for ticks 169 through 336.
`road_closure` closes the artery for that interval and leaves alternative
routes open. `new_shop` transfers 2,000 cents and 40 units from the explicit
entrant reserve at tick 169 to the persistent Tideway Foods business. The
baseline has none of these changes. Before tick 169, each treatment has the
same dynamic core digest for a given seed.

## Observations and events

Residents receive only nearby business data, nearby events, direct events, and
their own bounded memories. A memory stores its logical source event ID,
simulation tick, summary and whether it was direct or observed. The observer
views returned by `Engine.agent_views()` are administrative projections and
are not resident policy input. Event IDs are stable within a run and event
payloads are JSON serializable.
