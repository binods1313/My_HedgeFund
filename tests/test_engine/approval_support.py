"""Journal-backed approval fixtures for executor-focused tests."""
from engine.executor import RiskApproval, order_fingerprint


def bound_approval(journal, request, correlation_id="test"):
    fingerprint = order_fingerprint(request)
    decision_id = journal.record_risk_decision(
        request.symbol, True, ["test fixture"], order_fingerprint=fingerprint)
    approval_ref = journal.issue_human_approval(decision_id, fingerprint)
    return RiskApproval(
        approved=True, decision_id=str(decision_id), symbol=request.symbol,
        fingerprint=fingerprint, approval_ref=approval_ref, correlation_id=correlation_id,
    )
