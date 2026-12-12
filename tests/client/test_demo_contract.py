from __future__ import annotations

import dataclasses

import pytest

from src.client.services import demo_data as demo
from src.shared.schemas import control as control_schemas
from src.shared.schemas import network as network_schemas

ID_ONLY_MISSING = {
    "validation_check_id",
    "arbitration_rule_id",
    "control_method_id",
    "decision_status_id",
}

CLIENT_ONLY = {
    "ManualCommandRequest": {"confirm_warnings"},
}

DECISION_CONTRACTS = {
    "DecisionPhaseRead": control_schemas.DecisionPhaseRead,
    "DecisionValidationRead": control_schemas.DecisionValidationRead,
    "ControlDecisionRead": control_schemas.ControlDecisionRead,
    "ValidationItem": control_schemas.ValidationItem,
    "ValidationReport": control_schemas.ValidationReport,
    "DecisionPhaseInput": control_schemas.DecisionPhaseInput,
    "ManualCommandRequest": control_schemas.ManualCommandRequest,
}

NETWORK_CONTRACTS = {
    "PhaseRead": network_schemas.PhaseRead,
    "SafetyLimitRead": network_schemas.SafetyLimitRead,
}

def _client_fields(name: str) -> set[str]:
    return {f.name for f in dataclasses.fields(getattr(demo, name))}

@pytest.mark.parametrize("name", sorted(DECISION_CONTRACTS))
def test_decision_structures_match_contract(name: str) -> None:
    schema = DECISION_CONTRACTS[name]
    client = _client_fields(name)
    server = set(schema.model_fields)

    extra = client - server - CLIENT_ONLY.get(name, set())
    assert not extra, f"{name}: полей нет в контракте: {sorted(extra)}"

    missing = server - client - ID_ONLY_MISSING
    assert not missing, f"{name}: не хватает полей контракта: {sorted(missing)}"

@pytest.mark.parametrize("name", sorted(NETWORK_CONTRACTS))
def test_network_structures_match_contract(name: str) -> None:
    schema = NETWORK_CONTRACTS[name]
    assert _client_fields(name) == set(schema.model_fields)

def test_manual_command_payload_is_accepted_by_contract() -> None:
    request = demo.ManualCommandRequest(
        traffic_object_id=4,
        phases=(demo.DecisionPhaseInput(1, 11, 30), demo.DecisionPhaseInput(2, 12, 24)),
        offset_s=5,
        note="Проверка",
    )
    payload = request.to_payload()
    # confirm_warnings согласован с серверной частью, но в схему ещё не добавлен.
    if "confirm_warnings" not in control_schemas.ManualCommandRequest.model_fields:
        payload.pop("confirm_warnings")
    model = control_schemas.ManualCommandRequest.model_validate(payload)
    assert model.traffic_object_id == 4
    assert [p.green_s for p in model.phases] == [30, 24]
    assert model.offset_s == 5

def test_confirm_warnings_defaults_to_false() -> None:
    request = demo.ManualCommandRequest(traffic_object_id=1, phases=())
    assert request.confirm_warnings is False
    assert request.to_payload()["confirm_warnings"] is False

def test_optional_fields_are_omitted_from_payload() -> None:
    payload = demo.ManualCommandRequest(traffic_object_id=1, phases=()).to_payload()
    assert "offset_s" not in payload
    assert "note" not in payload

def test_validation_report_admissibility() -> None:
    warning = demo.ValidationItem("TIMING", False, False, "выше максимума")
    blocking = demo.ValidationItem("TOPOLOGY", False, True, "дубли фаз")
    ok = demo.ValidationItem("APPLICABILITY", True, True, None)

    soft = demo.ValidationReport(items=(warning, ok))
    assert soft.is_admissible and soft.has_warnings

    hard = demo.ValidationReport(items=(warning, blocking, ok))
    assert not hard.is_admissible

    clean = demo.ValidationReport(items=(ok,))
    assert clean.is_admissible and not clean.has_warnings