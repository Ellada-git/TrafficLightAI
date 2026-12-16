from __future__ import annotations

from src.client.services.demo_data import (
    NetworkObjectUpdate,
    SafetyUpdate,
    UserCreateRequest,
    UserUpdateRequest,
)

def _network_update(row,
                    **changes) -> NetworkObjectUpdate:
    values = dict(
        name=row.name, complex_name=row.complex_name, is_controllable=row.is_controllable,
        controller_endpoint=row.controller_endpoint, command_ttl_s=row.command_ttl_s,
        active_sources=tuple(s.name for s in row.sources if s.is_active),
    )
    values.update(changes)
    return NetworkObjectUpdate(**values)

def test_user_create_and_validation(provider):
    assert not provider.create_user(UserCreateRequest("ivanov", "12345678", "Дубль", ("OPERATOR",))).ok
    assert not provider.create_user(UserCreateRequest("new", "123", "Новый", ("OPERATOR",))).ok
    assert provider.create_user(UserCreateRequest("new", "12345678", "Новый", ("OPERATOR",), (1, 2))).ok
    created = next(u for u in provider.list_users() if u.login == "new")
    assert created.object_ids == (1, 2) and not created.is_blocked

def test_last_admin_cannot_be_blocked(provider):
    admin = next(u for u in provider.list_users() if "ADMIN" in u.roles)
    assert not provider.update_user(admin.app_user_id, UserUpdateRequest(is_blocked=True)).ok
    assert provider.update_user(1, UserUpdateRequest(is_blocked=True)).ok

def test_admission_flow_and_state_log(provider):
    rows = {r.object_id: r for r in provider.list_admissions()}
    assert rows[2].is_ready and not rows[2].is_active
    assert not rows[3].is_ready and not rows[4].is_covered
    assert not provider.admit_object(3).ok and not provider.admit_object(5).ok
    assert provider.admit_object(2).ok
    assert provider.list_admissions()[1].control_state == "AUTOMATED"
    assert provider.revoke_admission(2).ok
    last = provider.list_state_changes(__import__("src.client.services.demo_data",
                                                  fromlist=["EventFilter"]).EventFilter())[0]
    assert last.reason_code == "ADMIN_REVOCATION"

def test_network_rules(provider):
    rows = {r.object_id: r for r in provider.list_network_objects()}
    assert not provider.update_network_object(4, _network_update(rows[4], is_controllable=True)).ok
    assert provider.update_network_object(
        4, _network_update(rows[4], is_controllable=True, active_sources=("Камера К-4",))
    ).ok
    assert provider.list_admissions()[3].is_covered
    assert not provider.update_network_object(1, _network_update(rows[1], is_controllable=False)).ok
    assert not provider.update_network_object(1, _network_update(rows[1], command_ttl_s=0)).ok

def test_safety_limits_validation_and_journal(provider):
    before = len(provider.list_parameter_changes())
    assert not provider.update_safety_limit(1, SafetyUpdate(120, 100, 50, 10, 0.7)).ok
    assert not provider.update_safety_limit(1, SafetyUpdate(120, 100, 110, 10, 0.7)).ok
    assert not provider.update_safety_limit(1, SafetyUpdate(120, 40, 120, 10, 0.7)).ok
    assert provider.update_safety_limit(1, SafetyUpdate(100, 40, 120, 10, 0.8)).ok
    assert len(provider.list_parameter_changes()) == before + 2
    assert provider.object_detail(1).safety_limit.max_wait_s == 100