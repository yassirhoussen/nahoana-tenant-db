"""
Offline checks for atomic duplicate-transaction rejection
(docs/PAYMENT_INTEGRITY_BACKEND_REQUEST.md). Nothing leaves the process:
DAOs are replaced by an in-memory store and boto3 requests are intercepted
before they are sent. This verifies the application logic and the request
shape, NOT DynamoDB's own atomicity. Run directly:

    python3 tests/test_payment_integrity.py
"""
import json
import os
import sys
import contextvars
import threading
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, ".")
os.environ.update(ENVIRONMENT="development", AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x")

from botocore.awsrequest import AWSResponse

from src.business_logic.sales import payment_logic as pl
from src.dao.sales import payment_dao as pd
from src.models.sales.payment import Payment
from src.models.sales.payment_claim import PaymentClaim
from src.services import dynamodb_service as ds
from src.models.tenant.tenant import Tenant
from src.utils.tenant_context import tenant_scope

# Every check runs as one tenant: tenant tables need a tenant context.
TEST_TENANT = Tenant(tenant_id="t1", name="Test tenant")

PaymentLogic = pl.PaymentLogic


# ── 1. request shape and cancellation parsing ──────────────────────────────
def check_transact_request():
    sent = []
    client = ds.get_dynamodb().meta.client

    def respond(status, body):
        def hook(request, **_):
            sent.append(json.loads(request.body))
            raw = SimpleNamespace(stream=lambda **__: iter([json.dumps(body).encode()]))
            return AWSResponse(request.url, status, {}, raw)
        return hook

    event = "before-send.dynamodb.TransactWriteItems"
    payment = Payment(order_id="o1", payment_type="Credit Card", transaction_number="T1",
                      payment_source="Square", total="3.50")
    claim = PaymentClaim(PaymentClaim.key_for("T1"), payment.payment_id)
    puts = [(PaymentClaim, claim, "attribute_not_exists(claim_key)"), (Payment, payment, None)]

    ok = respond(200, {})
    client.meta.events.register(event, ok)
    assert ds.transact_put(puts) is None
    first, second = (a["Put"] for a in sent[-1]["TransactItems"])
    # one table shared by all tenants (no TABLE_PREFIX here); tenant_id is the partition key
    assert first["TableName"] == PaymentClaim.get_table_name() == "PaymentClaims"
    assert first["Item"]["claim_key"] == {"S": "txn#T1"}
    assert first["Item"]["tenant_id"] == {"S": "t1"}, "transactional writes must be tenant-stamped (and keyed)"
    assert second["Item"]["tenant_id"] == {"S": "t1"}
    assert first["ConditionExpression"] == "attribute_not_exists(claim_key)"
    assert second["Item"]["total"] == {"N": "3.50"}
    assert "invoice_id" not in second["Item"], "None values must be stripped (GSI keys)"
    client.meta.events.unregister(event, ok)

    cancelled = {
        "__type": "com.amazonaws.dynamodb.v20120810#TransactionCanceledException",
        "message": "cancelled",
        "CancellationReasons": [{"Code": "ConditionalCheckFailed"}, {"Code": "None"}],
    }
    failed = respond(400, cancelled)
    client.meta.events.register(event, failed)
    assert ds.transact_put(puts) == ["ConditionalCheckFailed", "None"]
    client.meta.events.unregister(event, failed)


# ── 2. payment flow against an in-memory store ─────────────────────────────
class Store:
    def __init__(self):
        self.lock = threading.Lock()
        self.claims, self.payments = {}, {}
        self.invoice_saves = self.order_saves = self.emails = 0
        self.fail_order_save = False
        self.conflicts = 0

    def transact_put(self, puts):
        (_, claim, _), (_, payment, _), *rest = puts
        assert len(rest) == 1 and rest[0][0].__name__ == "AuditEvent", rest  # the payment_added audit record rides along
        with self.lock:
            if self.conflicts:
                self.conflicts -= 1
                return ["TransactionConflict", "None"]
            if claim.claim_key in self.claims:
                return ["ConditionalCheckFailed", "None"]
            self.claims[claim.claim_key] = claim
            self.payments[payment.payment_id] = payment
            return None

    def save_payment(self, payment, *audit_ops):
        self.audit_ops = len(audit_ops)
        self.payments[payment.payment_id] = payment
        return payment

    def save_invoice(self, _):
        self.invoice_saves += 1

    def save_order(self, _):
        if self.fail_order_save:
            raise Exception("boom")
        self.order_saves += 1


def run(store, calls, racing=False):
    """Run create_payment once per (data, order, invoice); returns outcomes."""
    outcomes = []
    barrier = threading.Barrier(len(calls)) if racing else None

    def lookup(_index, _key, number):
        found = [p for p in list(store.payments.values()) if p.transaction_number == number]
        if barrier and not found:
            barrier.wait()  # every request passes the lookup before any writes
        return found

    def one(data, order, invoice):
        try:
            payment, _, _ = PaymentLogic.create_payment(data, order, invoice)
            outcomes.append(("ok", payment.payment_id))
        except pl.PaymentRejectedError as e:
            outcomes.append((e.status_code, e.extra))
        except Exception as e:
            outcomes.append(("error", str(e)))

    def count_email(*_):
        store.emails += 1

    with patch.object(pd, "transact_put", store.transact_put), \
         patch.object(pl.PaymentDAO, "get_by_secondary_key", side_effect=lookup), \
         patch.object(pl.PaymentDAO, "save_with", side_effect=store.save_payment), \
         patch.object(pl.PaymentDAO, "get", side_effect=lambda k: store.payments.get(k["payment_id"])), \
         patch.object(pl.PaymentDAO, "delete", side_effect=lambda k: store.payments.pop(k["payment_id"])), \
         patch.object(pl.PaymentClaimDAO, "get_for_transaction",
                      side_effect=lambda n: store.claims.get(PaymentClaim.key_for(n))), \
         patch.object(pl.InvoiceDAO, "save", side_effect=store.save_invoice), \
         patch.object(pl.OrderDAO, "save", side_effect=store.save_order), \
         patch.object(PaymentLogic, "_send_payment_received_emails", side_effect=count_email):
        # Threads don't inherit context variables: run each in a copy of this
        # thread's context so it keeps the test tenant (models need it).
        threads = [threading.Thread(target=contextvars.copy_context().run, args=(one, *c)) for c in calls]
        for t in threads:
            t.start()
            if not racing:
                t.join()
        for t in threads:
            t.join()
    return outcomes


def call(number="T1", source="Square", order_id="o1", invoice_id="i1", **extra):
    data = {"order_id": order_id, "invoice_id": invoice_id, "total": "300",
            "payment_type": "Credit Card", "payment_source": source,
            "transaction_number": number, **extra}
    order = SimpleNamespace(order_id=order_id, status="Placed", allow_partial_payment=True)
    invoice = SimpleNamespace(invoice_id=invoice_id, order_id=order_id, status="Pending",
                              to_dict=lambda: {"balance_due": "600"})
    return data, order, invoice


def check_race():
    store = Store()
    outcomes = run(store, [call() for _ in range(20)], racing=True)
    winners = [o for o in outcomes if o[0] == "ok"]
    losers = [o for o in outcomes if o[0] == 409]
    assert len(winners) == 1 and len(losers) == 19, outcomes
    assert all(o[1] == {"code": "duplicate_transaction", "payment_id": winners[0][1]} for o in losers)
    assert (len(store.payments), store.invoice_saves, store.order_saves, store.emails) == (1, 1, 1, 1)


def check_no_foreign_payment_id():
    store = Store()
    run(store, [call()])
    [outcome] = run(store, [call(order_id="o2", invoice_id="i2")])
    assert outcome == (409, {"code": "duplicate_transaction"}), outcome
    # Own order, someone else's invoice_id: that invoice must not unlock the id.
    data, order, invoice = call(order_id="o2", invoice_id="i1")
    invoice.order_id = "o1"
    [outcome] = run(store, [(data, order, invoice)])
    assert outcome == (409, {"code": "duplicate_transaction"}), outcome


def check_refunded_stays_claimed():
    store = Store()
    run(store, [call()])
    next(iter(store.payments.values())).status = "Refunded"
    [outcome] = run(store, [call()])
    assert outcome[0] == 409 and outcome[1]["code"] == "duplicate_transaction", outcome


def check_unclaimed_unchanged():
    for kwargs in ({"source": "Store Credit"}, {"source": "Cash"}, {"number": None},
                   {"number": ""}, {"source": None}):
        store = Store()
        [outcome] = run(store, [call(**kwargs)])
        assert outcome[0] == "ok" and not store.claims, (kwargs, outcome)
        store.fail_order_save = True
        store.payments.clear()
        [outcome] = run(store, [call(**kwargs)])
        assert outcome[0] == "error" and not store.payments, "unclaimed: payment rolled back"


def check_follow_up_failure_keeps_payment():
    store = Store()
    store.fail_order_save = True
    [outcome] = run(store, [call()])
    assert outcome[0] == "error" and len(store.payments) == len(store.claims) == 1
    assert store.emails == 0
    [retry] = run(store, [call()])
    assert retry[0] == 409 and retry[1]["code"] == "duplicate_transaction", retry


def check_conflict_retried():
    store = Store()
    store.conflicts = 2
    [outcome] = run(store, [call()])
    assert outcome[0] == "ok", outcome


if __name__ == "__main__":
    with tenant_scope(TEST_TENANT):
        for check in [v for k, v in list(globals().items()) if k.startswith("check_")]:
            check()
            print(f"PASS {check.__name__}")
