from __future__ import annotations

import time
from collections import deque
from datetime import datetime
from typing import Any

import src.client.services.demo_data as dd
from src.client.services.api_client import ApiClient, ApiError
from src.client.services.demo_data import ActionResult
from src.client.services.research_data import ResearchMockProvider
from src.client.services.ws_client import STATE_CONNECTED, WsClient

TTL_HOT = 3.0
TTL_WARM = 15.0
TTL_COLD = 120.0

QUEUE_FULL_M = 100.0
HISTORY_POINTS = 12
NOTIFICATIONS_MAX = 50
SEVERITY_UI = {"INFO": "info", "WARNING": "warning", "CRITICAL": "critical"}

DECISION_LABELS = {
    "CREATED": "Сформировано",
    "REJECTED_BY_VALIDATION": "Отклонено проверкой",
    "AWAITING_CONFIRMATION": "Ожидает подтверждения",
    "CONFIRMED": "Подтверждено оператором",
    "REJECTED_BY_OPERATOR": "Отклонено оператором",
    "CANCELLED": "Отменено",
    "SENT": "Передано контроллеру",
}
NO_DECISION = "—"
MANUAL_TEXT = "Ручное управление"

SAFETY_TITLES = (
    ("max_wait_s", "Предельное время ожидания, с"),
    ("min_cycle_s", "Минимальный цикл, с"),
    ("max_cycle_s", "Максимальный цикл, с"),
    ("max_observation_age_s", "Предельный возраст наблюдения, с"),
    ("min_data_confidence", "Порог достоверности данных"),
)

# helpers
def short_name(name: str) -> str:
    parts = [p.strip() for p in name.split("—")]
    result = []
    for part in parts:
        word = part.split(" ")[0] if part else part
        result.append(word if len(word) <= 8 else word[:5] + ".")
    return "–".join(result) if len(result) > 1 else (name if len(name) <= 20 else name[:19] + "…")

def parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment

def _dt(value: Any) -> datetime:
    return parse_dt(value) or datetime.now().replace(microsecond=0)

def map_phase(raw: dict, program_id: int = 0) -> dd.PhaseRead:
    return dd.PhaseRead(
        phase_id=raw["phase_id"], phase_no=raw["phase_no"], name=raw.get("name"),
        min_green_s=raw["min_green_s"], default_green_s=raw["default_green_s"],
        max_green_s=raw["max_green_s"], yellow_s=raw["yellow_s"], all_red_s=raw["all_red_s"],
        signal_group_ids=tuple(raw.get("signal_group_ids", ())),
        signal_program_id=raw.get("signal_program_id", program_id),
    )

def map_decision(raw: dict) -> dd.ControlDecisionRead:
    return dd.ControlDecisionRead(
        control_decision_id=raw["control_decision_id"],
        traffic_object_id=raw["traffic_object_id"],
        observed_at=parse_dt(raw.get("observed_at")),
        created_at=_dt(raw.get("created_at")),
        control_method_code=raw.get("control_method_code") or "",
        arbitration_rule_code=raw.get("arbitration_rule_code") or "",
        decision_status_code=raw.get("decision_status_code") or "",
        offset_s=raw.get("offset_s"),
        decided_by=raw.get("decided_by"),
        decided_at=parse_dt(raw.get("decided_at")),
        reject_reason=raw.get("reject_reason"),
        phases=tuple(
            dd.DecisionPhaseRead(p["sequence_no"], p["phase_id"], p["green_s"], p.get("control_decision_id", 0))
            for p in raw.get("phases", ())
        ),
        validations=tuple(
            dd.DecisionValidationRead(
                v.get("validation_check_code") or "", v["passed"], v["is_blocking"],
                v.get("details"), v.get("control_decision_id", 0),
            )
            for v in raw.get("validations", ())
        ),
    )

def map_report(raw: dict | None) -> dd.ValidationReport:
    raw = raw or {}
    return dd.ValidationReport(
        items=tuple(
            dd.ValidationItem(i["validation_check"], i["passed"], i.get("is_blocking", True), i.get("details"))
            for i in raw.get("items", ())
        ),
        control_decision_id=raw.get("control_decision_id"),
    )

def map_measurement(raw: dict) -> dd.LaneMeasurementRead:
    return dd.LaneMeasurementRead(
        lane_id=raw["lane_id"], observed_at=_dt(raw.get("observed_at")),
        vehicle_count=raw.get("vehicle_count", 0), queued_vehicles=raw.get("queued_vehicles", 0),
        queue_length_m=float(raw.get("queue_length_m", 0.0)), mean_speed_kmh=raw.get("mean_speed_kmh"),
        mean_wait_s=float(raw.get("mean_wait_s", 0.0)), is_congested=bool(raw.get("is_congested", False)),
        data_confidence=float(raw.get("data_confidence", 0.0)), density_veh_km=raw.get("density_veh_km"),
    )


class RemoteDataProvider(ResearchMockProvider):

    def __init__(self, api: ApiClient, ws: WsClient | None = None, user_name: str = "",
                 seed: int | None = None, clock=None) -> None:
        super().__init__(seed=seed, clock=clock)
        self._api = api
        self._ws = ws
        self._user_name = user_name or "Пользователь"
        self._cache: dict[Any, tuple[float, Any]] = {}
        self._loading: set[Any] = set()
        self._ref_maps: dict[str, dict[int, str]] | None = None
        self._snap: dict[int, dict] = {}
        self._notes: deque[dd.NotificationRow] = deque(maxlen=NOTIFICATIONS_MAX)
        self._wait_hist: deque[tuple[datetime, dict[int, list[float]]]] = deque(maxlen=HISTORY_POINTS)
        self._queue_hist: dict[int, deque[tuple[datetime, dict[int, float]]]] = {}
        self._remote_changes: list[dd.ParameterChangeRow] = []
        self.last_error: str | None = None
        if ws is not None:
            self._attach_ws(ws)

    # lifecycle
    @property
    def is_online(self) -> bool:
        return self.last_error is None

    def start(self) -> None:
        if self._ws is not None:
            self._ws.start()

    def stop(self) -> None:
        if self._ws is not None:
            self._ws.stop()
        self._api.abort_all()

    def _attach_ws(self, ws: WsClient) -> None:
        ws.state_changed_signal.connect(lambda s: s == STATE_CONNECTED and ws.subscribe(None))
        ws.snapshot.connect(self._on_snapshot)
        ws.event_received.connect(self._on_event)
        ws.decision_proposed.connect(lambda _p: self._stale("decisions"))
        ws.decision_updated.connect(lambda _p: self._stale("decisions"))
        ws.state_changed.connect(lambda _p: self._stale("states"))
        ws.command_result.connect(lambda _p: self._stale("decisions"))

    # cache
    def _note_ok(self) -> None:
        self.last_error = None

    def _note_error(self, error: ApiError) -> None:
        self.last_error = error.message

    def _fetch(self, key: Any, path: str, query: dict | None = None, ttl: float = TTL_WARM) -> Any:
        now = time.monotonic()
        entry = self._cache.get(key)
        if entry is None:
            try:
                value = self._api.call("GET", path, query=query)
            except ApiError as error:
                self._note_error(error)
                raise
            self._note_ok()
            self._cache[key] = (now, value)
            return value
        stamp, value = entry
        if now - stamp > ttl and key not in self._loading:
            self._loading.add(key)

            def done(data: Any) -> None:
                self._loading.discard(key)
                self._cache[key] = (time.monotonic(), data)
                self._note_ok()

            def failed(error: ApiError) -> None:
                self._loading.discard(key)
                self._cache[key] = (time.monotonic(), value)  # повторная попытка через ttl
                self._note_error(error)

            self._api.send("GET", path, query=query, on_success=done, on_error=failed)
        return value

    def _safe_fetch(self, key: Any, path: str, query: dict | None = None,
                    ttl: float = TTL_WARM, default: Any = None) -> Any:
        try:
            return self._fetch(key, path, query, ttl)
        except ApiError:
            return default

    def _stale(self, prefix: str) -> None:
        for key, (_stamp, value) in list(self._cache.items()):
            if key == prefix or (isinstance(key, tuple) and key[0] == prefix):
                self._cache[key] = (0.0, value)

    def _drop(self, *prefixes: str) -> None:
        for key in list(self._cache):
            name = key[0] if isinstance(key, tuple) else key
            if name in prefixes:
                del self._cache[key]

    def _reference(self) -> dict[str, dict[int, str]]:
        if self._ref_maps is None:
            raw = self._api.call("GET", "/reference")
            fields = {
                "lane_types": "lane_type_id", "movement_types": "movement_type_id",
                "signal_group_kinds": "signal_group_kind_id", "intersection_types": "intersection_type_id",
                "device_kinds": "device_kind_id", "control_states": "control_state_id",
            }
            self._ref_maps = {
                name: {row[id_field]: row["code"] for row in raw.get(name, ())}
                for name, id_field in fields.items()
            }
        return self._ref_maps

    def _ref(self, group: str, item_id: Any) -> str:
        try:
            return self._reference().get(group, {}).get(item_id, "")
        except ApiError:
            return ""

    # WS events
    def _on_snapshot(self, payload: dict) -> None:
        object_id = payload.get("traffic_object_id")
        if not isinstance(object_id, int):
            return
        self._snap[object_id] = payload
        moment = _dt(payload.get("observed_at"))
        bucket = moment.replace(second=0, microsecond=0)
        lanes = payload.get("lanes", ())
        waits = [float(lane.get("mean_wait_s", 0.0)) for lane in lanes]
        if waits:
            if not self._wait_hist or self._wait_hist[-1][0] != bucket:
                self._wait_hist.append((bucket, {}))
            self._wait_hist[-1][1].setdefault(object_id, []).extend(waits)
        lane_to_approach = self._lane_approaches(object_id)
        queues: dict[int, float] = {}
        for lane in lanes:
            approach = lane_to_approach.get(lane.get("lane_id"))
            if approach is not None:
                queues[approach] = max(queues.get(approach, 0.0), float(lane.get("queue_length_m", 0.0)))
        if queues:
            history = self._queue_hist.setdefault(object_id, deque(maxlen=HISTORY_POINTS))
            history.append((moment, queues))

    def _lane_approaches(self, object_id: int) -> dict[int, int]:
        entry = self._cache.get(("static", object_id))
        if entry is None:
            return {}
        result: dict[int, int] = {}
        for approach in entry[1]["intersection"].get("approaches", ()):
            for lane in approach.get("lanes", ()):
                result[lane["lane_id"]] = approach["approach_id"]
        return result

    def _on_event(self, payload: dict) -> None:
        severity = SEVERITY_UI.get(str(payload.get("severity") or "INFO").upper(), "info")
        object_id = payload.get("traffic_object_id")
        names = {o["traffic_object_id"]: o["name"] for o in self._safe_fetch("objects", "/traffic-objects", default=[])}
        self._notes.appendleft(dd.NotificationRow(
            occurred_at=_dt(payload.get("occurred_at")), severity=severity,
            event=payload.get("event_type_name") or payload.get("details") or "Событие",
            object_name=names.get(object_id, "—"), is_read=False,
        ))
        self._stale("states")

    # objects, overview
    def _objects(self) -> list[dict]:
        return self._fetch("objects", "/traffic-objects", ttl=TTL_COLD)

    def _states(self) -> dict[int, dict]:
        rows = self._fetch("states", "/object-states", ttl=TTL_HOT)
        return {row["traffic_object_id"]: row for row in rows}

    def _latest_decisions(self) -> dict[int, dict]:
        rows = self._safe_fetch("decisions", "/decisions", {"limit": 200}, TTL_HOT, default=[])
        latest: dict[int, dict] = {}
        for row in rows:
            current = latest.get(row["traffic_object_id"])
            if current is None or row["control_decision_id"] > current["control_decision_id"]:
                latest[row["traffic_object_id"]] = row
        return latest

    def object_options(self) -> tuple[dd.ObjectOption, ...]:
        try:
            return tuple(dd.ObjectOption(o["traffic_object_id"], o["name"], short_name(o["name"]))
                         for o in self._objects())
        except ApiError:
            return ()

    def snapshot(self) -> dd.OverviewSnapshot:
        now = datetime.now().replace(microsecond=0)
        try:
            objects = self._objects()
            states = self._states()
        except ApiError:
            return dd.OverviewSnapshot(now, (), dd.NetworkSnapshot((), ()), tuple(self._notes), (), (), 0)
        decisions = self._latest_decisions()
        positions = self._positions(objects)

        rows: list[dd.ObjectRow] = []
        nodes: list[dd.NetworkNode] = []
        loads: dict[int, int] = {}
        for obj in objects:
            oid = obj["traffic_object_id"]
            state = (states.get(oid) or {}).get("control_state_code") or "CLASSIC"
            lanes = (self._snap.get(oid) or {}).get("lanes", ())
            queue = max((float(lane.get("queue_length_m", 0.0)) for lane in lanes), default=None)
            data_ok = bool(lanes) and all(float(lane.get("data_confidence", 0.0)) >= 0.5 for lane in lanes)
            decision = decisions.get(oid)
            if state == "MANUAL":
                text = MANUAL_TEXT
            else:
                text = DECISION_LABELS.get((decision or {}).get("decision_status_code", ""), NO_DECISION)
            name, short = obj["name"], short_name(obj["name"])
            rows.append(dd.ObjectRow(oid, name, short, state, data_ok, queue, text))
            load = 5 if queue is None else int(max(5, min(98, round(queue * 100 / QUEUE_FULL_M))))
            loads[oid] = load
            x, y = positions.get(oid, (0.5, 0.5))
            nodes.append(dd.NetworkNode(oid, short, x, y, load))

        links = []
        for link in self._safe_fetch("links", "/object-links", ttl=TTL_COLD, default=[]):
            a, b = link["from_object_id"], link["to_object_id"]
            if a in loads and b in loads:
                links.append(dd.NetworkLink(a, b, int((loads[a] + loads[b]) / 2)))

        labels, series = self._wait_series(objects)
        notes = tuple(self._notes)
        return dd.OverviewSnapshot(
            updated_at=now, objects=tuple(rows), network=dd.NetworkSnapshot(tuple(nodes), tuple(links)),
            notifications=notes, wait_labels=labels, wait_series=series,
            unread_count=sum(1 for n in notes if not n.is_read),
        )

    def _positions(self, objects: list[dict]) -> dict[int, tuple[float, float]]:
        intersections = {
            i["intersection_id"]: i
            for i in self._safe_fetch("intersections", "/intersections", ttl=TTL_COLD, default=[])
        }
        points = {}
        for obj in objects:
            inter = intersections.get(obj["intersection_id"]) or {}
            if inter.get("latitude") is not None and inter.get("longitude") is not None:
                points[obj["traffic_object_id"]] = (float(inter["longitude"]), -float(inter["latitude"]))
        if len(points) == len(objects) and points:
            xs = [p[0] for p in points.values()]
            ys = [p[1] for p in points.values()]
            span_x = (max(xs) - min(xs)) or 1.0
            span_y = (max(ys) - min(ys)) or 1.0
            return {oid: (0.1 + 0.8 * (x - min(xs)) / span_x, 0.1 + 0.8 * (y - min(ys)) / span_y)
                    for oid, (x, y) in points.items()}
        columns = 3
        count = len(objects)
        rows_count = max(1, -(-count // columns))
        return {
            obj["traffic_object_id"]: (
                0.1 + 0.8 * ((i % columns) / max(1, min(columns, count) - 1)),
                0.1 + 0.8 * ((i // columns) / max(1, rows_count - 1)),
            )
            for i, obj in enumerate(objects)
        }

    def _wait_series(self, objects: list[dict]) -> tuple[tuple[str, ...], tuple[dd.WaitSeries, ...]]:
        if len(self._wait_hist) < 2:
            return (), ()
        labels = tuple(bucket.strftime("%H:%M") for bucket, _ in self._wait_hist)
        series = []
        for obj in objects:
            oid = obj["traffic_object_id"]
            values: list[float] = []
            last = None
            for _bucket, data in self._wait_hist:
                waits = data.get(oid)
                if waits:
                    last = round(sum(waits) / len(waits), 1)
                values.append(last if last is not None else 0.0)
            if last is not None:
                series.append(dd.WaitSeries(short_name(obj["name"]), tuple(values)))
        return labels, tuple(series)

    # object detail
    def _static(self, object_id: int) -> dict | None:
        key = ("static", object_id)
        entry = self._cache.get(key)
        if entry is not None and time.monotonic() - entry[0] < TTL_COLD:
            return entry[1]
        try:
            obj = self._api.get_traffic_object(object_id)
            intersection = self._api.get(f"/intersections/{obj['intersection_id']}")
            groups = [g for g in self._api.get("/signal-groups", traffic_object_id=object_id)
                      if g.get("traffic_object_id", object_id) == object_id]
            programs = obj.get("signal_programs") or []
            chosen = next((p for p in programs if not p.get("is_fallback")), programs[0] if programs else None)
            program = self._api.get(f"/signal-programs/{chosen['signal_program_id']}") if chosen else None
            network = self._api.get(f"/networks/{intersection['road_network_id']}")
            complex_name = None
            if obj.get("traffic_complex_id") is not None:
                complex_name = self._api.get(f"/complexes/{obj['traffic_complex_id']}").get("name")
        except (ApiError, KeyError) as error:
            if isinstance(error, ApiError):
                self._note_error(error)
            return entry[1] if entry is not None else None
        self._note_ok()
        value = {"object": obj, "intersection": intersection, "groups": groups, "program": program,
                 "network": network, "complex_name": complex_name}
        self._cache[key] = (time.monotonic(), value)
        return value

    def object_detail(self, object_id: int) -> dd.TrafficObjectDetail | None:
        static = self._static(object_id)
        if static is None:
            return None
        try:
            ref = self._reference()
            states = self._states()
        except ApiError:
            return None
        decisions = self._safe_fetch(
            ("decisions", object_id), "/decisions", {"traffic_object_id": object_id, "limit": 20},
            TTL_HOT, default=[],
        )
        obj, inter, program = static["object"], static["intersection"], static["program"]
        state = states.get(object_id) or {}
        snapshot = self._snap.get(object_id) or {}

        approaches = tuple(
            dd.ApproachRead(
                approach_id=a["approach_id"], approach_no=a["approach_no"], street_name=a.get("street_name"),
                heading_deg=a.get("heading_deg") or 0, monitored_length_m=a["monitored_length_m"],
                speed_limit_kmh=a["speed_limit_kmh"],
                lanes=tuple(
                    dd.LaneRead(
                        lane_id=ln["lane_id"], lane_no=ln["lane_no"],
                        lane_type_code=ref["lane_types"].get(ln["lane_type_id"], ""),
                        movements=tuple(
                            dd.LaneMovementRead(ref["movement_types"].get(m["movement_type_id"], ""),
                                                m["signal_group_id"])
                            for m in ln.get("movements", ())
                        ),
                    )
                    for ln in a.get("lanes", ())
                ),
            )
            for a in inter.get("approaches", ())
        )
        groups = tuple(
            dd.SignalGroupRead(g["signal_group_id"], g["code"], g.get("name"),
                               ref["signal_group_kinds"].get(g["signal_group_kind_id"], ""), g.get("approach_id"))
            for g in static["groups"]
        )
        phases = tuple(map_phase(p, program["signal_program_id"]) for p in (program or {}).get("phases", ()))
        signal_program = dd.SignalProgramRead(
            (program or {}).get("signal_program_id", 0), (program or {}).get("name", "Программа не задана"),
            bool((program or {}).get("is_fallback", False)), phases,
        )
        current = next((p for p in phases if p.phase_id == snapshot.get("current_phase_id")),
                       phases[0] if phases else None)
        green_groups = set(current.signal_group_ids) if current else set()
        states = tuple(
            dd.SignalStateRead(g.signal_group_id, "GREEN" if g.signal_group_id in green_groups else "RED")
            for g in groups
        )
        limit_raw = obj.get("safety_limit")
        if limit_raw:
            limit = dd.SafetyLimitRead(limit_raw["max_wait_s"], limit_raw["min_cycle_s"], limit_raw["max_cycle_s"],
                                       limit_raw["max_observation_age_s"], limit_raw["min_data_confidence"],
                                       object_id)
        else:
            limit = dd.SafetyLimitRead(*dd._SAFETY_DEFAULT, object_id)

        by_approach = {a.approach_id: a.street_name or f"Подход {a.approach_no}" for a in approaches}
        history = list(self._queue_hist.get(object_id, ()))
        queue_labels: tuple[str, ...] = ()
        queue_series: tuple[dd.WaitSeries, ...] = ()
        if len(history) >= 2:
            queue_labels = tuple(moment.strftime("%H:%M:%S") for moment, _ in history)
            queue_series = tuple(
                dd.WaitSeries(name, tuple(round(values.get(aid, 0.0), 1) for _m, values in history))
                for aid, name in by_approach.items()
            )
        changed = _dt(state.get("changed_at"))
        return dd.TrafficObjectDetail(
            traffic_object_id=object_id, name=obj["name"], intersection_name=inter.get("name", ""),
            intersection_type_code=ref["intersection_types"].get(inter.get("intersection_type_id"), ""),
            road_network_name=static["network"].get("name", ""), traffic_complex_name=static["complex_name"],
            is_controllable=obj["is_controllable"],
            control_state_code=state.get("control_state_code") or "CLASSIC", state_changed_at=changed,
            approaches=approaches, signal_groups=groups, signal_program=signal_program, safety_limit=limit,
            current_phase_no=current.phase_no if current else 0, current_interval="GREEN",
            interval_elapsed_s=0.0, cycle_position_s=0.0, signal_states=states,
            measurements=tuple(map_measurement(m) for m in snapshot.get("lanes", ())),
            queue_history_labels=queue_labels, queue_history=queue_series,
            decisions=tuple(sorted((map_decision(d) for d in decisions),
                                   key=lambda d: d.control_decision_id, reverse=True)),
            updated_at=datetime.now().replace(microsecond=0),
            intersection_id=obj["intersection_id"], traffic_complex_id=obj.get("traffic_complex_id"),
        )

    # control actions
    def _act(self, call, ok_text: str, *drop: str) -> ActionResult:
        try:
            call()
        except ApiError as error:
            self._note_error(error)
            return ActionResult(False, error.message)
        self._note_ok()
        self._drop(*drop)
        return ActionResult(True, ok_text)

    def confirm_decision(self, decision_id: int, note: str | None = None) -> ActionResult:
        return self._act(lambda: self._api.confirm_decision(decision_id, note),
                         "Решение подтверждено и передано контроллеру.", "decisions", "states")

    def reject_decision(self, decision_id: int, reason: str) -> ActionResult:
        return self._act(lambda: self._api.reject_decision(decision_id, reason),
                         "Решение отклонено.", "decisions")

    def take_over(self, object_id: int, note: str | None = None) -> ActionResult:
        return self._act(lambda: self._api.takeover(object_id, note),
                         "Ручное управление включено.", "states", "decisions")

    def release_manual(self, object_id: int, note: str | None = None) -> ActionResult:
        return self._act(lambda: self._api.release(object_id, note),
                         "Ручное управление отключено.", "states", "decisions")

    @staticmethod
    def _manual_payload(request: dd.ManualCommandRequest) -> dict[str, Any]:
        return request.to_payload()

    def preview_manual(self, request: dd.ManualCommandRequest) -> dd.ValidationReport:
        try:
            return map_report(self._api.validate_manual_command(self._manual_payload(request)))
        except ApiError as error:
            self._note_error(error)
            if error.report is not None:
                return map_report(error.report)
            return dd.ValidationReport(items=(dd.ValidationItem("APPLICABILITY", False, True, error.message),))

    def send_manual(self, request: dd.ManualCommandRequest) -> ActionResult:
        return self._act(
            lambda: self._api.manual_command(self._manual_payload(request)),
            "Команда передана контроллеру.",
            "decisions",
        )

    # users
    def _users_bundle(self) -> list[dict]:
        key = "users"
        entry = self._cache.get(key)
        if entry is not None and time.monotonic() - entry[0] < TTL_HOT * 2:
            return entry[1]
        try:
            users = self._api.list_users()
            for user in users:
                ids: list[int] = []
                if "OPERATOR" in user.get("roles", ()):
                    try:
                        ids = [a["traffic_object_id"] for a in self._api.get_assignments(user["app_user_id"])]
                    except ApiError:
                        ids = []
                user["_object_ids"] = ids
        except ApiError as error:
            self._note_error(error)
            if entry is not None:
                return entry[1]
            raise
        self._note_ok()
        self._cache[key] = (time.monotonic(), users)
        return users

    def list_users(self) -> tuple[dd.UserRow, ...]:
        return tuple(
            dd.UserRow(
                app_user_id=u["app_user_id"], login=u["login"], full_name=u["full_name"],
                roles=tuple(u.get("roles", ())), is_blocked=bool(u.get("is_blocked")),
                last_login_at=parse_dt(u.get("last_login_at")), object_ids=tuple(u.get("_object_ids", ())),
            )
            for u in self._users_bundle()
        )

    def create_user(self, request: dd.UserCreateRequest) -> ActionResult:
        def run() -> None:
            created = self._api.create_user({
                "login": request.login, "password": request.password,
                "full_name": request.full_name, "roles": list(request.roles),
            })
            if request.object_ids and "OPERATOR" in request.roles:
                self._api.put_assignments(created["app_user_id"], list(request.object_ids))

        return self._act(run, "Пользователь создан.", "users")

    def update_user(self, app_user_id: int, request: dd.UserUpdateRequest) -> ActionResult:
        body: dict[str, Any] = {}
        if request.full_name is not None:
            body["full_name"] = request.full_name
        if request.is_blocked is not None:
            body["is_blocked"] = request.is_blocked
        if request.roles is not None:
            body["roles"] = list(request.roles)
        if request.password:
            body["password"] = request.password

        def run() -> None:
            if body:
                self._api.update_user(app_user_id, body)
            if request.object_ids is not None:
                self._api.put_assignments(app_user_id, list(request.object_ids))

        return self._act(run, "Изменения сохранены.", "users")

    # admissions and modes
    def _admissions_raw(self) -> list[dict]:
        return self._safe_fetch("admissions", "/mode-admissions", {"limit": 200}, TTL_HOT, default=[])

    def list_admissions(self) -> tuple[dd.AdmissionRow, ...]:
        try:
            objects = self._objects()
            states = self._states()
        except ApiError:
            return ()
        demo_runs = {row.object_id: row for row in super().list_admissions()}  # основание: запуск оценки
        latest: dict[int, dict] = {}
        for adm in self._admissions_raw():
            current = latest.get(adm["traffic_object_id"])
            if current is None or adm["mode_admission_id"] > current["mode_admission_id"]:
                latest[adm["traffic_object_id"]] = adm
        names = {u["app_user_id"]: u["full_name"] for u in self._cache.get("users", (0, []))[1]}
        rows = []
        for obj in objects:
            oid = obj["traffic_object_id"]
            adm = latest.get(oid)
            demo = demo_runs.get(oid)
            rows.append(dd.AdmissionRow(
                object_id=oid, name=obj["name"], short_name=short_name(obj["name"]),
                control_state=(states.get(oid) or {}).get("control_state_code") or "CLASSIC",
                is_covered=bool(obj["is_controllable"]),
                run_id=adm["basis_run_id"] if adm else (demo.run_id if demo else None),
                run_finished_at=demo.run_finished_at if demo else None,
                admitted_at=parse_dt(adm["admitted_at"]) if adm else None,
                admitted_by_name=(names.get(adm["admitted_by"]) or f"Пользователь № {adm['admitted_by']}")
                if adm else None,
                revoked_at=parse_dt(adm.get("revoked_at")) if adm else None,
            ))
        return tuple(rows)

    def admit_object(self, object_id: int) -> ActionResult:
        row = next((r for r in self.list_admissions() if r.object_id == object_id), None)
        if row is None:
            return ActionResult(False, "Объект не найден.")
        if row.run_id is None:
            return ActionResult(False, "Нет завершённого запуска оценки в SUMO для этого объекта.")
        return self._act(lambda: self._api.create_mode_admission(object_id, row.run_id),
                         "Объект допущен к автоматизированному режиму.", "admissions", "states")

    def revoke_admission(self, object_id: int) -> ActionResult:
        active = [a for a in self._admissions_raw()
                  if a["traffic_object_id"] == object_id and a.get("revoked_at") is None]
        if not active:
            return ActionResult(False, "Действующего допуска нет.")
        admission_id = max(a["mode_admission_id"] for a in active)
        return self._act(lambda: self._api.revoke_mode_admission(admission_id),
                         "Допуск отозван.", "admissions", "states")

    def set_decision_support(self, object_id: int) -> ActionResult:
        return self._act(lambda: self._api.set_control_mode(object_id, "DECISION_SUPPORT"),
                         "Объект переведён в режим поддержки решений.", "states")

    def list_state_changes(self, event_filter: dd.EventFilter) -> tuple[dd.StateChangeRow, ...]:
        try:
            objects = self._objects()
        except ApiError:
            return ()
        names = {u["app_user_id"]: u["full_name"] for u in self._cache.get("users", (0, []))[1]}
        rows: list[dd.StateChangeRow] = []
        for obj in objects:
            oid = obj["traffic_object_id"]
            if event_filter.traffic_object_id not in (None, oid):
                continue
            for item in self._safe_fetch(("history", oid), f"/traffic-objects/{oid}/state-history",
                                         {"limit": 50}, TTL_WARM, default=[]):
                moment = _dt(item.get("changed_at"))
                if event_filter.date_from and moment < event_filter.date_from:
                    continue
                if event_filter.date_to and moment > event_filter.date_to:
                    continue
                user_id = item.get("app_user_id")
                user = "Система" if user_id is None else names.get(user_id, f"Пользователь № {user_id}")
                rows.append(dd.StateChangeRow(
                    item["state_change_id"], moment, oid, obj["name"], item.get("from_state_code") or "",
                    item.get("to_state_code") or "", item.get("reason_code") or "", user, item.get("note"),
                ))
        rows.sort(key=lambda r: r.changed_at, reverse=True)
        return tuple(rows[: event_filter.limit])

    # network config
    def _object_raw(self, object_id: int) -> dict:
        return self._fetch(("object", object_id), f"/traffic-objects/{object_id}", ttl=TTL_WARM)

    def complex_names(self) -> tuple[str, ...]:
        return tuple(c["name"] for c in self._safe_fetch("complexes", "/complexes", ttl=TTL_COLD, default=[]))

    def list_network_objects(self) -> tuple[dd.NetworkObjectRow, ...]:
        try:
            objects = self._objects()
        except ApiError:
            return ()
        complexes = {c["traffic_complex_id"]: c["name"]
                     for c in self._safe_fetch("complexes", "/complexes", ttl=TTL_COLD, default=[])}
        rows = []
        for obj in objects:
            oid = obj["traffic_object_id"]
            try:
                detail = self._object_raw(oid)
            except ApiError:
                detail = obj
            controller = detail.get("road_controller") or {}
            sources = tuple(
                dd.SourceRow(s["name"], self._ref("device_kinds", s["device_kind_id"]), bool(s["is_active"]))
                for s in detail.get("observation_sources", ())
            )
            rows.append(dd.NetworkObjectRow(
                object_id=oid, name=obj["name"], short_name=short_name(obj["name"]),
                complex_name=complexes.get(obj.get("traffic_complex_id")),
                is_controllable=bool(obj["is_controllable"]),
                controller_kind_code=self._ref("device_kinds", controller.get("device_kind_id")),
                controller_endpoint=controller.get("endpoint") or "",
                command_ttl_s=int(controller.get("command_ttl_s") or 0), sources=sources,
            ))
        return tuple(rows)

    def update_network_object(self, object_id: int, update: dd.NetworkObjectUpdate) -> ActionResult:
        def run() -> None:
            detail = self._api.get_traffic_object(object_id)
            body: dict[str, Any] = {"name": update.name.strip(), "is_controllable": update.is_controllable}
            if update.complex_name is not None:
                complexes = {c["name"]: c["traffic_complex_id"] for c in self._api.get("/complexes")}
                if update.complex_name not in complexes:
                    raise ApiError(404, "Светофорный комплекс не найден.")
                body["traffic_complex_id"] = complexes[update.complex_name]
            controller = detail.get("road_controller")
            if controller:
                self._api.update_road_controller(controller["road_controller_id"], {
                    "endpoint": update.controller_endpoint.strip() or None,
                    "command_ttl_s": update.command_ttl_s,
                })
            for source in detail.get("observation_sources", ()):
                active = source["name"] in update.active_sources
                if active != bool(source["is_active"]):
                    self._api.update_observation_source(source["observation_source_id"], {"is_active": active})
            self._api.patch(f"/traffic-objects/{object_id}", body)

        return self._act(run, "Конфигурация объекта сохранена.", "objects", "object", "static", "complexes")

    # safety
    def _program_cycle_remote(self, object_id: int) -> int:
        static = self._static(object_id)
        program = (static or {}).get("program") or {}
        return sum(p["default_green_s"] + p["yellow_s"] + p["all_red_s"] for p in program.get("phases", ()))

    def list_safety_limits(self) -> tuple[dd.SafetyRow, ...]:
        try:
            objects = self._objects()
        except ApiError:
            return ()
        rows = []
        for obj in objects:
            oid = obj["traffic_object_id"]
            limit = self._safe_fetch(("limit", oid), f"/traffic-objects/{oid}/safety-limit", ttl=TTL_WARM)
            if limit is None:
                continue
            rows.append(dd.SafetyRow(
                object_id=oid, name=obj["name"], short_name=short_name(obj["name"]),
                max_wait_s=limit["max_wait_s"], min_cycle_s=limit["min_cycle_s"],
                max_cycle_s=limit["max_cycle_s"], max_observation_age_s=limit["max_observation_age_s"],
                min_data_confidence=limit["min_data_confidence"],
                program_cycle_s=self._program_cycle_remote(oid),
            ))
        return tuple(rows)

    def update_safety_limit(self, object_id: int, update: dd.SafetyUpdate) -> ActionResult:
        old = next((r for r in self.list_safety_limits() if r.object_id == object_id), None)
        result = self._act(
            lambda: self._api.put_safety_limit(object_id, {
                "max_wait_s": update.max_wait_s, "min_cycle_s": update.min_cycle_s,
                "max_cycle_s": update.max_cycle_s, "max_observation_age_s": update.max_observation_age_s,
                "min_data_confidence": update.min_data_confidence,
            }),
            "Ограничения безопасности сохранены, изменение записано в журнал.", "limit", "object", "static",
        )
        if result.ok and old is not None:
            name = old.short_name
            for field_name, title in SAFETY_TITLES:
                before, after = getattr(old, field_name), getattr(update, field_name)
                if before != after:
                    self._remote_changes.insert(0, dd.ParameterChangeRow(
                        len(self._remote_changes) + 1, datetime.now().replace(microsecond=0), object_id, name,
                        title, str(before), str(after), self._user_name,
                    ))
        return result

    def list_parameter_changes(self) -> tuple[dd.ParameterChangeRow, ...]:
        return tuple(self._remote_changes)