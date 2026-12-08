# Partial Payment Feature — Merge Strategy & Summary

## Overview
Four feature branches implement the complete partial payment, installment scheduling, and store credit system per the delivery plan. All branches inherit Step 1 foundation (models, cascade logic, `allow_partial_payment`, `balance_due`) from earlier commits on `feature/partial_payment`.

---

## Branches & Pull Requests

### 1. **Step 3a: Early Refund** 
**Branch:** `feature/partial-payment-early-refund`  
**Commits:** 1 new (`8c2727b`)

**What it does:**
- Adds `OrderStatus.DEPOSIT_RECEIVED` to both refund handlers' allowed status sets
- Enables staff to refund a partial deposit payment before order prep begins
- Existing cascade logic runs unchanged (payment → Refunded, invoice → Refunded, order → Canceled)

**Files changed:**
- `src/handlers/payment_management.py`: 2 lines (add DEPOSIT_RECEIVED to two sets)

**Test plan:**
- [ ] Create order with `allow_partial_payment=true`, place in `Deposit Received` status
- [ ] Call DELETE or POST refund endpoint → should succeed and cascade correctly
- [ ] Verify `In Preparation` and later statuses still block refund

**Review checklist:**
- [ ] Two refundable status sets both updated
- [ ] No other refund logic changed

---

### 2. **Step 2: Receipt Email Branching**
**Branch:** `feature/partial-payment-receipt-email`  
**Commits:** 1 new (`843e690`)

**What it does:**
- Threads `computed_payment_stage` and `balance_due` into email_data
- Branches customer email subject/copy on payment stage:
  - **Partial:** "Deposit received" subject; mentions balance due and next payment notification
  - **Full:** Original "payment received, order confirmed" copy
- Fixes mislabel: separates "Amount paid today" and "Invoice total" as distinct labeled lines

**Files changed:**
- `src/handlers/payment_management.py`: add email_data fields (2 lines)
- `src/email_template/customer_payment_receipt.py`: branch template logic (55 insertions)

**Test plan:**
- [ ] Create order, make partial payment → email should say "Deposit received" with balance due
- [ ] Create order, make full payment (or final installment that zeroes balance) → email should say "payment confirmed"
- [ ] Verify both "Amount paid today" and "Invoice total" labels appear clearly in both paths

**Review checklist:**
- [ ] Email data includes both `payment_stage` and `balance_due`
- [ ] Subject branching is correct (Partial vs Full)
- [ ] Payment section labels are clear and distinct

---

### 3. **Step 3b: Installment Schedule Support**
**Branch:** `feature/partial-payment-installment-schedule`  
**Commits:** 1 new (`df1352f`)

**What it does:**
- Updates `Invoice.to_dict()` to fetch and include linked payments from PaymentDAO
- Each payment in responses includes `status` and `payment_stage` fields
- Enables shop-front to track installment progress via invoice GET responses
- Verifies `POST /api/payments/create` has no admin-specific behavior (works from shop-front context)

**Files changed:**
- `src/models/invoice.py`: fetch payments in to_dict(), include in response (4 insertions)

**Test plan:**
- [ ] Create invoice, make 2-3 sequential partial payments
- [ ] GET /api/invoices/<id> → payments array should include all payments with status & payment_stage
- [ ] GET /api/invoices/order/<order_id> → same
- [ ] Call POST /api/payments/create without admin role → should work identically

**Review checklist:**
- [ ] Invoice.to_dict() fetches payments via InvoiceIdIndex
- [ ] Payment records include status and payment_stage fields
- [ ] No admin-specific gating in create_payment endpoint

---

### 4. **Step 4: Store Credit System**
**Branch:** `feature/partial-payment-store-credit`  
**Commits:** 2 new (`70dae0b`, `cdee52d`)

**What it does:**
- New `ClientCreditEntry` model: append-only ledger (positive=issued, negative=redeemed)
- New `ClientCreditDAO`: query balance by client_id
- New `"Credited"` invoice status (distinct from `"Refunded"` for reporting)
- New `credit_entry_id` field on Invoice for audit trail
- New `credit_balance` computed field on Client objects
- Two endpoints:
  - `POST /api/clients/<client_id>/credit`: issue credit (validates amount > 0, optional valid_until expiry date)
  - `POST /api/payments/redeem-credit`: atomic redemption (creates Payment + credit debit in single request, cascades status)
- Redemption date tracking: `redeemed_at` auto-set when credit is used

**Files changed:**
- `src/models/client_credit.py` (new): ClientCreditEntry model
- `src/dao/client_credit_dao.py` (new): DAO for credit ledger
- `src/models/constants.py`: add `CREDITED` to InvoiceStatus
- `src/models/invoice.py`: add `credit_entry_id` field to __init__, to_dict(), from_dict()
- `src/models/client.py`: add `credit_balance` computed field to to_dict()
- `src/handlers/client_management.py`: issue-credit endpoint with optional valid_until
- `src/handlers/payment_management.py`: redeem-credit endpoint (atomic) + imports

**Test plan:**
- [ ] Issue credit to a client → credit_id created, amount positive, ledger entry appears
- [ ] Check client.credit_balance → should sum all ClientCreditEntry amounts
- [ ] Redeem credit atomically → both Payment and ClientCreditEntry created in same request
- [ ] Verify balance_due recalculates after redemption (order/invoice status cascades)
- [ ] Check redeemed_at is set when credit used
- [ ] Test valid_until expiry date tracking (optional field)
- [ ] Verify "Credited" invoice status appears when credit used instead of refund
- [ ] Verify credit_entry_id links invoice to the credit transaction

**Review checklist:**
- [ ] ClientCreditEntry model correctly tracks issued vs redeemed (positive/negative)
- [ ] DAO balance_due calculation sums all entries
- [ ] Issue endpoint validates amount > 0 and source payment amount (if provided)
- [ ] Redeem endpoint is truly atomic (both writes succeed or neither)
- [ ] Payment type is "Internal", source is "Store Credit"
- [ ] Cascade logic runs unchanged (balance_due recomputes, order/invoice status updates)
- [ ] New fields (credit_entry_id, credit_balance) appear in responses

---

## Merge Order & Strategy

**Recommended merge order:** 3a → 2 → 3b → 4

This follows the delivery plan sequence and ensures each PR can be independently reviewed without conflicts.

**Merge strategy:** Squash or rebase-merge to keep history clean (4 logical features, not 7 commits).

**Steps:**
1. Create PR from `feature/partial-payment-early-refund` → `main`
   - Link to delivery plan Step 3a
   - Tag for refund logic review
2. Create PR from `feature/partial-payment-receipt-email` → `main`
   - Link to delivery plan Step 2
   - Tag for email template review
3. Create PR from `feature/partial-payment-installment-schedule` → `main`
   - Link to delivery plan Step 3b
   - Tag for integration review (no new endpoints, fetches payments in invoice)
4. Create PR from `feature/partial-payment-store-credit` → `main`
   - Link to delivery plan Step 4
   - Tag for new feature review (models, endpoints, atomic writes)

---

## API Contract Updates

After all PRs merge, update `API_CONTRACT.md`:
- New endpoints: `POST /api/clients/<client_id>/credit`, `POST /api/payments/redeem-credit`
- Modified endpoints: `GET /api/invoices/<id>`, `GET /api/invoices/order/<order_id>` (now include payments array)
- New fields: `Client.credit_balance`, `Invoice.credit_entry_id`, `Payment.status`, `Payment.payment_stage` (already in responses)
- New status: `InvoiceStatus.CREDITED`
- New model: `ClientCreditEntry`

Then copy updated `API_CONTRACT.md` to:
- `sw-admin-console/API_CONTRACT.md`
- `sw-shop-front-lambda/API_CONTRACT.md`

---

## Acceptance Criteria (from Delivery Plan)

- [x] Step 1: Merged (already on main)
- [ ] Step 2: Partial payment receipt email branching tested
- [ ] Step 3a: Deposit refund working (payment → Refunded, order → Canceled)
- [ ] Step 3b: 3+ sequential partial payments work; payment list in invoice responses
- [ ] Step 4: Credit issue/redeem atomic; order/invoice status = "Credited"; redeemed_at tracked

---

## Known Limitations / Future Work

- No automatic credit expiry enforcement (valid_until is tracked but not validated on redemption — staff enforces manually)
- No caching layer for credit balance queries (sequential reads across all ledger entries)
- Store credit can only be redeemed toward invoices, not split across multiple payments

---

## Related Documentation

- [Delivery Plan](./DELIVERY_PLAN_PARTIAL_PAYMENT.md)
- [Partial Payment Request](./PARTIAL_PAYMENT_REQUEST.md)
- [API Contract](./API_CONTRACT.md)
