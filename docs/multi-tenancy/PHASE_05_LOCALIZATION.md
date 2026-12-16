# Phase 5: Localization

| | |
|---|---|
| Status | **Built and tested offline 2026-12-14** (tax, currency, email languages; time zone and units added 2026-12-15, see 5.D9 and 5.D10) |
| Scope | [Roadmap, Phase 5](../MULTI_TENANCY_ROADMAP.md#phase-5-localization) |
| Previous / next | [Phase 4](PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md) / [Phase 6](PHASE_06_OBSERVABILITY_AND_LIMITS.md) |

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 5.1 | 2026-12-07 | Is localization per tenant in the roadmap? | **Yes** (part of the roadmap scope decision). |
| 5.Q1 | 2026-12-14 | Which provinces or countries come first? | Home country is Canada, home province is NB (tax 15%). A tenant may also ship to other provinces and must set a tax rate for each one it ships to. International shipping carries no tax, and the tenant must confirm that (validated in settings). |
| 5.Q2 | 2026-12-14 | Currencies other than CAD? | Default is CAD. Each tenant chooses the currency that applies to it. |
| 5.Q4 | 2026-12-14 | The multi-component tax change is a contract change (`taxes[]`): is it acceptable to consumers? | Not a concern. The admin console and storefront will adapt, so the contract can change as needed. |
| 5.Q3 | 2026-12-14 | Email languages? | French and English only. Choosing a different email template per tenant is a future release; for now every tenant uses this repo's templates, driven by its own configuration (branding, locale). |

## Open questions

None.

## Prerequisites

- Phase 2.

## Decisions made while building

| # | Decision | Why |
|---|---|---|
| 5.D1 | The store's own region is taxed with `tax.components` (several named taxes) or, when empty, one tax `tax.name` at `tax.rate`. `tax.rate` is then the sum of the components and is no longer required when components are set. | A Quebec home tenant needs GST + QST; Sweet Vanilla's single 15% keeps working unchanged. |
| 5.D2 | `tax.regions` lists the other provinces or states **of the store's own country**, each with components. Once any is listed, a delivery to an unlisted region is refused (`422`). With none listed, every in-country delivery is taxed at the home rate. | Answer 5.Q1 ("set the rate for each province you ship to"), while a tenant that never configured regions behaves as before. |
| 5.D3 | A delivery to another country carries no tax and is accepted only with `tax.ships_internationally`; the settings refuse that flag unless `tax.international_no_tax_confirmed` is also true. The order logic checks both again at calculation time. | Answer 5.Q1 ("tenant should validate that"): the confirmation is written down in the settings, and a hand-edited record can't skip it. |
| 5.D4 | Tax is computed per line and per component, each amount rounded to the cent; `tax` = the sum of the per-component amounts. `taxes[]` is on every order-summary line, on the summary, on every invoice line and on the invoice. | A single total can't show GST and QST separately, and per-line rounding keeps invoice lines adding up. |
| 5.D5 | Countries and provinces are matched in a normal form (`CA`, `Canada` → `CA`; `Quebec`, `Québec`, `qc` → `QC`) in `src/business_logic/tax_regions.py`. An address with no country or province counts as the store's own. | Addresses carry names, settings carry codes. |
| 5.D6 | Currency is `locale.currency`, per tenant, default CAD. Invoices freeze it when made (`Invoice.currency`, `null` on older invoices). `format_money()` writes amounts for people: `$100.00`, or `100,00 €` when the first language is French. The API still sends plain decimals. | Answer 5.Q2. |
| 5.D7 | Email languages are French and English only: `locale.locales` accepts only `fr-*` and `en-*`; the order confirmation and update emails and their subjects use the tenant's languages, first one primary, both bilingual as before. The two templates now share one builder (`order_email.py`). Picking a different template per tenant is a later release. | Answer 5.Q3. |
| 5.D9 | **The tenant's clock (2026-12-15, owner):** every decision that depends on "now" or "today" for the business uses `locale.timezone` of the tenant (`src/utils/tenant_time.py`: `tenant_now()`, `tenant_today()`, `to_tenant_local()`), never the server's clock and never the customer's: a market's ordering cutoff (`is_past_cutoff`), market messages' dates, the rule that a delivery date can't be in the past, the day carried by an order or invoice number, and the day / hour / month buckets and "today" of the analytics. A tenant in Paris with a customer in Vancouver is held to Paris time. Dates written without an offset (`delivery_date`, `cutoff_hour`, market dates) are the tenant's wall clock; server timestamps (`created_at`, `payment_datetime`) are stored as before and converted when a day or hour is needed. Outside a request the clock is UTC. Spec: `docs/TENANT_TIMEZONE_AND_UNITS_REQUEST.md`. | A tenant in another zone than the server had its cutoffs and its days decided in the server's zone. |
| 5.D10 | **Units are international (SI), not configurable (2026-12-15, owner):** distances in km and m, lengths in cm, mass in kg and g, always. There is no km/mi setting and none is planned; `max_distance_km` and `distance_km` stay as they are. | One standard everywhere; the roadmap's "distance units from settings" is dropped. |
| 5.D8 | The payment receipt and the internal payment email stay English (they were never bilingual) but use the tenant's currency and name each tax charged. | Out of scope of the bilingual wording; money and tax were the single-tenant leftovers. |
| 5.D9 | `taxes[]` is added next to `tax`; nothing is renamed or removed. | Answer 5.Q4: consumers will adapt, but there is no reason to break them. |

## Resolution

Built 2026-12-14:
- `src/models/tenant_settings.py`: `TaxComponent`, `TaxRegion`, the new `TaxSettings` fields and `TenantSettings.tax_for_destination()`.
- `src/business_logic/tax_regions.py`, `src/utils/money.py`, `src/exceptions/tenant_exceptions.py` (`TaxRegionError`, a 422 and a `ValueError`).
- `src/business_logic/order_logic.py`: `tax_components(order)`, `tax_breakdown()`, `apply_tax()`, `sum_taxes()`; the summary gains `taxes` and `currency`.
- `src/models/invoice.py` (`InvoiceTax`, `taxes`, `currency`), `invoice_logic.py` (`apply_resync` shared with `order_service.py`).
- `src/email_template/language.py`, `order_email.py` (confirmation and update), money and tax names in the receipt and payment emails; subjects in `notification_logic.py`.
- `API_CONTRACT.md` 7.22.

Added 2026-12-16: the customer's inquiry confirmation email (body and subject) follows the tenant's languages like the order emails (`tests/test_localization.py::check_inquiry_confirmation_language`). Staff, receipt and internal emails stay English (5.D8).

Left from the roadmap scope, not built:
- The `scripts/tenant_settings.py` help text and the console request do not show the new tax fields beyond one note.

## Verification

`tests/test_localization.py` (offline, moto): settings validation (international confirmation, duplicate region, rate range, French/English-only locales); a Quebec delivery charges GST + QST per line and in total, province written as `QC`, `Quebec`, `Québec` or `qc`; Ontario HST; the home province by name; an unlisted province refused; a tenant with no regional table unchanged; international delivery refused unless enabled and confirmed, then untaxed (`US`, `USA`, `United States`); invoice `taxes` and `currency` through create, save, read and an older invoice without them; bilingual, English-only and French-only emails, euro formatting, one row per tax. Exit criteria: a Quebec-style tenant gets GST + QST lines and French-first bilingual emails; an Ontario-style tenant gets HST and English-only emails; a single-rate tenant without regions reproduces today's numbers.
