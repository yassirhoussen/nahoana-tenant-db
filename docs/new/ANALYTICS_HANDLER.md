# Analytics

Handler pass, 2026-12-14. Tests: `tests/test_analytics_handler.py`. Postman: `postman/nahoana-tenant-db.stats.collection.json`.

`src/handlers/flow/analytics.py` is an `NhBlueprint` over `src/business_logic/reporting/analytics_logic.py`. Read only.

| Route | Min. role |
|---|---|
| `GET /api/stats/dashboard` | VIEWER (a reduced view for VIEWER) |
| `GET /api/stats/revenue`, `/revenue-by-source`, `/by-market` | MANAGER |
| `GET /api/stats/stats/...` (10 reports) | MANAGER |

- Filters are parsed by `parse_filter` (`src/core/api/filters.py`): no filter value means no filter; reports that need a
  `year` say so with a 400.
- The ~45 placeholder routes that only answered a stub are removed; the order statistics under `/stats/stats/...` now
  work. `_median` replaces the quartile code that crashed on a single value.

### To confirm with the console

The removed placeholder routes were not called by the console as far as the old contract shows; check before deploy.
