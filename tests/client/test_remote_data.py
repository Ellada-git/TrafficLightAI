from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import src.client.services.demo_data as dd
from src.client.services.api_client import ApiClient
from src.client.services.remote_data import RemoteDataProvider, parse_dt, short_name
from src.client.services.settings import ConnectionSettings

LOG: list[tuple[str, str, object]] = []
NOW = "2026-12-14T10:00:00Z"

PHASES = [
    {"phase_id": 11, "signal_program_id": 5, "phase_no": 1, "name": "СЮ", "min_green_s": 10,
     "default_green_s": 30, "max_green_s": 60, "yellow_s": 3, "all_red_s": 2, "signal_group_ids": [1]},
    {"phase_id": 12, "signal_program_id": 5, "phase_no": 2, "name": "ЗВ", "min_green_s": 10,
     "default_green_s": 25, "max_green_s": 60, "yellow_s": 3, "all_red_s": 2, "signal_group_ids": [2]},
]
LIMIT = {"traffic_object_id": 1, "max_wait_s": 120, "min_cycle_s": 40, "max_cycle_s": 120,
         "max_observation_age_s": 10, "min_data_confidence": 0.7}
OBJECT = {"traffic_object_id": 1, "intersection_id": 3, "traffic_complex_id": 2, "is_controllable": True,
          "name": "Центральная ул. — Садовая ул.", "sumo_tls_id": "J1", "created_at": NOW}
DETAIL = {**OBJECT, "safety_limit": LIMIT,
          "road_controller": {"road_controller_id": 7, "traffic_object_id": 1, "device_kind_id": 4,
                              "endpoint": "tcp://x:1", "command_ttl_s": 30},
          "observation_sources": [{"observation_source_id": 8, "traffic_object_id": 1, "device_kind_id": 1,
                                   "name": "SUMO", "endpoint": None, "is_active": True}],
          "signal_programs": [{"signal_program_id": 5, "traffic_object_id": 1, "name": "Основная",
                               "is_fallback": False}]}
INTERSECTION = {
    "intersection_id": 3, "road_network_id": 9, "intersection_type_id": 1, "name": "Центр–Сад",
    "latitude": None, "longitude": None,
    "approaches": [{"approach_id": 21, "intersection_id": 3, "approach_no": 1, "street_name": "Центральная",
                    "heading_deg": 0, "monitored_length_m": 120.0, "speed_limit_kmh": 60,
                    "lanes": [{"lane_id": 31, "approach_id": 21, "lane_no": 1, "lane_type_id": 1,
                               "movements": [{"lane_id": 31, "movement_type_id": 1, "signal_group_id": 1}]}]}],
}
REFERENCE = {
    "lane_types": [{"lane_type_id": 1, "code": "THROUGH", "name": "Общая"}],
    "movement_types": [{"movement_type_id": 1, "code": "STRAIGHT", "name": "Прямо", "sumo_dir": "s"}],
    "signal_group_kinds": [{"signal_group_kind_id": 1, "code": "VEHICLE", "name": "Транспорт"}],
    "intersection_types": [{"intersection_type_id": 1, "code": "CROSS", "name": "Перекрёсток", "approach_count": 4}],
    "device_kinds": [{"device_kind_id": 1, "code": "SUMO", "name": "SUMO", "category": "SOURCE"},
                     {"device_kind_id": 4, "code": "FIELD", "name": "Поле", "category": "CONTROLLER"}],
    "control_states": [{"control_state_id": 1, "code": "CLASSIC", "name": "Классический"}],
}
ADMISSIONS = [{"mode_admission_id": 1, "traffic_object_id": 1, "admitted_by": 2, "admitted_at": NOW,
               "basis_run_id": 4, "revoked_at": None, "revoked_by": None, "is_active": True}]
DECISIONS = [{"control_decision_id": 50, "traffic_object_id": 1, "observed_at": None, "created_at": NOW,
              "control_method_id": 1, "arbitration_rule_id": 1, "decision_status_id": 1, "offset_s": None,
              "decided_by": None, "decided_at": None, "reject_reason": None, "control_method_code": "ASCT",
              "arbitration_rule_code": "ASCT_ONLY", "decision_status_code": "AWAITING_CONFIRMATION",
              "phases": [{"control_decision_id": 50, "sequence_no": 1, "phase_id": 11, "green_s": 30}],
              "validations": []}]

ROUTES: dict[tuple[str, str], object] = {
    ("GET", "/reference"): REFERENCE,
    ("GET", "/traffic-objects"): [OBJECT],
    ("GET", "/traffic-objects/1"): DETAIL,
    ("GET", "/intersections/3"): INTERSECTION,
    ("GET", "/intersections"): [{"intersection_id": 3, "latitude": None, "longitude": None}],
    ("GET", "/signal-groups"): [{"signal_group_id": 1, "traffic_object_id": 1, "signal_group_kind_id": 1,
                                  "code": "S1", "name": "Север", "approach_id": 21},
                                 {"signal_group_id": 2, "traffic_object_id": 1, "signal_group_kind_id": 1,
                                  "code": "S2", "name": "Запад", "approach_id": None}],
    ("GET", "/signal-programs/5"): {"signal_program_id": 5, "traffic_object_id": 1, "name": "Основная",
                                    "is_fallback": False, "phases": PHASES},
    ("GET", "/networks/9"): {"road_network_id": 9, "name": "Город"},
    ("GET", "/complexes/2"): {"traffic_complex_id": 2, "road_network_id": 9, "name": "Центр", "description": None},
    ("GET", "/complexes"): [{"traffic_complex_id": 2, "road_network_id": 9, "name": "Центр", "description": None}],
    ("GET", "/object-states"): [{"traffic_object_id": 1, "control_state_id": 1, "changed_at": NOW,
                                  "changed_by": None, "control_state_code": "DECISION_SUPPORT"}],
    ("GET", "/object-links"): [],
    ("GET", "/decisions"): DECISIONS,
    ("GET", "/mode-admissions"): ADMISSIONS,
    ("GET", "/traffic-objects/1/safety-limit"): LIMIT,
    ("PUT", "/traffic-objects/1/safety-limit"): LIMIT,
    ("GET", "/traffic-objects/1/state-history"): [
        {"state_change_id": 1, "traffic_object_id": 1, "from_state_id": 1, "to_state_id": 1,
         "state_change_reason_id": 1, "app_user_id": None, "changed_at": NOW, "note": None,
         "from_state_code": "CLASSIC", "to_state_code": "DECISION_SUPPORT", "reason_code": "OPERATOR_REQUEST"}],
    ("GET", "/users"): [{"app_user_id": 2, "login": "op", "full_name": "Оператор", "roles": ["OPERATOR"],
                         "is_blocked": False, "created_at": NOW, "last_login_at": None}],
    ("GET", "/users/2/assignments"): [{"traffic_object_id": 1, "assigned_at": NOW}],
    ("POST", "/decisions/50/confirm"): DECISIONS[0],
    ("POST", "/mode-admissions"): ADMISSIONS[0],
    ("POST", "/mode-admissions/1/revoke"): ADMISSIONS[0],
    ("POST", "/control/manual-command/validate"): {"control_decision_id": None, "is_admissible": True,
                                                   "items": [{"validation_check": "TIMING", "passed": True,
                                                              "is_blocking": True, "details": None}]},
    ("POST", "/control/manual-command"): DECISIONS[0],
    ("POST", "/control/takeover"): {"traffic_object_id": 1},
}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        path = re.sub(r"^/api/v1", "", self.path.split("?")[0])
        LOG.append((self.command, path, body))
        if path == "/control/manual-command" and body and not body.get("confirm_warnings"):
            payload, status = {"detail": {"message": "Команда содержит предупреждения: подтвердите передачу",
                                          "report": {"is_admissible": True, "items": []}}}, 409
        elif path == "/control/manual-command" and body and body.get("note") == "bad":
            payload, status = {"detail": {"message": "Команда нарушает ограничения безопасности",
                                          "report": {"is_admissible": False, "items": [
                                              {"validation_check": "TIMING", "passed": False,
                                               "is_blocking": True, "details": "зелёный короче минимума"}]}}}, 422
        elif (self.command, path) == ("POST", "/decisions/50/reject"):
            payload, status = {"detail": "Решение уже обработано"}, 409
        elif (self.command, path) in ROUTES:
            payload, status = ROUTES[(self.command, path)], 200
        else:
            payload, status = {"detail": "нет маршрута"}, 404
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = do_PUT = do_PATCH = _handle

@pytest.fixture()
def remote(qapp):
    LOG.clear()
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    api = ApiClient(ConnectionSettings("127.0.0.1", httpd.server_address[1]), "tok")
    provider = RemoteDataProvider(api, None, user_name="Админ")
    yield provider
    provider.stop()
    qapp.processEvents()
    api.deleteLater()
    qapp.sendPostedEvents(None, 0)
    httpd.shutdown()
    httpd.server_close()

def test_helpers():
    assert short_name("Центральная ул. — Садовая ул.") == "Центр.–Садовая"
    assert parse_dt("2026-12-14T10:00:00Z") is not None and parse_dt("bad") is None

def test_snapshot_and_options(remote):
    snap = remote.snapshot()
    assert len(snap.objects) == 1 and snap.objects[0].control_state == "DECISION_SUPPORT"
    assert snap.objects[0].decision_status == "Ожидает подтверждения"
    assert snap.objects[0].queue_m is None and not snap.objects[0].data_ok
    assert remote.object_options()[0].short_name == "Центр.–Садовая"

def test_snapshot_uses_ws_data(remote):
    remote._on_snapshot({"traffic_object_id": 1, "observed_at": NOW, "current_phase_id": 12,
                         "lanes": [{"lane_id": 31, "observed_at": NOW, "queue_length_m": 40.0,
                                    "mean_wait_s": 12.0, "data_confidence": 0.9}]})
    row = remote.snapshot().objects[0]
    assert row.queue_m == 40.0 and row.data_ok
    detail = remote.object_detail(1)
    assert detail.current_phase_no == 2 and detail.measurements[0].queue_length_m == 40.0
    remote._on_event({"severity": "WARNING", "event_type_name": "Решение отклонено",
                      "traffic_object_id": 1, "occurred_at": NOW})
    snap = remote.snapshot()
    assert snap.unread_count == 1 and snap.notifications[0].severity == "warning"

def test_object_detail_mapping(remote):
    detail = remote.object_detail(1)
    assert detail.intersection_type_code == "CROSS" and detail.traffic_complex_name == "Центр"
    assert detail.approaches[0].lanes[0].movements[0].movement_type_code == "STRAIGHT"
    assert [p.phase_no for p in detail.signal_program.phases] == [1, 2]
    assert detail.decisions[0].decision_status_code == "AWAITING_CONFIRMATION"
    assert detail.safety_limit.min_data_confidence == 0.7

def test_actions(remote):
    assert remote.confirm_decision(50).ok
    result = remote.reject_decision(50, "причина")
    assert not result.ok and result.message == "Решение уже обработано"
    assert remote.take_over(1).ok

def test_manual_command_confirm_warnings(remote):
    phases = (dd.DecisionPhaseInput(1, 11, 30),)
    confirmed = dd.ManualCommandRequest(1, phases, confirm_warnings=True)
    assert remote.preview_manual(confirmed).is_admissible
    assert remote.send_manual(confirmed).ok
    bodies = [b for m, p, b in LOG if p.startswith("/control/manual-command")]
    assert bodies and all(b["confirm_warnings"] is True for b in bodies)
    assert any(p == "/control/manual-command/validate" for _m, p, _b in LOG)

def test_manual_command_409_and_422_messages(remote):
    phases = (dd.DecisionPhaseInput(1, 11, 30),)
    warn = remote.send_manual(dd.ManualCommandRequest(1, phases))
    assert not warn.ok and warn.message.startswith("Команда содержит предупреждения")
    bad = remote.send_manual(dd.ManualCommandRequest(1, phases, confirm_warnings=True, note="bad"))
    assert not bad.ok and bad.message == "Команда нарушает ограничения безопасности"

def test_users_admissions_safety(remote):
    users = remote.list_users()
    assert users[0].object_ids == (1,) and users[0].roles == ("OPERATOR",)
    rows = remote.list_admissions()
    assert rows[0].is_active and rows[0].run_id == 4
    assert remote.revoke_admission(1).ok
    limits = remote.list_safety_limits()
    assert limits[0].program_cycle_s == 30 + 3 + 2 + 25 + 3 + 2
    update = dd.SafetyUpdate(100, 40, 120, 10, 0.7)
    assert remote.update_safety_limit(1, update).ok
    assert remote.list_parameter_changes()[0].parameter_name.startswith("Предельное время")

def test_state_history_and_network_rows(remote):
    changes = remote.list_state_changes(dd.EventFilter())
    assert changes[0].user_name == "Система" and changes[0].to_state_code == "DECISION_SUPPORT"
    row = remote.list_network_objects()[0]
    assert row.controller_kind_code == "FIELD" and row.sources[0].kind_code == "SUMO"
    assert remote.complex_names() == ("Центр",)

def test_server_down_does_not_raise(qapp):
    provider = RemoteDataProvider(ApiClient(ConnectionSettings("127.0.0.1", 1), "t"))
    assert provider.snapshot().objects == ()
    assert provider.object_detail(1) is None
    assert provider.object_options() == ()
    assert not provider.is_online
    assert not provider.confirm_decision(1).ok

def test_fallback_to_demo_methods(remote):
    assert len(remote.list_scenarios()) == 3