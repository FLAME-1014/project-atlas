# Harbor Town agent model

`ResidentAgent` and `BusinessAgent` are real Mesa agents registered in
`HarborModel`. Their mutable state is held in ordinary JSON-shaped records so
snapshots can be copied without custom serializers. `ResidentAgent.observe()`
returns a deliberately small context: location, adjacent visible businesses
and familiar residents, four pressures, recent memories and only visible
directed relationship values. It does not
expose the administrative world view, another resident's private memories, or
global cash and stock.

Resident policy is a deterministic rules policy. Sleeping hours prefer rest;
food pressure selects the lowest cost locally visible shop with stock; work
hours select the assigned job; social pressure selects a visible reachable
relationship using directed trust, familiarity, affinity and respect.
Shop choice includes route duration and price. Every
policy output is an intention with an actor and target. The model collects all
intentions before committing them, so a scarce unit is resolved in stable
resident ID order rather than by mutation order.

Relationships are directed records containing trust, familiarity, affinity,
respect and the last interaction tick. Interactions change only the two
participants' needs and the acting resident's directed relationship. Memory
records are capped at twelve per resident and always retain the source event
ID. The rules engine has no ambient randomness: initialization and any future
tie-breaking use a named stream derived from seed, tick, purpose and agent ID.

The model has four high-frequency pressures and six job kinds:
shopkeeper, cook, warehouse worker, repairer, clerk and manager. Work pays a
daily integer-cent wage transfer from the employing business. Businesses have
finite stock and cash, while deliveries come from a finite external supplier.
This lets experiments measure effects without silently minting money or goods.
