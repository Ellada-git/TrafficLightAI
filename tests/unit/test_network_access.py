import asyncio
import re
from collections.abc import Iterator

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DataError, IntegrityError

from src.server.application import auth_service as svc
from src.server.application.access_scope import (
    Scope,
    apply_update,
    approach_condition,
    complex_condition,
    flush_or_http,
    intersection_condition,
    lane_condition,
    lane_movement_condition,
    load_scope,
    network_condition,
    object_condition,
    object_link_condition,
)
from src.server.application.routers import network, signals
from src.shared.db import get_async_session
from src.shared.models import TrafficObject
from src.shared.schemas import RoleCode, TrafficObjectUpdate, UserInfo

httpx = pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

def _user(*roles: RoleCode, user_id: int = 7) -> UserInfo:
    return UserInfo(
        app_user_id=user_id,
        login=f"user{user_id}",
        full_name="Тестовый Пользователь",
        roles=list(roles),
    )

def _sql(condition: object) -> str:
    return str(
        condition.compile(  # type: ignore[attr-defined]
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
        scalar_result: object = None,
    ) -> None:
        self.statements: list[object] = []
        self._queue = list(scalars_results or [])
        self._scalar = scalar_result

    async def scalars(self, statement: object) -> FakeScalars:
        self.statements.append(statement)
        return FakeScalars(self._queue.pop(0) if self._queue else [])

    async def scalar(self, statement: object) -> object:
        self.statements.append(statement)
        return self._scalar

    async def get(self, _model: object, _key: object) -> object:
        return None

# Область видимости
def test_scope_unrestricted_allows_any_object() -> None:
    scope = Scope(None)
    assert scope.unrestricted
    assert scope.can_access_object(999)

def test_scope_restricted_allows_only_assigned() -> None:
    scope = Scope(frozenset({1, 2}))
    assert not scope.unrestricted
    assert scope.can_access_object(1)
    assert not scope.can_access_object(3)

@pytest.mark.parametrize("role", [RoleCode.ADMIN, RoleCode.RESEARCHER])
def test_admin_and_researcher_are_unrestricted_without_query(
    role: RoleCode,
) -> None:
    session = FakeSession()
    scope = asyncio.run(load_scope(session, _user(role)))  # type: ignore[arg-type]
    assert scope.unrestricted
    assert session.statements == []

def test_operator_scope_comes_from_assignments() -> None:
    session = FakeSession(scalars_results=[[3, 5]])
    scope = asyncio.run(load_scope(session, _user(RoleCode.OPERATOR)))  # type: ignore[arg-type]
    assert scope.object_ids == frozenset({3, 5})

def test_operator_with_admin_role_is_unrestricted() -> None:
    session = FakeSession()
    user = _user(RoleCode.OPERATOR, RoleCode.ADMIN)
    scope = asyncio.run(load_scope(session, user))  # type: ignore[arg-type]
    assert scope.unrestricted
    assert session.statements == []

_CONDITIONS = [
    object_condition,
    intersection_condition,
    network_condition,
    complex_condition,
    approach_condition,
    lane_condition,
    lane_movement_condition,
    object_link_condition,
]

@pytest.mark.parametrize("builder", _CONDITIONS, ids=lambda f: f.__name__)
def test_unrestricted_condition_adds_no_filter(builder) -> None:  # noqa: ANN001
    assert _sql(builder(Scope(None))).lower() == "true"

@pytest.mark.parametrize("builder", _CONDITIONS, ids=lambda f: f.__name__)
def test_restricted_condition_filters_by_assigned_objects(builder) -> None:  # noqa: ANN001
    sql = _sql(builder(Scope(frozenset({7, 9}))))
    assert "7" in sql and "9" in sql
    assert sql.lower() != "true"

# Перевод ошибок БД в HTTP
class _PgError(Exception):
    def __init__(self, sqlstate: str | None) -> None:
        super().__init__("pg error")
        self.sqlstate = sqlstate

class _FailingSession:
    def __init__(self, error: Exception) -> None:
        self._error = error

    async def flush(self) -> None:
        raise self._error

def _flush_status(error: Exception) -> tuple[int, str]:
    with pytest.raises(HTTPException) as info:
        asyncio.run(
            flush_or_http(
                _FailingSession(error),  # type: ignore[arg-type]
                unique="дубликат",
                references="связи",
            )
        )
    return info.value.status_code, str(info.value.detail)

@pytest.mark.parametrize(
    ("sqlstate", "status_code", "detail"),
    [
        ("23505", 409, "дубликат"),
        ("23503", 409, "связи"),
        ("23514", 422, "Значения нарушают ограничения базы данных"),
        ("23502", 422, "Значения нарушают ограничения базы данных"),
        ("23000", 409, "Операция нарушает ограничения целостности данных"),
        (None, 409, "Операция нарушает ограничения целостности данных"),
    ],
)
def test_integrity_errors_are_mapped(
    sqlstate: str | None, status_code: int, detail: str
) -> None:
    error = IntegrityError("stmt", {}, _PgError(sqlstate))
    assert _flush_status(error) == (status_code, detail)

def test_data_error_gives_422() -> None:
    error = DataError("stmt", {}, _PgError("22003"))
    assert _flush_status(error)[0] == 422

def test_flush_without_error_passes() -> None:
    class OkSession:
        flushed = False

        async def flush(self) -> None:
            self.flushed = True

    session = OkSession()
    asyncio.run(flush_or_http(session))  # type: ignore[arg-type]
    assert session.flushed

def test_apply_update_changes_only_given_fields() -> None:
    entity = TrafficObject(name="Старое", is_controllable=False)
    changed = apply_update(entity, TrafficObjectUpdate(name="Новое"))
    assert changed == ["name"]
    assert entity.name == "Новое"
    assert entity.is_controllable is False

def test_apply_update_skips_unchanged_values() -> None:
    entity = TrafficObject(name="То же", is_controllable=True)
    assert apply_update(entity, TrafficObjectUpdate(name="То же")) == []

def test_apply_update_rejects_empty_body() -> None:
    with pytest.raises(HTTPException) as info:
        apply_update(TrafficObject(name="A"), TrafficObjectUpdate())
    assert info.value.status_code == 400

def test_apply_update_rejects_null_for_required_column() -> None:
    with pytest.raises(HTTPException) as info:
        apply_update(TrafficObject(name="A"), TrafficObjectUpdate(name=None))
    assert info.value.status_code == 422

def test_apply_update_allows_null_for_nullable_column() -> None:
    entity = TrafficObject(name="A", traffic_complex_id=5)
    changed = apply_update(
        entity, TrafficObjectUpdate(traffic_complex_id=None)
    )
    assert changed == ["traffic_complex_id"]
    assert entity.traffic_complex_id is None

# Права на уровне маршрутов
_ROUTERS = (network.router, signals.router)
_PATH_PARAM = re.compile(r"\{[^}]+\}")
_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

def _routes() -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for router in _ROUTERS:
        for route in router.routes:
            assert isinstance(route, APIRoute)
            path = "/api/v1" + _PATH_PARAM.sub("1", route.path)
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                result.append((method, path))
    return result

ALL_ROUTES = _routes()
WRITE_ROUTES = [r for r in ALL_ROUTES if r[0] in _WRITE_METHODS]
READ_ROUTES = [r for r in ALL_ROUTES if r[0] == "GET"]

@pytest.fixture
def make_client() -> Iterator:
    clients: list[TestClient] = []

    def factory(user: UserInfo, session: FakeSession | None = None):
        app = FastAPI()
        for router in _ROUTERS:
            app.include_router(router, prefix="/api/v1")
        fake = session or FakeSession()

        async def session_dep():
            yield fake

        app.dependency_overrides[svc.get_current_user] = lambda: user
        app.dependency_overrides[get_async_session] = session_dep
        client = TestClient(app, raise_server_exceptions=False)
        clients.append(client)
        return client, fake

    yield factory
    for client in clients:
        client.close()

def test_route_inventory_is_not_empty() -> None:
    assert len(WRITE_ROUTES) >= 40
    assert len(READ_ROUTES) >= 20

@pytest.mark.parametrize(("method", "path"), WRITE_ROUTES)
@pytest.mark.parametrize(
    "role", [RoleCode.OPERATOR, RoleCode.RESEARCHER], ids=lambda r: r.value
)
def test_write_routes_forbidden_for_non_admin(
    make_client, role: RoleCode, method: str, path: str
) -> None:
    client, session = make_client(_user(role))
    response = client.request(method, path, json={})
    assert response.status_code == 403, (method, path)
    assert session.statements == []

@pytest.mark.parametrize(("method", "path"), READ_ROUTES)
def test_read_routes_forbidden_without_roles(
    make_client, method: str, path: str
) -> None:
    client, session = make_client(_user())
    response = client.request(method, path)
    assert response.status_code == 403, (method, path)
    assert session.statements == []

def test_researcher_reads_everything_without_operator_filter(
    make_client,
) -> None:
    client, session = make_client(_user(RoleCode.RESEARCHER))
    response = client.get("/api/v1/traffic-objects")
    assert response.status_code == 200
    assert response.json() == []
    assert len(session.statements) == 1  # без запроса закреплений
    assert "operator_assignment" not in _sql(session.statements[0]).lower()

def test_operator_list_is_filtered_by_assigned_objects(make_client) -> None:
    session = FakeSession(scalars_results=[[7], []])
    client, _ = make_client(_user(RoleCode.OPERATOR), session)
    response = client.get("/api/v1/traffic-objects")
    assert response.status_code == 200
    assert len(session.statements) == 2
    assert "IN (7)" in _sql(session.statements[1])

def test_operator_gets_404_for_foreign_object(make_client) -> None:
    session = FakeSession(scalars_results=[[7]], scalar_result=None)
    client, _ = make_client(_user(RoleCode.OPERATOR), session)
    for path in (
        "/api/v1/traffic-objects/99",
        "/api/v1/traffic-objects/99/safety-limit",
        "/api/v1/intersections/99",
    ):
        session._queue = [[7]]
        response = client.get(path)
        assert response.status_code == 404, path

def test_invalid_id_in_path_gives_422(make_client) -> None:
    client, _ = make_client(_user(RoleCode.RESEARCHER))
    assert client.get("/api/v1/networks/0").status_code == 422
    assert client.get("/api/v1/networks/abc").status_code == 422

def test_admin_reads_without_operator_filter(make_client) -> None:
    client, session = make_client(_user(RoleCode.ADMIN))
    assert client.get("/api/v1/networks").status_code == 200
    assert len(session.statements) == 1  # запрос закреплений не выполняется