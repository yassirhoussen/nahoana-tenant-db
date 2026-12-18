# End-to-end scenarios: what they found

The scenarios (`scripts/e2e/`, how to run them: [HOWTO_E2E_SCENARIOS.md](HOWTO/HOWTO_E2E_SCENARIOS.md)) check each endpoint
against what the contract says it should do. The first run found four cases where the API accepted a request it should
have refused. Each was recorded as a `FINDING Fn` step (the scenario kept passing on the behaviour of the day), then
fixed (V2-0.0.2); the steps are now ordinary checks of the corrected behaviour.

| # | What happened | Fix | Where it is checked |
|---|---|---|---|
| **F1** | `POST /api/items/create` with a `category_id` that does not exist answered `201` and stored the dangling ID. | `category_id` is looked up like `category_ids[]`: unknown is `404`. On update it is checked only when it changes, so an item that already points nowhere can still be edited. | phase 02: "Item: a category that does not exist (404)" |
| **F2** | A manual stock-out larger than the stock on hand answered `201` and the balance went negative. | A manual movement that would take the count below zero is `409 INSUFFICIENT_STOCK`, whatever the tenant's blocking setting; losing exactly what is on hand is allowed. Order movements are unchanged (they follow `block_on_insufficient_stock`). | phase 05 |
| **F3** | `POST /api/orders/create` with an unknown `client_id` answered `201`. | The client is looked up first: `404`. | phase 06 |
| **F4** | A delivery to an address far outside the area (`max_distance_km`) was accepted and priced with **no delivery line**. | Refused with `422 OUTSIDE_DELIVERY_AREA` at create, on an address edit and on the items edit. Only decided when the address has coordinates (a failed geocode still falls back to the default charge); a pickup is never checked. | phase 06 |

Fixing F4 also exposed a flaw in the scenario data: the clothing tenant's store is in Fredericton but its "near" delivery
address was in Moncton (about 165 km), which the old behaviour priced for free. Each tenant now has its own `near`
address (`scripts/e2e/data.py`).

## How to read a failure

A step that fails in a run is one of three things: the API changed (read the answer in `report.md`), the data from an
earlier step is missing (the scenario stops with `STOPPED`), or a recorded finding was fixed (its check says so). Update
the step's expectation in `scripts/e2e/scenarios.py` and run `python3 tests/test_e2e_scenarios.py`.
