from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter


def _time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)


def _money(value: Any) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    cid = case["case_id"]
    order_ids = case.get("referenced_order_ids") or []
    refs: list[str] = []

    def assign(actor: str, code: str) -> None:
        trace.emit(case_id=cid, event_type="task_assigned", actor="coordinator",
                   target=actor, decision_code=code)

    def handoff(actor: str, code: str) -> None:
        trace.emit(case_id=cid, event_type="handoff", actor=actor,
                   target="coordinator", decision_code=code)

    async def fetch(actor: str, tool: str, **args: str) -> dict[str, Any]:
        evidence = await gateway.call(tool, case_id=cid, **args)
        ref = evidence["evidence_ref"]
        refs.append(ref)
        trace.emit(case_id=cid, event_type="tool_result_consumed", actor=actor,
                   tool_name=tool, evidence_refs=[ref])
        return evidence["data"]

    def fallback(reason: str) -> dict[str, Any]:
        output = insufficient_evidence_output(cid, reason=reason, evidence_refs=refs)
        trace.emit(case_id=cid, event_type="verification_completed", actor="verifier",
                   decision_code="INSUFFICIENT_EVIDENCE", evidence_refs=refs)
        return output

    if not order_ids:
        return fallback("NO_ORDER_ID")
    oid = order_ids[0]
    assign("order-agent", "LOOKUP_ORDER")
    order = await fetch("order-agent", "get_order", order_id=oid)
    handoff("order-agent", "ORDER_FOUND" if order.get("found") is not False else "ORDER_NOT_FOUND")
    if order.get("found") is False:
        return fallback("ORDER_NOT_FOUND")

    message = case.get("customer_message", "").lower()
    payment_problem = any(x in message for x in
                          ("charge", "charged", "payment", "amount taken", "paid", "price"))
    delivery_problem = any(x in message for x in ("late", "promised date", "never received"))
    canceled = order.get("order_status") == "canceled"
    unavailable = order.get("order_status") == "unavailable"
    items: list[dict[str, Any]] = []
    payments: list[dict[str, Any]] = []
    shipment: dict[str, Any] = {}
    conflicts: list[dict[str, Any]] = []
    issue, status, confidence = "insufficient_evidence", "needs_investigation", 0.2
    party, party_id = "unknown", None
    actions = ["ESCALATE_TO_MANUAL_REVIEW"]
    refund = Decimal("0.00")
    lines: list[dict[str, Any]] = []

    if canceled or unavailable or payment_problem or delivery_problem:
        assign("order-agent", "LOOKUP_ITEMS")
        items = (await fetch("order-agent", "get_order_items", order_id=oid)).get("items", [])
        handoff("order-agent", "ITEMS_CHECKED")
    if canceled or unavailable or payment_problem:
        assign("payment-agent", "CHECK_CAPTURES")
        data = await fetch("payment-agent", "get_payments", order_id=oid)
        payments = [p for p in data.get("payments", []) if p.get("status") == "captured"]
        handoff("payment-agent", "CAPTURES_CHECKED")

    if canceled:
        assign("refund-agent", "CHECK_REFUNDS")
        refunds = (await fetch("refund-agent", "get_refunds", order_id=oid)).get("refunds", [])
        handoff("refund-agent", "REFUNDS_CHECKED")
        if refunds:
            assign("policy-agent", "REFUND_SLA")
            policy = await fetch("policy-agent", "get_policy", topic="refund_sla")
            handoff("policy-agent", "REFUND_SLA_APPLIED")
            failed = [r for r in refunds if r.get("status") == "failed"]
            pending = [r for r in refunds if r.get("status") == "pending"]
            if failed and "failed_refund" in policy:
                issue, status, confidence = "refund_failed", "action_required", 0.97
                party, actions = "payment_provider", ["REISSUE_REFUND"]
                refund = sum((_money(r.get("amount")) for r in failed), Decimal("0.00"))
                lines = [{"reason_code": "FAILED_REFUND",
                          "amount_brl": float(_money(r.get("amount"))),
                          "entity_id": r.get("refund_id")} for r in failed]
            elif pending and "pending_within_sla" in policy and all(
                _time(case.get("received_at")) <= _time(r.get("expected_by")) for r in pending
            ):
                issue, status, confidence = "refund_pending", "no_action", 0.96
                party, actions = "platform", ["INFORM_REFUND_ETA"]
        elif payments:
            assign("policy-agent", "CANCELED_REFUND")
            policy = await fetch("policy-agent", "get_policy", topic="refund")
            handoff("policy-agent", "REFUND_RULE_APPLIED")
            if "canceled_or_unavailable_after_payment" in policy:
                issue, status, confidence = "canceled_order_paid", "action_required", 0.98
                party, actions = "platform", ["ISSUE_FULL_REFUND"]
                refund = sum((_money(p.get("payment_value")) for p in payments), Decimal("0.00"))
                lines = [{"reason_code": "CANCELED_ORDER", "amount_brl": float(refund),
                          "entity_id": oid}]

    elif unavailable and payments:
        assign("policy-agent", "UNAVAILABLE_REFUND")
        policy = await fetch("policy-agent", "get_policy", topic="refund")
        handoff("policy-agent", "REFUND_RULE_APPLIED")
        if "canceled_or_unavailable_after_payment" in policy:
            issue, status, confidence = "unavailable_order_paid", "action_required", 0.97
            party, actions = "platform", ["ISSUE_FULL_REFUND"]
            refund = sum((_money(p.get("payment_value")) for p in payments), Decimal("0.00"))
            lines = [{"reason_code": "UNAVAILABLE_ORDER", "amount_brl": float(refund),
                      "entity_id": oid}]

    elif delivery_problem:
        assign("shipment-agent", "CHECK_DELIVERY")
        shipment = await fetch("shipment-agent", "get_shipment", order_id=oid)
        handoff("shipment-agent", "DELIVERY_CHECKED")
        if shipment.get("found") is not False:
            delivered = _time(shipment.get("delivered_at"))
            estimated = _time(shipment.get("estimated_delivery_date"))
            if order.get("order_delivered_customer_date") != shipment.get("delivered_at"):
                assign("policy-agent", "RESOLVE_SOURCE_CONFLICT")
                source_policy = await fetch("policy-agent", "get_policy", topic="data_sources")
                handoff("policy-agent", "SOURCE_POLICY_CHECKED")
                if "Carrier tracking" in source_policy.get("delivery_date", ""):
                    conflicts.append({"field": "delivered_at", "sources": ["order", "shipment"],
                                      "selected_source": "shipment",
                                      "resolution_code": "CARRIER_AUTHORITATIVE"})
            if delivered and estimated:
                if delivered.date() > estimated.date():
                    assign("policy-agent", "LATE_DELIVERY_COMPENSATION")
                    policy = await fetch("policy-agent", "get_policy", topic="late_delivery")
                    handoff("policy-agent", "LATE_DELIVERY_RULE_APPLIED")
                    limits = [_time(i.get("shipping_limit_date")) for i in items]
                    handed = _time(shipment.get("handed_to_carrier_at"))
                    if handed and limits and all(limits) and "compensation" in policy:
                        seller_late = handed > max(limits)
                        issue = "late_delivery_seller" if seller_late else "late_delivery_logistics"
                        status, confidence = "action_required", 0.96
                        party = "seller" if seller_late else "logistics_provider"
                        sellers = {i.get("seller_id") for i in items}
                        party_id = (next(iter(sellers))
                                    if seller_late and len(sellers) == 1 else None)
                        actions = ["REFUND_FREIGHT"]
                        refund = sum((_money(i.get("freight_value")) for i in items),
                                     Decimal("0.00"))
                        lines = [{"reason_code": "LATE_DELIVERY_FREIGHT",
                                  "amount_brl": float(refund), "entity_id": oid}]
                else:
                    issue, status, confidence = "unsupported_claim", "no_action", 0.93
                    party, actions = "customer", ["EXPLAIN_DELIVERY_DATE"]

    elif payment_problem and payments:
        assign("policy-agent", "CHECK_PAYMENT_POLICY")
        policy = await fetch("policy-agent", "get_policy", topic="payments")
        handoff("policy-agent", "PAYMENT_RULE_APPLIED")
        expected = sum((_money(i.get("price")) + _money(i.get("freight_value"))
                        for i in items), Decimal("0.00"))
        captured = sum((_money(p.get("payment_value")) for p in payments), Decimal("0.00"))
        seen: set[tuple[str, Decimal]] = set()
        duplicates: list[dict[str, Any]] = []
        for payment in payments:
            key = (payment.get("authorization_id", ""), _money(payment.get("payment_value")))
            if key[0] and key in seen:
                duplicates.append(payment)
            seen.add(key)
        if duplicates and "duplicate_capture" in policy:
            issue, status, confidence = "duplicate_charge", "action_required", 0.98
            party, actions = "payment_provider", ["REFUND_DUPLICATE_CAPTURE"]
            refund = sum((_money(p.get("payment_value")) for p in duplicates), Decimal("0.00"))
            lines = [{"reason_code": "DUPLICATE_CAPTURE",
                      "amount_brl": float(_money(p.get("payment_value"))),
                      "entity_id": p.get("payment_reference")} for p in duplicates]
        elif captured > expected and items and "overcharge" in policy:
            issue, status, confidence = "payment_mismatch", "action_required", 0.97
            party, actions = "payment_provider", ["REFUND_OVERCHARGE"]
            refund = captured - expected
            lines = [{"reason_code": "OVERCHARGE", "amount_brl": float(refund),
                      "entity_id": oid}]
        elif captured == expected and len(payments) > 1 and "split_payment" in policy:
            issue, status, confidence = "valid_split_payment", "no_action", 0.96
            party, actions = "customer", ["EXPLAIN_SPLIT_PAYMENT"]
        elif captured == expected and items:
            issue, status, confidence = "unsupported_claim", "no_action", 0.88
            party, actions = "customer", ["EXPLAIN_PAYMENT_TOTAL"]

    if issue == "insufficient_evidence":
        return fallback("UNRESOLVED")

    output = insufficient_evidence_output(cid, reason="DRAFT", evidence_refs=refs)
    output["assessment"] = {"primary_issue": issue, "case_status": status,
                            "confidence": confidence}
    output["affected_entities"] = {
        "order_ids": [oid],
        "item_ids": list(dict.fromkeys(i["item_id"] for i in items))[:20],
        "seller_ids": list(dict.fromkeys(i["seller_id"] for i in items))[:20],
        "payment_references": list(dict.fromkeys(p["payment_reference"] for p in payments))[:20],
        "shipment_ids": [shipment["shipment_id"]] if shipment.get("shipment_id") else [],
    }
    output["root_cause_analysis"] = {
        "ranked_causes": [{"cause_code": issue.upper(), "rank": 1}],
        "responsible_parties": [{"party_type": party, "party_id": party_id}],
    }
    output["data_conflicts"] = conflicts
    output["financial_resolution"] = {
        "currency": "BRL", "recommended_refund_brl": float(refund), "refund_lines": lines,
    }
    output["resolution_actions"] = actions
    valid = sum((_money(line["amount_brl"]) for line in lines), Decimal("0.00")) == refund
    valid &= not (status == "no_action" and refund)
    valid &= not (status == "action_required" and not actions)
    valid &= set(output["evidence_refs"]) == set(refs)
    if not valid:
        return fallback("VERIFICATION_FAILED")
    trace.emit(case_id=cid, event_type="verification_completed", actor="verifier",
               decision_code="PASS", evidence_refs=refs)
    return output
