import asyncio
from collections.abc import Iterator
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from sqlalchemy import inspect as sa_inspect

from src.server.application import auth_service as svc
from src.server.application.audit import (
    creation_changes,
    deletion_changes,
    diff,
    format_value,
    record_changes,
    snapshot,
)
from src.server.application.routers import signals
from src.shared.db import get_async_session
from src.shared.models import AuditLog, EventLog, Phase, SafetyLimit
from src.shared.schemas import RoleCode, UserInfo

httpx = pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

API = "/api/v1"
LIMIT_URL = f"{API}/traffic-objects/1/safety-limit"

ADMIN = UserInfo(
    app_user_id=3,
    login="admin",
    full_name="Администратор",
    roles=[RoleCode.ADMIN],
)

# snapshot / diff
def test_snapshot_copies_listed_attributes() -> None:
    row = SimpleNamespace(a=1, b="x", c=None, hidden=5)
    assert snapshot(row, ("a", "b", "c")) == {"a": 1, "b": "x", "c": None}

def test_diff_keeps_only_changed_attributes() -> None:
    assert diff({"a": 1, "b": 2}, {"a": 1, "b": 3}) == {"b": (2, 3)}

def test_diff_of_equal_snapshots_is_empty() -> None:
    assert diff({"a": 1, "b": None}, {"a": 1, "b": None}) == {}

def test_diff_treats_decimal_and_float_as_equal() -> None:
    assert diff({"x": Decimal("0.70")}, {"x": 0.7}) == {}

def test_diff_detects_numeric_change() -> None:
    assert diff({"x": Decimal("0.70")}, {"x": 0.75}) == {
        "x": (Decimal("0.70"), 0.75)
    }

def test_diff_detects_boolean_change() -> None:
    assert diff({"f": False}, {"f": True}) == {"f": (False, True)}

def test_diff_compares_lists_by_content() -> None:
    assert diff({"g": [1, 2]}, {"g": [1, 2]}) == {}
    assert diff({"g": [1, 2]}, {"g": [2, 3]}) == {"g": ([1, 2], [2, 3])}

def test_diff_handles_none_to_value() -> None:
    assert diff({"n": None}, {"n": "a"}) == {"n": (None, "a")}

def test_diff_treats_missing_old_attribute_as_none() -> None:
    assert diff({}, {"a": 1}) == {"a": (None, 1)}

def test_diff_keeps_order_of_new_snapshot() -> None:
    changes = diff({"a": 1, "b": 1}, {"b": 2, "a": 2})
    assert list(changes) == ["b", "a"]

def test_creation_and_deletion_changes() -> None:
    assert creation_changes({"a": 1, "b": None}) == {
        "a": (None, 1),
        "b": (None, None),
    }
    assert deletion_changes({"a": 1}) == {"a": (1, None)}

# format_value
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (True, "true"),
        (False, "false"),
        (Decimal("0.70"), "0.70"),
        (Decimal("1E+2"), "100"),
        (0.7, "0.7"),
        (120, "120"),
        ("abc", "abc"),
        ([1, 2], "1,2"),
        ([], ""),
        ((3, 1), "3,1"),
        ({3, 1, 2}, "1,2,3"),
    ],
)
def test_format_value(value, expected) -> None:
    assert format_value(value) == expected

# record_changes
class FakeSession:
    def __init__(self) -> None:
        self.added: list[object] = []
        self.flushes = 0

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def add_all(self, objs) -> None:
        self.added.extend(objs)

    async def flush(self) -> None:
        self.flushes += 1

def _record(session, entity, key, changes) -> int:
    return asyncio.run(record_changes(session, ADMIN, entity, key, changes))

def _rows(session) -> dict[str, tuple[str | None, str | None]]:
    return {
        row.attribute_name: (row.old_value, row.new_value)
        for row in session.added
        if isinstance(row, AuditLog)
    }

def test_no_changes_write_nothing() -> None:
    session = FakeSession()
    assert _record(session, "phase", 1, {}) == 0
    assert session.added == []
    assert session.flushes == 0

def test_one_row_per_changed_attribute() -> None:
    session = FakeSession()
    count = _record(
        session, "phase", 42, {"green": (30, 35), "name": (None, "A")}
    )
    assert count == 2
    assert session.flushes == 1
    assert _rows(session) == {"green": ("30", "35"), "name": (None, "A")}
    first = session.added[0]
    assert first.app_user_id == ADMIN.app_user_id
    assert first.entity_name == "phase"
    assert first.entity_key == "42"

def test_long_names_and_keys_are_truncated_to_column_limits() -> None:
    session = FakeSession()
    _record(session, "e" * 100, "9" * 100, {"a" * 100: (1, 2)})
    row = session.added[0]
    assert len(row.entity_name) == 64
    assert len(row.entity_key) == 64
    assert len(row.attribute_name) == 64

# Сценарии для S11
def test_safety_limit_update_records_only_changed_field() -> None:
    row = SimpleNamespace(
        max_wait_s=120,
        min_cycle_s=40,
        max_cycle_s=120,
        max_observation_age_s=10,
        min_data_confidence=Decimal("0.70"),
    )
    fields = signals.SAFETY_LIMIT_FIELDS
    old = snapshot(row, fields)
    row.max_wait_s = 90
    row.min_data_confidence = 0.7  # то же значение, но float из запроса
    session = FakeSession()
    _record(session, "safety_limit", 1, diff(old, snapshot(row, fields)))
    assert _rows(session) == {"max_wait_s": ("120", "90")}

def test_phase_update_records_groups_as_one_attribute() -> None:
    phase = SimpleNamespace(
        **{name: 1 for name in signals.PHASE_FIELDS if name != "name"},
        name=None,
    )
    old = snapshot(phase, signals.PHASE_FIELDS)
    old[signals.PHASE_GROUPS_FIELD] = [1, 2]
    phase.default_green_s = 35
    new = snapshot(phase, signals.PHASE_FIELDS)
    new[signals.PHASE_GROUPS_FIELD] = [2, 3]

    session = FakeSession()
    _record(session, signals.AUDIT_PHASE, 5, diff(old, new))
    assert _rows(session) == {
        "default_green_s": ("1", "35"),
        "signal_group_ids": ("1,2", "2,3"),
    }

def test_phase_deletion_records_old_values_only() -> None:
    removed = {"phase_no": 2, "name": "Запад-Восток", "signal_group_ids": [3, 4]}
    session = FakeSession()
    _record(session, signals.AUDIT_PHASE, 5, deletion_changes(removed))
    assert _rows(session) == {
        "phase_no": ("2", None),
        "name": ("Запад-Восток", None),
        "signal_group_ids": ("3,4", None),
    }

# Согласованность перечней атрибутов с ORM-моделями
def _columns(model: type) -> set[str]:
    return {attr.key for attr in sa_inspect(model).column_attrs}

def test_safety_limit_fields_cover_all_value_columns() -> None:
    assert set(signals.SAFETY_LIMIT_FIELDS) == _columns(SafetyLimit) - {
        "traffic_object_id"
    }

def test_phase_fields_cover_all_value_columns() -> None:
    assert set(signals.PHASE_FIELDS) == _columns(Phase) - {"phase_id"}

def test_audit_entity_names_are_fixed() -> None:
    assert signals.AUDIT_SAFETY_LIMIT == "safety_limit"
    assert signals.AUDIT_PHASE == "phase"

# Запись истории при вызове маршрута PUT /traffic-objects/{id}/safety-limit
class RecordingSession:
    def __init__(self, safety_limit: SafetyLimit | None = None) -> None:
        self.safety_limit = safety_limit
        self.added: list[object] = []
        self._event_id = 0

    async def get(self, model: object, key: object) -> object:
        if model is SafetyLimit:
            return self.safety_limit
        return SimpleNamespace(traffic_object_id=key)

    async def scalar(self, _statement: object) -> int:
        return 1  # идентификатор типа события

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def add_all(self, objs) -> None:
        self.added.extend(objs)

    async def flush(self) -> None:
        for obj in self.added:
            if isinstance(obj, EventLog) and obj.event_log_id is None:
                self._event_id += 1
                obj.event_log_id = self._event_id

    async def refresh(self, _obj: object) -> None:
        return None

    async def execute(self, _statement: object, *_args: object) -> None:
        return None

@pytest.fixture
def make_client() -> Iterator:
    clients: list[TestClient] = []

    def factory(session: RecordingSession):
        app = FastAPI()
        app.include_router(signals.router, prefix=API)

        async def session_dep():
            yield session

        app.dependency_overrides[svc.get_current_user] = lambda: ADMIN
        app.dependency_overrides[get_async_session] = session_dep
        client = TestClient(app, raise_server_exceptions=False)
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.close()

PUT_BODY = {
    "max_wait_s": 120,
    "min_cycle_s": 40,
    "max_cycle_s": 120,
    "max_observation_age_s": 10,
    "min_data_confidence": 0.7,
}

def _existing_limit() -> SafetyLimit:
    return SafetyLimit(
        traffic_object_id=1,
        max_wait_s=120,
        min_cycle_s=40,
        max_cycle_s=120,
        max_observation_age_s=10,
        min_data_confidence=Decimal("0.70"),
    )

def _audit_rows(session: RecordingSession) -> list[AuditLog]:
    return [row for row in session.added if isinstance(row, AuditLog)]

def test_put_safety_limit_creation_writes_a_row_per_field(make_client) -> None:
    session = RecordingSession()
    response = make_client(session).put(LIMIT_URL, json=PUT_BODY)
    assert response.status_code == 200

    rows = _audit_rows(session)
    assert len(rows) == 5
    assert {row.entity_name for row in rows} == {"safety_limit"}
    assert {row.entity_key for row in rows} == {"1"}
    assert {row.app_user_id for row in rows} == {ADMIN.app_user_id}
    assert {row.attribute_name: (row.old_value, row.new_value) for row in rows} == {
        "max_wait_s": (None, "120"),
        "min_cycle_s": (None, "40"),
        "max_cycle_s": (None, "120"),
        "max_observation_age_s": (None, "10"),
        "min_data_confidence": (None, "0.7"),
    }
    events = [row for row in session.added if isinstance(row, EventLog)]
    assert len(events) == 1
    assert "заданы ограничения безопасности" in events[0].details

def test_put_safety_limit_update_writes_only_changed_field(make_client) -> None:
    session = RecordingSession(_existing_limit())
    response = make_client(session).put(
        LIMIT_URL, json={**PUT_BODY, "max_wait_s": 90}
    )
    assert response.status_code == 200

    rows = _audit_rows(session)
    assert [(r.attribute_name, r.old_value, r.new_value) for r in rows] == [
        ("max_wait_s", "120", "90")
    ]

def test_put_safety_limit_without_changes_writes_nothing(make_client) -> None:
    session = RecordingSession(_existing_limit())
    response = make_client(session).put(LIMIT_URL, json=PUT_BODY)
    assert response.status_code == 200
    assert session.added == []

def test_put_safety_limit_with_invalid_cycle_bounds_is_rejected(make_client) -> None:
    session = RecordingSession()
    response = make_client(session).put(
        LIMIT_URL, json={**PUT_BODY, "min_cycle_s": 200}
    )
    assert response.status_code == 422
    assert session.added == []