#!/bin/bash

# API Test Script — Store Credit & Partial Payment
# Prerequisites:
#   - docker-compose up -d (DynamoDB running on localhost:8000)
#   - python quart_app.py (Quart app running on localhost:5001)
#   - POST /api/setup-db called (tables initialized)

set -e

BASE_URL="http://localhost:5001/api"
API_KEY="mysecretkey"
CONTENT_TYPE="application/json"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo "=========================================="
echo "API Endpoint Test Suite"
echo "=========================================="
echo ""

# Helper function to make API requests
api_call() {
    local method=$1
    local endpoint=$2
    local data=$3
    local expected_status=$4

    echo -e "${YELLOW}[TEST] ${method} ${endpoint}${NC}"

    if [ -z "$data" ]; then
        response=$(curl -s -w "\n%{http_code}" -X "$method" \
            -H "X-API-KEY: $API_KEY" \
            -H "Content-Type: $CONTENT_TYPE" \
            "$BASE_URL$endpoint")
    else
        response=$(curl -s -w "\n%{http_code}" -X "$method" \
            -H "X-API-KEY: $API_KEY" \
            -H "Content-Type: $CONTENT_TYPE" \
            -d "$data" \
            "$BASE_URL$endpoint")
    fi

    http_code=$(echo "$response" | tail -n1)
    body=$(echo "$response" | head -n-1)

    if [ "$http_code" = "$expected_status" ]; then
        echo -e "${GREEN}✓ Status $http_code (expected $expected_status)${NC}"
        echo "$body" | jq '.' 2>/dev/null || echo "$body"
    else
        echo -e "${RED}✗ Status $http_code (expected $expected_status)${NC}"
        echo "$body"
        return 1
    fi
    echo ""
}

# ============================================================================
# TEST 1: Create a test client
# ============================================================================
echo ""
echo "TEST 1: Create test client"
echo "----------------------------------------"

CREATE_CLIENT_RESPONSE=$(curl -s -X POST \
    -H "X-API-KEY: $API_KEY" \
    -H "Content-Type: $CONTENT_TYPE" \
    -d '{
        "first_name": "Test",
        "last_name": "User",
        "email": "test@example.com",
        "phone": "555-0001"
    }' \
    "$BASE_URL/clients/create")

CLIENT_ID=$(echo "$CREATE_CLIENT_RESPONSE" | jq -r '.data.client_id // empty')
echo "Created client: $CLIENT_ID"
echo "$CREATE_CLIENT_RESPONSE" | jq '.'
echo ""

if [ -z "$CLIENT_ID" ]; then
    echo -e "${RED}Failed to create client${NC}"
    exit 1
fi

# ============================================================================
# TEST 2: Create an order and get invoice
# ============================================================================
echo ""
echo "TEST 2: Create order and invoice"
echo "----------------------------------------"

CREATE_ORDER_RESPONSE=$(curl -s -X POST \
    -H "X-API-KEY: $API_KEY" \
    -H "Content-Type: $CONTENT_TYPE" \
    -d "{
        \"client_id\": \"$CLIENT_ID\",
        \"delivery_method\": \"Pickup\",
        \"items\": [
            {
                \"item_id\": \"item_test_123\",
                \"quantity\": 2,
                \"price\": \"25.00\",
                \"option_id\": \"opt_default\"
            }
        ]
    }" \
    "$BASE_URL/orders/create")

ORDER_ID=$(echo "$CREATE_ORDER_RESPONSE" | jq -r '.data.order_id // empty')
echo "Created order: $ORDER_ID"
echo "$CREATE_ORDER_RESPONSE" | jq '.'
echo ""

if [ -z "$ORDER_ID" ]; then
    echo -e "${RED}Failed to create order${NC}"
    exit 1
fi

# Get invoice
INVOICE_RESPONSE=$(curl -s -X GET \
    -H "X-API-KEY: $API_KEY" \
    "$BASE_URL/invoices/order/$ORDER_ID")

INVOICE_ID=$(echo "$INVOICE_RESPONSE" | jq -r '.data[0].invoice_id // empty')
echo "Got invoice: $INVOICE_ID"
echo ""

if [ -z "$INVOICE_ID" ]; then
    echo -e "${RED}Failed to get invoice${NC}"
    exit 1
fi

# ============================================================================
# TEST 3: Issue Store Credit (POST /api/clients/<client_id>/credit)
# ============================================================================
echo ""
echo "TEST 3: Issue Store Credit"
echo "----------------------------------------"

ISSUE_CREDIT_DATA=$(jq -n \
    --arg amount "50.00" \
    --arg reason "Promotional credit for customer" \
    '{amount: $amount, reason: $reason}')

ISSUE_CREDIT_RESPONSE=$(curl -s -X POST \
    -H "X-API-KEY: $API_KEY" \
    -H "Content-Type: $CONTENT_TYPE" \
    -d "$ISSUE_CREDIT_DATA" \
    "$BASE_URL/clients/$CLIENT_ID/credit")

CREDIT_ID=$(echo "$ISSUE_CREDIT_RESPONSE" | jq -r '.data.credit_id // empty')
echo "Issued credit: $CREDIT_ID"
echo "$ISSUE_CREDIT_RESPONSE" | jq '.'
echo ""

if [ -z "$CREDIT_ID" ]; then
    echo -e "${RED}Failed to issue credit${NC}"
    exit 1
fi

# ============================================================================
# TEST 4: Verify client credit_balance
# ============================================================================
echo ""
echo "TEST 4: Verify Client Credit Balance"
echo "----------------------------------------"

CLIENT_RESPONSE=$(curl -s -X GET \
    -H "X-API-KEY: $API_KEY" \
    "$BASE_URL/clients/id/$CLIENT_ID")

CREDIT_BALANCE=$(echo "$CLIENT_RESPONSE" | jq -r '.data.credit_balance // "not found"')
echo "Client credit_balance: $CREDIT_BALANCE"
echo "$CLIENT_RESPONSE" | jq '.data | {client_id, first_name, last_name, credit_balance}'
echo ""

if [ "$CREDIT_BALANCE" != "50.00" ]; then
    echo -e "${RED}Credit balance mismatch: expected 50.00, got $CREDIT_BALANCE${NC}"
    exit 1
fi

# ============================================================================
# TEST 5: Redeem Store Credit (POST /api/payments/redeem-credit)
# ============================================================================
echo ""
echo "TEST 5: Redeem Store Credit"
echo "----------------------------------------"

REDEEM_CREDIT_DATA=$(jq -n \
    --arg invoice_id "$INVOICE_ID" \
    --arg order_id "$ORDER_ID" \
    --arg client_id "$CLIENT_ID" \
    --arg amount "25.00" \
    '{invoice_id: $invoice_id, order_id: $order_id, client_id: $client_id, amount: $amount}')

REDEEM_RESPONSE=$(curl -s -X POST \
    -H "X-API-KEY: $API_KEY" \
    -H "Content-Type: $CONTENT_TYPE" \
    -d "$REDEEM_CREDIT_DATA" \
    "$BASE_URL/payments/redeem-credit")

PAYMENT_ID=$(echo "$REDEEM_RESPONSE" | jq -r '.data.payment_id // empty')
echo "Redeemed credit, created payment: $PAYMENT_ID"
echo "$REDEEM_RESPONSE" | jq '.'
echo ""

if [ -z "$PAYMENT_ID" ]; then
    echo -e "${RED}Failed to redeem credit${NC}"
    exit 1
fi

# ============================================================================
# TEST 6: Verify credit balance after redemption
# ============================================================================
echo ""
echo "TEST 6: Verify Credit Balance After Redemption"
echo "----------------------------------------"

CLIENT_RESPONSE2=$(curl -s -X GET \
    -H "X-API-KEY: $API_KEY" \
    "$BASE_URL/clients/id/$CLIENT_ID")

CREDIT_BALANCE_AFTER=$(echo "$CLIENT_RESPONSE2" | jq -r '.data.credit_balance // "not found"')
echo "Client credit_balance after redemption: $CREDIT_BALANCE_AFTER"
echo ""

if [ "$CREDIT_BALANCE_AFTER" != "25.00" ]; then
    echo -e "${RED}Credit balance mismatch: expected 25.00, got $CREDIT_BALANCE_AFTER${NC}"
    exit 1
fi

# ============================================================================
# TEST 7: Verify invoice payments array
# ============================================================================
echo ""
echo "TEST 7: Verify Invoice Payments Array"
echo "----------------------------------------"

INVOICE_DETAIL=$(curl -s -X GET \
    -H "X-API-KEY: $API_KEY" \
    "$BASE_URL/invoices/$INVOICE_ID")

echo "$INVOICE_DETAIL" | jq '{invoice_id: .data.invoice_id, status: .data.status, payments: .data.payments}'
echo ""

PAYMENT_COUNT=$(echo "$INVOICE_DETAIL" | jq '.data.payments | length')
if [ "$PAYMENT_COUNT" -gt 0 ]; then
    echo -e "${GREEN}✓ Invoice has $PAYMENT_COUNT payment(s)${NC}"
else
    echo -e "${YELLOW}⚠ Invoice has no payments array or is empty${NC}"
fi

# ============================================================================
# TEST 8: Error validation — reject invalid amounts
# ============================================================================
echo ""
echo "TEST 8: Error Validation — Invalid Credit Amounts"
echo "----------------------------------------"

echo "Testing: Issue credit with amount = 0 (should fail)"
INVALID_CREDIT=$(curl -s -w "\n%{http_code}" -X POST \
    -H "X-API-KEY: $API_KEY" \
    -H "Content-Type: $CONTENT_TYPE" \
    -d '{"amount": "0", "reason": "Invalid"}' \
    "$BASE_URL/clients/$CLIENT_ID/credit")

STATUS=$(echo "$INVALID_CREDIT" | tail -n1)
if [ "$STATUS" = "400" ]; then
    echo -e "${GREEN}✓ Correctly rejected zero amount (400)${NC}"
else
    echo -e "${RED}✗ Should reject zero amount (got $STATUS)${NC}"
fi
echo ""

echo "Testing: Redeem more credit than available (should fail)"
INVALID_REDEEM=$(curl -s -w "\n%{http_code}" -X POST \
    -H "X-API-KEY: $API_KEY" \
    -H "Content-Type: $CONTENT_TYPE" \
    -d "{\"invoice_id\": \"$INVOICE_ID\", \"order_id\": \"$ORDER_ID\", \"client_id\": \"$CLIENT_ID\", \"amount\": \"999.00\"}" \
    "$BASE_URL/payments/redeem-credit")

STATUS=$(echo "$INVALID_REDEEM" | tail -n1)
if [ "$STATUS" = "400" ]; then
    echo -e "${GREEN}✓ Correctly rejected excessive redeem amount (400)${NC}"
else
    echo -e "${RED}✗ Should reject excessive amount (got $STATUS)${NC}"
fi

echo ""
echo "=========================================="
echo "Test Suite Complete"
echo "=========================================="
