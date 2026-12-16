from __future__ import annotations

import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from src.client.services.demo_data import (
    _ADMIN_NAME,
    _OBJECT_BY_ID,
    ActionResult,
    DataProvider,
    MockDataProvider,
    NetworkObjectUpdate,
    SafetyUpdate,
    UserCreateRequest,
    UserUpdateRequest,
    WaitSeries,
)

RUN_TRAINING = "TRAINING"
RUN_EVALUATION = "EVALUATION"
RUN_KINDS = {RUN_TRAINING: "Обучение", RUN_EVALUATION: "Оценка"}
RUN_QUEUED, RUN_RUNNING, RUN_COMPLETED, RUN_FAILED, RUN_CANCELLED = (
    "QUEUED", "RUNNING", "COMPLETED", "FAILED", "CANCELLED",
)
RUN_STATUSES = {
    RUN_QUEUED: ("В очереди", "neutral"),
    RUN_RUNNING: ("Выполняется", "info"),
    RUN_COMPLETED: ("Завершён", "ok"),
    RUN_FAILED: ("Ошибка", "error"),
    RUN_CANCELLED: ("Отменён", "warning"),
}
METHODS = ("CLASSIC", "ASCT", "DQL")
AUDIT_ENTITIES = {
    "app_user": "Пользователь",
    "traffic_object": "Светофорный объект",
    "safety_limit": "Ограничения безопасности",
    "mode_admission": "Допуск и режим",
}
METRICS = (
    ("AVG_WAIT_S", "Среднее ожидание", "с"),
    ("MAX_QUEUE_M", "Максимальная очередь", "м"),
    ("MEAN_SPEED_KMH", "Средняя скорость", "км/ч"),
    ("THROUGHPUT_VPH", "Пропускная способность", "ТС/ч"),
)
QUEUE_DELAY_S = 3
EVAL_DURATION_S = 8
TRAIN_DURATION_S = 30
TRAIN_EPISODES = 200
CURVE_POINTS = 20
TIME_POINTS = 12


#  аудит
@dataclass(frozen=True)
class AuditFilter:
    date_from: datetime | None = None
    entity_name: str | None = None
    limit: int = 200

@dataclass(frozen=True)
class AuditRow:
    audit_log_id: int
    changed_at: datetime
    user_name: str
    entity_name: str
    entity_key: str
    attribute_name: str
    old_value: str | None
    new_value: str | None

#  сценарии
@dataclass(frozen=True)
class FlowRow:
    route: str
    vehicle_type: str
    begin_s: int
    end_s: int
    vehicles_per_hour: int

@dataclass(frozen=True)
class DisturbanceRow:
    place: str
    incident: str
    begin_s: int
    end_s: int

@dataclass(frozen=True)
class ScenarioRow:
    sumo_scenario_id: int
    name: str
    description: str
    duration_s: int
    step_length_s: float
    random_seed: int
    created_by_name: str
    created_at: datetime
    flows: tuple[FlowRow, ...]
    disturbances: tuple[DisturbanceRow, ...]

    @property
    def total_vph(self) -> int:
        return sum(flow.vehicles_per_hour for flow in self.flows)

@dataclass(frozen=True)
class ScenarioCreate:
    name: str
    description: str
    duration_s: int
    step_length_s: float
    random_seed: int
    base_vph: int
    with_incident: bool = False

#  запуски
@dataclass(frozen=True)
class ModelRow:
    ml_model_id: int
    name: str
    version: int
    state_dim: int
    action_dim: int
    created_at: datetime

    @property
    def label(self) -> str:
        return f"{self.name}, версия {self.version}"

@dataclass(frozen=True)
class RunRow:
    experiment_run_id: int
    sumo_scenario_id: int
    scenario_name: str
    run_kind_code: str
    control_method_code: str
    model_label: str | None
    run_status_code: str
    queued_at: datetime
    finished_at: datetime | None
    random_seed: int
    started_by_name: str
    error_message: str | None
    progress_pct: int | None

@dataclass(frozen=True)
class RunRequest:
    sumo_scenario_id: int
    run_kind_code: str
    control_method_code: str
    ml_model_id: int | None
    random_seed: int

@dataclass(frozen=True)
class MetricRow:
    code: str
    name: str
    value: float
    unit: str

@dataclass(frozen=True)
class EpisodeRow:
    episode_no: int
    avg_wait_s: float
    total_reward: float
    epsilon: float

@dataclass(frozen=True)
class RunDetail:
    run: RunRow
    metrics: tuple[MetricRow, ...]
    episodes: tuple[EpisodeRow, ...]
    episodes_total: int

#  сравнение
@dataclass(frozen=True)
class ComparisonRow:
    control_method_code: str
    experiment_run_id: int | None
    avg_wait_s: float | None
    max_queue_m: float | None
    mean_speed_kmh: float | None
    throughput_vph: float | None
    wait_delta_pct: float | None  # изменение ожидания относительно классического режима

@dataclass(frozen=True)
class ComparisonResult:
    sumo_scenario_id: int
    scenario_name: str
    rows: tuple[ComparisonRow, ...]
    time_labels: tuple[str, ...]
    series: tuple[WaitSeries, ...]

class AuditProvider(Protocol):
    def object_options(self) -> tuple: ...
    def list_events(self, event_filter) -> tuple: ...
    def list_audit(self, audit_filter: AuditFilter) -> tuple[AuditRow, ...]: ...

class ScenarioProvider(Protocol):
    def list_scenarios(self) -> tuple[ScenarioRow, ...]: ...
    def create_scenario(self, request: ScenarioCreate) -> ActionResult: ...

class RunsProvider(Protocol):
    def list_scenarios(self) -> tuple[ScenarioRow, ...]: ...
    def list_models(self) -> tuple[ModelRow, ...]: ...
    def list_runs(self) -> tuple[RunRow, ...]: ...
    def get_run_detail(self, run_id: int) -> RunDetail | None: ...
    def queue_run(self, request: RunRequest) -> ActionResult: ...
    def cancel_run(self, run_id: int) -> ActionResult: ...

class ComparisonProvider(Protocol):
    def list_scenarios(self) -> tuple[ScenarioRow, ...]: ...
    def compare_methods(self, scenario_id: int) -> ComparisonResult | None: ...

class FullDataProvider(
    DataProvider, AuditProvider, ScenarioProvider, RunsProvider, ComparisonProvider, Protocol
):
    pass

# демо-данные
_BASE_WAIT = {1: 31.0, 2: 19.0, 3: 38.0}
_BASE_QUEUE = {1: 74.0, 2: 48.0, 3: 91.0}
_BASE_SPEED = {1: 21.0, 2: 29.0, 3: 16.0}
_BASE_THROUGHPUT = {1: 1480.0, 2: 1210.0, 3: 1320.0}
_METHOD_FACTOR = {"CLASSIC": 1.0, "ASCT": 0.86, "DQL": 0.72}
_ROUTES = ("Север → Юг", "Юг → Север", "Запад → Восток", "Восток → Запад")
_TIME_SHAPE = (0.8, 0.9, 1.0, 1.1, 1.2, 1.25, 1.2, 1.1, 1.0, 0.95, 0.9, 0.85)

# id: (название, описание, длительность, шаг, зерно, поток на подход, инцидент)
_SCENARIO_SEED = {
    1: ("Утренний час пик", "Высокая интенсивность на главной магистрали", 3600, 1.0, 42, 520, False),
    2: ("Дневной поток", "Умеренная интенсивность, равномерная загрузка подходов", 3600, 1.0, 17, 340, False),
    3: ("Вечерний час пик с инцидентом", "Высокий спрос и ДТП на подходе 1", 3600, 1.0, 73, 560, True),
}
# id: (сценарий, вид, метод, модель, статус, завершён минут назад, длительность, ошибка)
_RUN_SEED = (
    (1, 1, RUN_TRAINING, "DQL", 1, RUN_COMPLETED, 5200, 1800, None),
    (2, 1, RUN_EVALUATION, "CLASSIC", None, RUN_COMPLETED, 4350, 300, None),
    (3, 1, RUN_EVALUATION, "ASCT", None, RUN_COMPLETED, 4330, 300, None),
    (4, 1, RUN_EVALUATION, "DQL", 1, RUN_COMPLETED, 4300, 300, None),
    (5, 2, RUN_TRAINING, "DQL", 2, RUN_FAILED, 3300, 120, "SUMO: превышено время ожидания ответа TraCI"),
    (6, 2, RUN_EVALUATION, "CLASSIC", None, RUN_COMPLETED, 3000, 300, None),
    (7, 2, RUN_EVALUATION, "DQL", 1, RUN_COMPLETED, 2900, 300, None),
    (8, 2, RUN_EVALUATION, "ASCT", None, RUN_COMPLETED, 2950, 300, None),
    (9, 3, RUN_EVALUATION, "DQL", 1, RUN_COMPLETED, 1200, 300, None),
    (10, 3, RUN_TRAINING, "DQL", 2, RUN_RUNNING, 0, 1800, None),
)
_MODEL_SEED = ((1, 1, 5200), (2, 2, 60))  # id, версия, создана минут назад
# минут назад, пользователь, сущность, ключ, атрибут, было, стало
_AUDIT_SEED = (
    (120, _ADMIN_NAME, "app_user", "petrova", "Закреплённые объекты", "(4,)", "(4, 6)"),
    (2600, _ADMIN_NAME, "safety_limit", "Центр.–Заводская", "Предельное время ожидания, с", "90", "120"),
    (4000, _ADMIN_NAME, "mode_admission", "Центр.–Садовая", "Допуск", "не допущен", "допущен"),
    (5000, _ADMIN_NAME, "mode_admission", "Речн.–Парковая", "Допуск", "не допущен", "допущен"),
    (7200, _ADMIN_NAME, "safety_limit", "Речн.–Заводская", "Предельный возраст наблюдения, с", "15", "10"),
    (14400, _ADMIN_NAME, "safety_limit", "Центр.–Садовая", "Порог достоверности данных", "0.6", "0.7"),
    (20000, _ADMIN_NAME, "app_user", "kuznetsov", "Блокировка", "нет", "да"),
)

_ROLE_NAMES = {"OPERATOR": "Оператор", "ADMIN": "Администратор", "RESEARCHER": "Исследователь"}

def _roles_text(roles) -> str:
    return ", ".join(_ROLE_NAMES.get(code, code) for code in roles)

def _jitter(run_id: int, spread: float = 0.04) -> float:
    return 1.0 + random.Random(run_id).uniform(-spread, spread)

def _metrics_for(scenario_id: int, method: str, run_id: int) -> dict[str, float]:
    factor = _METHOD_FACTOR[method] * _jitter(run_id)
    gain = 1.0 - factor
    return {
        "AVG_WAIT_S": round(_BASE_WAIT[scenario_id] * factor, 1),
        "MAX_QUEUE_M": round(_BASE_QUEUE[scenario_id] * (0.4 + 0.6 * factor)),
        "MEAN_SPEED_KMH": round(_BASE_SPEED[scenario_id] * (1.0 + gain * 0.6), 1),
        "THROUGHPUT_VPH": round(_BASE_THROUGHPUT[scenario_id] * (1.0 + gain * 0.35)),
    }

def _episodes(run_id: int, scenario_id: int, count: int) -> tuple[EpisodeRow, ...]:
    rng = random.Random(run_id * 101)
    start = _BASE_WAIT[scenario_id] * 1.9
    final = _BASE_WAIT[scenario_id] * 0.72
    rows = []
    for number in range(1, count + 1):
        wait = final + (start - final) * math.exp(-number / 55) + rng.uniform(-1.6, 1.6)
        rows.append(EpisodeRow(
            number, round(wait, 2), round(-wait * 12 + rng.uniform(-8, 8), 1), round(max(0.05, 1 - number / 150), 3),
        ))
    return tuple(rows)

def _make_flows(base_vph: int, duration_s: int) -> tuple[FlowRow, ...]:
    flows = [FlowRow(route, "Легковой", 0, duration_s, base_vph if index < 2 else int(base_vph * 0.7))
             for index, route in enumerate(_ROUTES)]
    flows.append(FlowRow(_ROUTES[0], "Автобус", 0, duration_s, 40))
    return tuple(flows)

@dataclass
class _RunRecord:
    run_id: int
    scenario_id: int
    kind: str
    method: str
    model_id: int | None
    seed: int
    queued_at: datetime
    duration_s: int
    forced_status: str | None = None
    finished_at: datetime | None = None
    error: str | None = None
    episodes_done: int | None = None

class ResearchMockProvider(MockDataProvider):
    def __init__(self, seed: int | None = None, clock: Callable[[], datetime] | None = None) -> None:
        super().__init__(seed)
        self._clock = clock or datetime.now
        t0 = self._t0
        self._audit: list[AuditRow] = [
            AuditRow(index, t0 - timedelta(minutes=minutes), user, entity, key, attr, old, new)
            for index, (minutes, user, entity, key, attr, old, new) in enumerate(_AUDIT_SEED, start=1)
        ]
        self._scenarios: dict[int, ScenarioRow] = {}
        for sid, (name, description, duration, step, rng_seed, base, incident) in _SCENARIO_SEED.items():
            self._scenarios[sid] = ScenarioRow(
                sid, name, description, duration, step, rng_seed, _ADMIN_NAME,
                t0 - timedelta(days=9 - sid), _make_flows(base, duration),
                (DisturbanceRow("Подход 1, полоса 2", "ДТП", 600, 900),) if incident else (),
            )
        self._models = {
            mid: ModelRow(mid, "DQL-перекрёсток", version, 24, 8, t0 - timedelta(minutes=minutes))
            for mid, version, minutes in _MODEL_SEED
        }
        self._runs: dict[int, _RunRecord] = {}
        for rid, sid, kind, method, model, status, finished, duration, error in _RUN_SEED:
            running = status == RUN_RUNNING
            finished_at = None if running else t0 - timedelta(minutes=finished)
            queued = (t0 - timedelta(minutes=20)) if running else finished_at - timedelta(seconds=duration)
            record = _RunRecord(rid, sid, kind, method, model, 42 + rid, queued, duration, status, finished_at, error)
            if kind == RUN_TRAINING:
                record.episodes_done = {RUN_COMPLETED: TRAIN_EPISODES, RUN_FAILED: 40, RUN_RUNNING: 80}[status]
            self._runs[rid] = record

    # аудит
    def _log(self, entity: str, key: str, attribute: str, old: str | None, new: str | None) -> None:
        self._audit.insert(0, AuditRow(
            len(self._audit) + 1, self._clock().replace(microsecond=0), _ADMIN_NAME, entity, key, attribute, old, new,
        ))

    def list_audit(self, audit_filter: AuditFilter) -> tuple[AuditRow, ...]:
        rows = [
            row for row in self._audit
            if (audit_filter.date_from is None or row.changed_at >= audit_filter.date_from)
            and (audit_filter.entity_name is None or row.entity_name == audit_filter.entity_name)
        ]
        rows.sort(key=lambda row: row.changed_at, reverse=True)
        return tuple(rows[: audit_filter.limit])

    def create_user(self, request: UserCreateRequest) -> ActionResult:
        result = super().create_user(request)
        if result.ok:
            self._log("app_user", request.login.strip(), "Учётная запись", None, "создана")
        return result

    def update_user(self, app_user_id: int, request: UserUpdateRequest) -> ActionResult:
        before = self._users.get(app_user_id)
        result = super().update_user(app_user_id, request)
        after = self._users.get(app_user_id)
        if not result.ok or before is None or after is None:
            return result
        pairs = (
            ("ФИО", before.full_name, after.full_name),
            ("Роли", _roles_text(before.roles), _roles_text(after.roles)),
            ("Блокировка", "да" if before.is_blocked else "нет", "да" if after.is_blocked else "нет"),
            ("Закреплённые объекты", str(before.object_ids), str(after.object_ids)),
        )
        for attribute, old, new in pairs:
            if old != new:
                self._log("app_user", after.login, attribute, old, new)
        if request.password:
            self._log("app_user", after.login, "Пароль", None, "изменён")
        return result

    def update_network_object(self, object_id: int, update: NetworkObjectUpdate) -> ActionResult:
        before = self._net_cfg.get(object_id)
        result = super().update_network_object(object_id, update)
        after = self._net_cfg.get(object_id)
        if result.ok and before is not None and after is not None:
            for attribute, old, new in (
                ("Название", before.name, after.name),
                ("Комплекс", str(before.complex_name), str(after.complex_name)),
                ("Управляемость", str(before.is_controllable), str(after.is_controllable)),
                ("Адрес контроллера", before.controller_endpoint, after.controller_endpoint),
                ("Срок действия команды, с", str(before.command_ttl_s), str(after.command_ttl_s)),
            ):
                if old != new:
                    self._log("traffic_object", after.short_name, attribute, old, new)
        return result

    def update_safety_limit(self, object_id: int, update: SafetyUpdate) -> ActionResult:
        known = {change.change_id for change in self._param_changes}
        result = super().update_safety_limit(object_id, update)
        if result.ok:
            for change in self._param_changes:
                if change.change_id not in known:
                    self._log("safety_limit", change.object_name, change.parameter_name,
                              change.old_value, change.new_value)
        return result

    def admit_object(self, object_id: int) -> ActionResult:
        result = super().admit_object(object_id)
        if result.ok:
            self._log("mode_admission", _OBJECT_BY_ID[object_id][2], "Допуск", "не допущен", "допущен")
        return result

    def revoke_admission(self, object_id: int) -> ActionResult:
        result = super().revoke_admission(object_id)
        if result.ok:
            self._log("mode_admission", _OBJECT_BY_ID[object_id][2], "Допуск", "допущен", "отозван")
        return result

    def set_decision_support(self, object_id: int) -> ActionResult:
        result = super().set_decision_support(object_id)
        if result.ok:
            self._log("mode_admission", _OBJECT_BY_ID[object_id][2], "Режим", "иной", "поддержка решений")
        return result

    # сценарии
    def list_scenarios(self) -> tuple[ScenarioRow, ...]:
        return tuple(self._scenarios.values())

    def create_scenario(self, request: ScenarioCreate) -> ActionResult:
        name = request.name.strip()
        if not name:
            return ActionResult(False, "Укажите название сценария.")
        if any(s.name.lower() == name.lower() for s in self._scenarios.values()):
            return ActionResult(False, "Сценарий с таким названием уже существует.")
        if request.duration_s <= 0 or request.base_vph <= 0:
            return ActionResult(False, "Длительность и интенсивность должны быть больше нуля.")
        if not 0.1 <= request.step_length_s <= 1.0:
            return ActionResult(False, "Шаг моделирования должен быть от 0,1 до 1 с.")
        sid = max(self._scenarios, default=0) + 1
        disturbances = (
            (DisturbanceRow("Подход 1, полоса 2", "ДТП", request.duration_s // 6, request.duration_s // 4),)
            if request.with_incident else ()
        )
        self._scenarios[sid] = ScenarioRow(
            sid, name, request.description.strip(), request.duration_s, request.step_length_s,
            request.random_seed, _ADMIN_NAME, self._clock().replace(microsecond=0),
            _make_flows(request.base_vph, request.duration_s), disturbances,
        )
        _BASE_WAIT[sid] = 20.0 + request.base_vph / 40
        _BASE_QUEUE[sid] = 30.0 + request.base_vph / 12
        _BASE_SPEED[sid] = max(10.0, 34.0 - request.base_vph / 45)
        _BASE_THROUGHPUT[sid] = float(request.base_vph * 2.6)
        return ActionResult(True, f"Сценарий «{name}» создан.")

    # запуски
    def list_models(self) -> tuple[ModelRow, ...]:
        return tuple(self._models.values())

    def _status(self, record: _RunRecord) -> tuple[str, int | None]:
        if record.forced_status is not None:
            done = record.episodes_done
            progress = None if done is None else round(100 * done / TRAIN_EPISODES)
            return record.forced_status, progress
        elapsed = (self._clock() - record.queued_at).total_seconds()
        if elapsed < QUEUE_DELAY_S:
            return RUN_QUEUED, 0
        fraction = (elapsed - QUEUE_DELAY_S) / record.duration_s
        if fraction >= 1:
            return RUN_COMPLETED, 100
        return RUN_RUNNING, int(fraction * 100)

    def _finished_at(self, record: _RunRecord, status: str) -> datetime | None:
        if status in (RUN_QUEUED, RUN_RUNNING):
            return None
        if record.finished_at is not None:
            return record.finished_at
        return record.queued_at + timedelta(seconds=QUEUE_DELAY_S + record.duration_s)

    def _row(self, record: _RunRecord) -> RunRow:
        status, progress = self._status(record)
        model = self._models.get(record.model_id) if record.model_id else None
        return RunRow(
            record.run_id, record.scenario_id, self._scenarios[record.scenario_id].name, record.kind,
            record.method, model.label if model else None, status, record.queued_at,
            self._finished_at(record, status), record.seed, _ADMIN_NAME, record.error, progress,
        )

    def list_runs(self) -> tuple[RunRow, ...]:
        rows = [self._row(record) for record in self._runs.values()]
        rows.sort(key=lambda row: row.experiment_run_id, reverse=True)
        return tuple(rows)

    def get_run_detail(self, run_id: int) -> RunDetail | None:
        record = self._runs.get(run_id)
        if record is None:
            return None
        row = self._row(record)
        metrics: tuple[MetricRow, ...] = ()
        episodes: tuple[EpisodeRow, ...] = ()
        total = TRAIN_EPISODES if record.kind == RUN_TRAINING else 0
        if record.kind == RUN_TRAINING:
            done = record.episodes_done if record.episodes_done is not None else int(
                (row.progress_pct or 0) * TRAIN_EPISODES / 100
            )
            if row.run_status_code == RUN_COMPLETED and record.episodes_done is None:
                done = TRAIN_EPISODES
            episodes = _episodes(run_id, record.scenario_id, done)
            if episodes:
                tail = episodes[-10:]
                metrics = (
                    MetricRow("EPISODES", "Эпизодов обучения", float(len(episodes)), ""),
                    MetricRow("FINAL_WAIT", "Ожидание в конце обучения",
                              round(sum(e.avg_wait_s for e in tail) / len(tail), 1), "с"),
                )
        elif row.run_status_code == RUN_COMPLETED:
            values = _metrics_for(record.scenario_id, record.method, run_id)
            metrics = tuple(MetricRow(code, title, values[code], unit) for code, title, unit in METRICS)
        return RunDetail(row, metrics, episodes, total)

    def queue_run(self, request: RunRequest) -> ActionResult:
        if request.sumo_scenario_id not in self._scenarios:
            return ActionResult(False, "Сценарий не найден.")
        if request.run_kind_code == RUN_TRAINING and request.control_method_code != "DQL":
            return ActionResult(False, "Обучение доступно только для метода Deep Q-Learning.")
        if request.control_method_code == "DQL" and request.run_kind_code == RUN_EVALUATION and (
            request.ml_model_id not in self._models
        ):
            return ActionResult(False, "Для оценки Deep Q-Learning выберите обученную модель.")
        if any(
            self._status(r)[0] in (RUN_QUEUED, RUN_RUNNING) and r.scenario_id == request.sumo_scenario_id
            and r.kind == request.run_kind_code and r.method == request.control_method_code and r.seed == request.random_seed
            for r in self._runs.values()
        ):
            return ActionResult(False, "Такой запуск уже находится в очереди или выполняется.")
        rid = max(self._runs) + 1
        training = request.run_kind_code == RUN_TRAINING
        self._runs[rid] = _RunRecord(
            rid, request.sumo_scenario_id, request.run_kind_code, request.control_method_code,
            request.ml_model_id if request.control_method_code == "DQL" else None, request.random_seed,
            self._clock().replace(microsecond=0), TRAIN_DURATION_S if training else EVAL_DURATION_S,
        )
        return ActionResult(True, f"Запуск № {rid} поставлен в очередь.")

    def cancel_run(self, run_id: int) -> ActionResult:
        record = self._runs.get(run_id)
        if record is None:
            return ActionResult(False, "Запуск не найден.")
        if self._status(record)[0] not in (RUN_QUEUED, RUN_RUNNING):
            return ActionResult(False, "Запуск уже завершён.")
        row = self._row(record)
        record.episodes_done = int((row.progress_pct or 0) * TRAIN_EPISODES / 100) if record.kind == RUN_TRAINING else None
        record.forced_status = RUN_CANCELLED
        record.finished_at = self._clock().replace(microsecond=0)
        return ActionResult(True, f"Запуск № {run_id} отменён.")

    # сравнение
    def compare_methods(self, scenario_id: int) -> ComparisonResult | None:
        scenario = self._scenarios.get(scenario_id)
        if scenario is None:
            return None
        latest: dict[str, RunRow] = {}
        for row in sorted(self.list_runs(), key=lambda r: r.experiment_run_id):
            if (row.sumo_scenario_id == scenario_id and row.run_kind_code == RUN_EVALUATION
                    and row.run_status_code == RUN_COMPLETED):
                latest[row.control_method_code] = row
        baseline = None
        if "CLASSIC" in latest:
            baseline = _metrics_for(scenario_id, "CLASSIC", latest["CLASSIC"].experiment_run_id)["AVG_WAIT_S"]
        rows, series = [], []
        method_names = {"CLASSIC": "Классический режим", "ASCT": "ASCT", "DQL": "Deep Q-Learning"}
        for method in METHODS:
            run = latest.get(method)
            if run is None:
                rows.append(ComparisonRow(method, None, None, None, None, None, None))
                continue
            values = _metrics_for(scenario_id, method, run.experiment_run_id)
            delta = None
            if baseline and method != "CLASSIC":
                delta = round((values["AVG_WAIT_S"] - baseline) / baseline * 100, 1)
            rows.append(ComparisonRow(
                method, run.experiment_run_id, values["AVG_WAIT_S"], values["MAX_QUEUE_M"],
                values["MEAN_SPEED_KMH"], values["THROUGHPUT_VPH"], delta,
            ))
            rng = random.Random(run.experiment_run_id)
            series.append(WaitSeries(method_names[method], tuple(
                round(values["AVG_WAIT_S"] * shape * rng.uniform(0.96, 1.04), 1) for shape in _TIME_SHAPE
            )))
        labels = tuple(f"{(index + 1) * scenario.duration_s // 60 // TIME_POINTS}" for index in range(TIME_POINTS))
        return ComparisonResult(scenario_id, scenario.name, tuple(rows), labels, tuple(series))