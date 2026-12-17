# End-to-end scenarios: what they found

The scenarios (`scripts/e2e/`, how to run them: [HOWTO_E2E_SCENARIOS.md](HOWTO/HOWTO_E2E_SCENARIOS.md)) check each
endpoint against what the contract says it should do. Most steps pass. The ones below are cases where the API does
something other than what a caller would reasonably expect. Each is recorded in the scenarios **as it behaves today**
(the step's title starts with `FINDING Fn`), so the scenario keeps passing and tells you the day a fix changes the
behaviour: the step's check then fails with "F… was fixed, update this step".

None of these were changed in this work. They are listed for a decision: fix, or accept and document.

| # | What happens | Why it matters | Suggested fix |
|---|---|---|---|
| **F1** | `POST /api/items/create` with a `category_id` that does not exist answers **201** and stores the dangling ID. | An item can point to a category that is not there; the storefront lists it under nothing. | Look the category (and each of `category_ids`) up; `404` or `422` when missing. The update routes (`PUT /api/items/update/<id>`) need the same check. |
| **F2** | `POST /api/items/<id>/options/<option>/stock-movements` with a loss larger than the stock on hand answers **201** and the balance goes **negative** (`resulting_balance: -3`). | Orders cannot oversell (`409 INSUFFICIENT_STOCK`), so a negative balance is only reachable by hand, but it then blocks every order of that option and shows as stock "owed". | Refuse a movement that would take the balance below zero (`409`, `INSUFFICIENT_STOCK`), or require an explicit `allow_negative` field so it is a deliberate choice. |
| **F3** | `POST /api/orders/create` with a `client_id` that does not exist answers **201**. | An order with no client cannot be invoiced to anyone or emailed, and the client list never shows it. The preorder route creates the client itself, so only this route is affected. | `404` when the client is not found (the admin console always sends a real one). |
| **F4** | `Delivery` to an address far outside the delivery area (payload coordinates in Toronto, store in Moncton, limit 50 km) is accepted and **priced with no delivery line**: the customer pays nothing for delivery. | Lost revenue, and the opposite of the rule `max_distance_km` states. The code raises "outside the delivery area" when building the delivery line, but the caller drops the line instead of refusing the order. | Refuse the order (`422`) when the address is outside the area, at create and at update. Decide what the storefront should show (the estimate route already answers `outside the delivery area`). |

## What each scenario asserted and how to read a failure

A step that fails in a run is one of three things: the API changed (read the answer in `report.md`), the data from an
earlier step is missing (the scenario stops with `STOPPED`), or one of the findings above was fixed (the check says so).
Update the step's expectation in `scripts/e2e/scenarios.py` and its title, and run `python3 tests/test_e2e_scenarios.py`.
