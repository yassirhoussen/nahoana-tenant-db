# API Test Plan — Partial Payment & Store Credit

## Test Environment
- **Base URL:** `http://localhost:5001/api` (local) or `https://<lambda-endpoint>/api` (AWS)
- **Auth:** All requests require `X-API-KEY: <key>` header
- **Content-Type:** `application/json`

---

## Endpoints to Test

### Step 2: Customer Receipt Email
**No new endpoints** — existing payment creation now branches email template

**Test:** Create a partial payment and full payment, verify email subjects differ

---

### Step 3a: Early Refund
**No new endpoints** — refund handlers updated to allow `Deposit Received` status

**Test:** 
```bash
# Refund a payment on a Deposit Received order
DELETE /api/payments/refund/<payment_id>
POST /api/payments/refund/manual/<payment_id>
```

Expected: Should succeed (previously blocked)

---

### Step 3b: Installment Schedule
**No new endpoints** — invoice responses updated to include payments array

**Test:**
```bash
# Get invoice with payments array
GET /api/invoices/<invoice_id>
GET /api/invoices/order/<order_id>
```

Expected: Response includes `payments[]` array with `status` and `payment_stage` per payment

---

### Step 4: Store Credit System

#### 1. Issue Credit
**Endpoint:** `POST /api/clients/<client_id>/credit`

**Request:**
```json
{
  "amount": "50.00",
  "reason": "Refund credit — payment pmt_abc123",
  "source_payment_id": "pmt_abc123",
  "valid_until": "2026-12-31T23:59:59"
}
```

**Response:** 201 Created
```json
{
  "message": "Credit issued successfully",
  "data": {
    "credit_id": "credit_abc123",
    "client_id": "client_def456",
    "amount": "50.00",
    "reason": "Refund credit — payment pmt_abc123",
    "source_payment_id": "pmt_abc123",
    "redeemed_via_payment_id": null,
    "created_at": "2026-06-26T14:30:00+00:00",
    "valid_until": "2026-12-31T23:59:59+00:00",
    "redeemed_at": null
  }
}
```

**Tests:**
- [ ] Issue credit with all fields ✓
- [ ] Issue credit without optional fields (valid_until, source_payment_id) ✓
- [ ] Reject amount <= 0 (400) ✓
- [ ] Reject amount > source_payment.total when source_payment_id provided (400) ✓
- [ ] Verify credit_balance computed on Client object ✓

---

#### 2. Redeem Credit (Atomic)
**Endpoint:** `POST /api/payments/redeem-credit`

**Request:**
```json
{
  "invoice_id": "inv_abc123",
  "order_id": "order_def456",
  "client_id": "client_ghi789",
  "amount": "25.00",
  "payment_source": "Store Credit"
}
```

**Response:** 201 Created
```json
{
  "message": "Credit redeemed successfully",
  "data": {
    "payment_id": "pmt_xyz789",
    "credit_entry_id": "credit_xyz789",
    "amount": "25.00",
    "order_status": "Payment Received",
    "invoice_status": "Paid"
  }
}
```

**Tests:**
- [ ] Redeem partial credit ✓
- [ ] Redeem full credit (zeroes balance_due) ✓
- [ ] Reject amount > credit_balance (400) ✓
- [ ] Reject amount > invoice.balance_due (400) ✓
- [ ] Verify Payment record created with payment_type="Internal" ✓
- [ ] Verify ClientCreditEntry debit created with redeemed_at set ✓
- [ ] Verify order/invoice status cascades correctly ✓
- [ ] Verify atomicity (both writes succeed or neither) ✓

---

#### 3. Invoice Status Update (Credited)
**Endpoint:** `PUT /api/invoices/<invoice_id>/status`

**Request:**
```json
{ "status": "Credited" }
```

**Response:** 200 OK
```json
{
  "message": "Invoice status updated to Credited",
  "data": { /* Invoice object */ }
}
```

**Tests:**
- [ ] Set invoice status to Credited ✓
- [ ] Verify `credit_entry_id` field on invoice ✓

---

#### 4. Client Credit Balance
**Endpoint:** `GET /api/clients/<client_id>`

**Response:** 200 OK
```json
{
  "message": "Client found",
  "data": {
    "client_id": "client_abc123",
    "first_name": "John",
    "last_name": "Doe",
    "email": "john@example.com",
    "credit_balance": "75.00",
    ...
  }
}
```

**Tests:**
- [ ] Verify credit_balance computed correctly (sum of all entries) ✓
- [ ] Credit balance updates after redemption ✓
- [ ] Credit balance never negative ✓

---

## Test Scenarios

### Scenario 1: Simple Store Credit Workflow
```
1. Client has order with $100 invoice
2. Issue $100 credit (refund of payment)
3. Client pays nothing more
4. Redeem full $100 credit → invoice status = Credited
5. Verify order status = Payment Received, invoice status = Credited
```

### Scenario 2: Partial Credit Redemption
```
1. Issue $50 credit to client
2. Client pays $20 toward $50 invoice
3. Redeem $20 credit
4. Verify: invoice balance_due = $30, credit_balance = $30
5. Verify: order status = Deposit Received (partial payment)
```

### Scenario 3: Multiple Credits
```
1. Issue $30 credit (reason: refund 1)
2. Issue $20 credit (reason: refund 2)
3. Verify: credit_balance = $50 (sum of all entries)
4. Redeem $50 credit
5. Verify: all ledger entries summed correctly
```

### Scenario 4: Error Cases
```
1. Redeem $100 credit on client with $50 balance → 400 error ✓
2. Redeem $100 credit on $50 invoice → 400 error ✓
3. Issue $0 credit → 400 error ✓
4. Issue credit amount > source payment → 400 error ✓
```

---

## Test Execution Checklist

- [ ] All 4 issue-credit tests pass
- [ ] All 8 redeem-credit tests pass  
- [ ] All 3 invoice-status tests pass
- [ ] All 4 client-balance tests pass
- [ ] Scenario 1 (simple workflow) passes
- [ ] Scenario 2 (partial redemption) passes
- [ ] Scenario 3 (multiple credits) passes
- [ ] Scenario 4 (error cases) passes
- [ ] No logger format errors in responses
- [ ] No 500 errors from unhandled exceptions

---

## Tools for Testing

**cURL example:**
```bash
curl -X POST http://localhost:5001/api/clients/client_542cd4/credit \
  -H "X-API-KEY: mysecretkey" \
  -H "Content-Type: application/json" \
  -d '{
    "amount": "50.00",
    "reason": "Refund credit",
    "source_payment_id": "pmt_abc123"
  }'
```

**Postman:** Import as collection with environment variables
- `{{BASE_URL}}` = http://localhost:5001/api
- `{{API_KEY}}` = mysecretkey
- `{{CLIENT_ID}}` = client_542cd4
- `{{INVOICE_ID}}` = inv_xyz789

**REST Client (VS Code):** Use .http files

---

## Known Issues / Limitations

1. **Logger format errors in existing code** — Many handlers have `logger.error("msg:", e)` format issues. These are in pre-existing code and don't affect Step 4, but should be fixed globally.

2. **Transaction number format** — Store credit uses `STORE-CREDIT-{invoice_id}` format. Verify this aligns with payment numbering scheme.

3. **No expiry enforcement** — `valid_until` is tracked but not validated on redemption. Staff must enforce manually.

---

**Last updated:** 2026-06-26  
**Status:** Ready for testing
