import re
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from sqlalchemy.dialects import postgresql

from src.server.application import auth_service as svc
from src.server.application import control_service as service
from src.server.application.routers import control
from src.shared.db import get_async_session
from src.shared.schemas import (
    ControlStateCode as S,
    RoleCode,
    UserInfo,
    ValidationCheckCode,
    ValidationItem,
    ValidationReport,
)

httpx = pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

API = "/api/v1"

ADMIN_ROUTES = [
    ("GET", f"{API}/mode-admissions"),
    ("POST", f"{API}/mode-admissions"),
    ("POST", f"{API}/mode-admissions/1/revoke"),
    ("POST", f"{API}/control/mode"),
]
OPERATOR_ROUTES = [
    ("POST", f"{API}/decisions/1/confirm"),
    ("POST", f"{API}/decisions/1/reject"),
    ("POST", f"{API}/control/takeover"),
    ("POST", f"{API}/control/release"),
    ("POST", f"{API}/control/manual-command"),
    ("POST", f"{API}/control/manual-command/validate"),
]
READER_ROUTES = [
    ("GET", f"{API}/object-states"),
    ("GET", f"{API}/traffic-objects/1/state"),
    ("GET", f"{API}/traffic-objects/1/state-history"),
    ("GET", f"{API}/decisions"),
    ("GET", f"{API}/decisions/1"),
]

MANUAL_BODY = {
    "traffic_object_id": 99,
    "phases": [{"sequence_no": 1, "phase_id": 11, "green_s": 30}],
}
MANUAL_BODY_5 = {**MANUAL_BODY, "traffic_object_id": 5}


def _user(*roles: RoleCode, user_id: int = 7) -> UserInfo:
    return UserInfo(
        app_user_id=user_id,
        login=f"user{user_id}",
        full_name="Тестовый Пользователь",
        roles=list(roles),
    )

def _sql(statement: object) -> str:
    return str(
        statement.compile(  # type: ignore[attr-defined]
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

class FakeScalars:
    def __init__(self, rows: list[object]) -> None:
        self._rows = rows

    def all(self) -> list[object]:
        return list(self._rows)


class FakeSession:
    def __init__(
        self,
        scalars_results: list[list[object]] | None = None,
        scalar_results: list[object] | None = None,
        execute_rows: list[object] | None = None,
        get_result: object = None,
    ) -> None:
        self.statements: list[object] = []
        self._scalars = list(scalars_results or [])
        self._scalar_queue = list(scalar_results or [])
        self._execute_rows = execute_rows or []
        self._get_result = get_result

    async def scalars(self, statement: object) -> FakeScalars:
        self.statements.append(statement)
        return FakeScalars(self._scalars.pop(0) if self._scalars else [])

    async def scalar(self, statement: object) -> object:
        self.statements.append(statement)
        return self._scalar_queue.pop(0) if self._scalar_queue else None

    async def execute(self, statement: object, *_args: object) -> FakeScalars:
        self.statements.append(statement)
        return FakeScalars(self._execute_rows)

    async def get(self, _model: object, _key: object) -> object:
        return self._get_result

def _routes() -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for route in control.router.routes:
        assert isinstance(route, APIRoute)
        path = API + re.sub(r"\{[^}]+\}", "1", route.path)
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            result.append((method, path))
    return result

ALL_ROUTES = _routes()

@pytest.fixture
def make_client() -> Iterator:
    clients: list[TestClient] = []

    def factory(user: UserInfo | None = None, session: FakeSession | None = None):
        app = FastAPI()
        app.include_router(control.router, prefix=API)
        fake = session or FakeSession()

        async def session_dep():
            yield fake

        if user is not None:
            app.dependency_overrides[svc.get_current_user] = lambda: user
        app.dependency_overrides[get_async_session] = session_dep
        client = TestClient(app, raise_server_exceptions=False)
        clients.append(client)
        return client, fake

    yield factory
    for client in clients:
        client.close()

def _object(*, controllable: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        traffic_object_id=5, intersection_id=1, is_controllable=controllable
    )

def _patch_state(monkeypatch: pytest.MonkeyPatch, state: S) -> None:
    async def fake_load_state_locked(_session: object, object_id: int):
        return SimpleNamespace(traffic_object_id=object_id), state

    monkeypatch.setattr(service, "load_state_locked", fake_load_state_locked)

# Перечень маршрутов
def test_route_inventory_is_complete() -> None:
    expected = set(ADMIN_ROUTES) | set(OPERATOR_ROUTES) | set(READER_ROUTES)
    assert len(ALL_ROUTES) == 15
    assert set(ALL_ROUTES) == expected

@pytest.mark.parametrize(("method", "path"), ALL_ROUTES)
def test_unauthenticated_requests_get_401(make_client, method, path) -> None:
    client, session = make_client()
    response = client.request(method, path, json={})
    assert response.status_code == 401, (method, path)
    assert session.statements == []

# Права по ролям
@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
@pytest.mark.parametrize(
    "role", [RoleCode.OPERATOR, RoleCode.RESEARCHER], ids=lambda r: r.value
)
def test_admin_routes_forbidden_for_other_roles(
    make_client, role: RoleCode, method: str, path: str
) -> None:
    client, session = make_client(_user(role))
    response = client.request(method, path, json={})
    assert response.status_code == 403, (method, path)
    assert session.statements == []

@pytest.mark.parametrize(("method", "path"), OPERATOR_ROUTES)
@pytest.mark.parametrize(
    "role", [RoleCode.ADMIN, RoleCode.RESEARCHER], ids=lambda r: r.value
)
def test_operator_routes_forbidden_without_operator_role(
    make_client, role: RoleCode, method: str, path: str
) -> None:
    client, session = make_client(_user(role))
    response = client.request(method, path, json={})
    assert response.status_code == 403, (method, path)
    assert session.statements == []

@pytest.mark.parametrize(("method", "path"), READER_ROUTES)
def test_read_routes_forbidden_without_roles(make_client, method, path) -> None:
    client, session = make_client(_user())
    response = client.request(method, path)
    assert response.status_code == 403, (method, path)
    assert session.statements == []

@pytest.mark.parametrize("role", list(RoleCode), ids=lambda r: r.value)
def test_every_role_can_read_object_states(make_client, role: RoleCode) -> None:
    session = FakeSession(scalars_results=[[7]])
    client, _ = make_client(_user(role), session)
    response = client.get(f"{API}/object-states")
    assert response.status_code == 200
    assert response.json() == []

# Область видимости
@pytest.mark.parametrize("role", [RoleCode.ADMIN, RoleCode.RESEARCHER])
def test_admin_and_researcher_read_decisions_without_operator_filter(
    make_client, role: RoleCode
) -> None:
    client, session = make_client(_user(role))
    response = client.get(f"{API}/decisions")
    assert response.status_code == 200
    assert len(session.statements) == 1  # запрос закреплений не выполняется
    assert "operator_assignment" not in _sql(session.statements[0]).lower()

def test_operator_with_admin_role_is_unrestricted(make_client) -> None:
    client, session = make_client(_user(RoleCode.OPERATOR, RoleCode.ADMIN))
    assert client.get(f"{API}/decisions").status_code == 200
    assert len(session.statements) == 1

def test_operator_decisions_are_filtered_by_assigned_objects(make_client) -> None:
    session = FakeSession(scalars_results=[[7]])
    client, _ = make_client(_user(RoleCode.OPERATOR), session)
    assert client.get(f"{API}/decisions").status_code == 200
    assert len(session.statements) == 2
    assert "IN (7)" in _sql(session.statements[1])

def test_operator_object_states_are_filtered_by_assigned_objects(
    make_client,
) -> None:
    session = FakeSession(scalars_results=[[7]])
    client, _ = make_client(_user(RoleCode.OPERATOR), session)
    assert client.get(f"{API}/object-states").status_code == 200
    assert "IN (7)" in _sql(session.statements[1])

@pytest.mark.parametrize(
    "path",
    [
        f"{API}/traffic-objects/99/state",
        f"{API}/traffic-objects/99/state-history",
    ],
)
def test_operator_gets_404_for_foreign_object_state(make_client, path) -> None:
    session = FakeSession(scalars_results=[[7]])
    client, _ = make_client(_user(RoleCode.OPERATOR), session)
    assert client.get(path).status_code == 404
    assert "IN (7)" in _sql(session.statements[1])

def test_unknown_decision_gives_404(make_client) -> None:
    client, _ = make_client(_user(RoleCode.RESEARCHER))
    assert client.get(f"{API}/decisions/99").status_code == 404

@pytest.mark.parametrize(
    ("path", "body"),
    [
        (f"{API}/control/takeover", {"traffic_object_id": 99}),
        (f"{API}/control/release", {"traffic_object_id": 99}),
        (f"{API}/control/manual-command", MANUAL_BODY),
        (f"{API}/control/manual-command/validate", MANUAL_BODY),
        (f"{API}/decisions/10/confirm", {}),
        (f"{API}/decisions/10/reject", {"reason": "не подходит"}),
    ],
)
def test_operator_gets_404_for_foreign_object_actions(
    make_client, path: str, body: dict
) -> None:
    session = FakeSession(scalars_results=[[7]])
    client, _ = make_client(_user(RoleCode.OPERATOR), session)
    response = client.post(path, json=body)
    assert response.status_code == 404, path

def test_unrestricted_operator_action_runs_single_visibility_query(
    make_client,
) -> None:
    client, session = make_client(_user(RoleCode.OPERATOR, RoleCode.ADMIN))
    response = client.post(f"{API}/control/takeover", json={"traffic_object_id": 99})
    assert response.status_code == 404
    assert len(session.statements) == 1  # без запроса закреплений

@pytest.mark.parametrize(
    ("path", "body"),
    [
        (f"{API}/control/mode", {"traffic_object_id": 99, "control_state": "CLASSIC"}),
        (f"{API}/mode-admissions", {"traffic_object_id": 99, "basis_run_id": 1}),
        (f"{API}/mode-admissions/5/revoke", None),
    ],
)
def test_admin_gets_404_for_missing_target(make_client, path, body) -> None:
    client, _ = make_client(_user(RoleCode.ADMIN))
    response = client.post(path, json=body) if body is not None else client.post(path)
    assert response.status_code == 404, path

def test_admin_lists_admissions_with_filters(make_client) -> None:
    client, session = make_client(_user(RoleCode.ADMIN))
    response = client.get(
        f"{API}/mode-admissions?traffic_object_id=5&active_only=true"
    )
    assert response.status_code == 200
    assert response.json() == []
    sql = _sql(session.statements[0]).lower()
    assert "traffic_object_id = 5" in sql
    assert "revoked_at is null" in sql

# Валидация запросов
def test_manual_mode_cannot_be_set_by_admin(make_client) -> None:
    client, session = make_client(_user(RoleCode.ADMIN))
    response = client.post(
        f"{API}/control/mode",
        json={"traffic_object_id": 1, "control_state": "MANUAL"},
    )
    assert response.status_code == 422
    assert session.statements == []

@pytest.mark.parametrize(
    "path",
    [
        f"{API}/decisions/0",
        f"{API}/decisions/abc",
        f"{API}/traffic-objects/0/state",
        f"{API}/traffic-objects/1/state-history?limit=0",
        f"{API}/traffic-objects/1/state-history?limit=201",
        f"{API}/decisions?status=BOGUS",
        f"{API}/decisions?limit=201",
    ],
)
def test_invalid_parameters_give_422(make_client, path: str) -> None:
    client, _ = make_client(_user(RoleCode.RESEARCHER))
    assert client.get(path).status_code == 422, path

@pytest.mark.parametrize(
    ("path", "body"),
    [
        (f"{API}/decisions/1/reject", {}),  # причина обязательна
        (f"{API}/control/takeover", {"traffic_object_id": 1, "лишнее": 1}),
        (f"{API}/control/manual-command", {"traffic_object_id": 1, "phases": []}),
    ],
)
def test_invalid_operator_bodies_give_422(make_client, path, body) -> None:
    session = FakeSession(scalars_results=[[1]])
    client, _ = make_client(_user(RoleCode.OPERATOR), session)
    assert client.post(path, json=body).status_code == 422

# Отказы по состоянию объекта (409)
@pytest.mark.parametrize(
    ("path", "body", "state", "expected"),
    [
        (
            f"{API}/control/release",
            {"traffic_object_id": 5},
            S.DECISION_SUPPORT,
            "не находится под ручным управлением",
        ),
        (
            f"{API}/control/takeover",
            {"traffic_object_id": 5},
            S.MANUAL,
            "уже находится под ручным управлением",
        ),
        (
            f"{API}/control/manual-command",
            MANUAL_BODY_5,
            S.CLASSIC,
            "только при ручном управлении",
        ),
    ],
)
def test_operator_action_denied_by_object_state(
    make_client, monkeypatch, path, body, state, expected
) -> None:
    _patch_state(monkeypatch, state)
    session = FakeSession(scalars_results=[[5]], scalar_results=[_object()])
    client, _ = make_client(_user(RoleCode.OPERATOR), session)
    response = client.post(path, json=body)
    assert response.status_code == 409
    assert expected in response.json()["detail"]

def test_takeover_denied_for_uncontrolled_object(make_client, monkeypatch) -> None:
    _patch_state(monkeypatch, S.CLASSIC)
    session = FakeSession(
        scalars_results=[[5]], scalar_results=[_object(controllable=False)]
    )
    client, _ = make_client(_user(RoleCode.OPERATOR), session)
    response = client.post(f"{API}/control/takeover", json={"traffic_object_id": 5})
    assert response.status_code == 409
    assert "вне зоны покрытия" in response.json()["detail"]

@pytest.mark.parametrize("action", ["confirm", "reject"])
def test_decision_actions_denied_outside_decision_support(
    make_client, monkeypatch, action: str
) -> None:
    _patch_state(monkeypatch, S.CLASSIC)
    decision = SimpleNamespace(traffic_object_id=5, decision_status_id=1)
    session = FakeSession(
        scalars_results=[[5]], scalar_results=[decision], get_result=decision
    )
    client, _ = make_client(_user(RoleCode.OPERATOR), session)
    body = {} if action == "confirm" else {"reason": "не подходит"}
    response = client.post(f"{API}/decisions/10/{action}", json=body)
    assert response.status_code == 409
    assert "только в режиме поддержки принятия решений" in response.json()["detail"]

def test_decision_not_awaiting_confirmation_gives_409(
    make_client, monkeypatch
) -> None:
    _patch_state(monkeypatch, S.DECISION_SUPPORT)
    decision = SimpleNamespace(traffic_object_id=5, decision_status_id=4)
    session = FakeSession(
        scalars_results=[[5]],
        scalar_results=[decision, "CONFIRMED"],  # блокировка решения, затем его статус
        get_result=decision,
    )
    client, _ = make_client(_user(RoleCode.OPERATOR), session)
    response = client.post(f"{API}/decisions/10/confirm", json={})
    assert response.status_code == 409
    assert "не ожидает подтверждения" in response.json()["detail"]

def test_automated_mode_requires_active_admission(make_client, monkeypatch) -> None:
    _patch_state(monkeypatch, S.DECISION_SUPPORT)
    session = FakeSession(scalar_results=[_object(), None])  # объект; допуска нет
    client, _ = make_client(_user(RoleCode.ADMIN), session)
    response = client.post(
        f"{API}/control/mode",
        json={"traffic_object_id": 5, "control_state": "AUTOMATED"},
    )
    assert response.status_code == 409
    assert "нет активного допуска" in response.json()["detail"]

def test_automated_mode_cannot_be_set_from_classic(make_client, monkeypatch) -> None:
    _patch_state(monkeypatch, S.CLASSIC)
    session = FakeSession(scalar_results=[_object(), "admission"])
    client, _ = make_client(_user(RoleCode.ADMIN), session)
    response = client.post(
        f"{API}/control/mode",
        json={"traffic_object_id": 5, "control_state": "AUTOMATED"},
    )
    assert response.status_code == 409
    assert "только из режима поддержки" in response.json()["detail"]

# Отказ по результату проверки допустимости
BLOCKING = ValidationItem(
    validation_check=ValidationCheckCode.TOPOLOGY,
    passed=False,
    is_blocking=True,
    details="Нарушение: тест",
)
WARNING = ValidationItem(
    validation_check=ValidationCheckCode.TIMING,
    passed=False,
    is_blocking=False,
    details="Предупреждение: тест",
)
PASSED = ValidationItem(validation_check=ValidationCheckCode.APPLICABILITY, passed=True)

def _report(*items: ValidationItem) -> ValidationReport:
    return ValidationReport(items=list(items))

def test_blocking_violation_gives_422_even_if_warnings_confirmed() -> None:
    with pytest.raises(HTTPException) as info:
        service._enforce_report(_report(BLOCKING, WARNING, PASSED), confirm_warnings=True)
    assert info.value.status_code == 422
    detail = info.value.detail
    assert detail["report"]["is_admissible"] is False
    assert len(detail["report"]["items"]) == 3

def test_unconfirmed_warnings_give_409() -> None:
    with pytest.raises(HTTPException) as info:
        service._enforce_report(_report(WARNING, PASSED), confirm_warnings=False)
    assert info.value.status_code == 409
    assert info.value.detail["report"]["has_warnings"] is True
    assert "confirm_warnings" in info.value.detail["message"]

def test_confirmed_warnings_are_accepted() -> None:
    service._enforce_report(_report(WARNING, PASSED), confirm_warnings=True)

def test_clean_report_is_accepted_without_confirmation() -> None:
    service._enforce_report(_report(PASSED), confirm_warnings=False)