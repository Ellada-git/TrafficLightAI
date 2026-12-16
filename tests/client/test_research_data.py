from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from src.client.services.research_data import (
    AuditFilter,
    ResearchMockProvider,
    RunRequest,
    ScenarioCreate,
)


@pytest.fixture()
def clock():
    state = {"now": datetime.now()}

    def now() -> datetime:
        return state["now"]

    now.state = state  # type: ignore[attr-defined]
    return now

@pytest.fixture()
def research(clock) -> ResearchMockProvider:
    return ResearchMockProvider(seed=1, clock=clock)

def _advance(clock, seconds: int) -> None:
    clock.state["now"] += timedelta(seconds=seconds)

def test_seed_counts(research):
    assert len(research.list_scenarios()) == 3
    assert len(research.list_runs()) == 10
    assert len(research.list_audit(AuditFilter())) == 7

def test_audit_filter_by_entity(research):
    rows = research.list_audit(AuditFilter(entity_name="safety_limit"))
    assert rows and all(r.entity_name == "safety_limit" for r in rows)

def test_audit_hook_logs_admission(research):
    before = len(research.list_audit(AuditFilter()))
    research.revoke_admission(1)
    assert len(research.list_audit(AuditFilter())) > before

def test_comparison_deltas(research):
    result = research.compare_methods(1)
    by_method = {r.control_method_code: r for r in result.rows}
    assert by_method["CLASSIC"].wait_delta_pct is None
    assert by_method["ASCT"].wait_delta_pct < 0
    assert by_method["DQL"].wait_delta_pct < by_method["ASCT"].wait_delta_pct
    assert result.series and result.time_labels

def test_comparison_unknown_scenario(research):
    assert research.compare_methods(999) is None

def test_run_detail_training_curve(research):
    detail = research.get_run_detail(1)
    assert len(detail.episodes) == 200
    assert detail.episodes[-1].avg_wait_s < detail.episodes[0].avg_wait_s
    assert research.get_run_detail(5).run.error_message

def test_queue_validations(research):
    scenario = research.list_scenarios()[0].sumo_scenario_id
    assert not research.queue_run(RunRequest(scenario, "TRAINING", "ASCT", None, 1)).ok
    assert not research.queue_run(RunRequest(scenario, "EVALUATION", "DQL", None, 1)).ok

def test_run_lifecycle_and_cancel(research, clock):
    scenario = research.list_scenarios()[0].sumo_scenario_id
    request = RunRequest(scenario, "TRAINING", "DQL", None, 7)
    assert research.queue_run(request).ok
    assert not research.queue_run(request).ok  # дубль
    new_id = max(r.experiment_run_id for r in research.list_runs())
    status = lambda: next(r for r in research.list_runs() if r.experiment_run_id == new_id).run_status_code  # noqa: E731
    assert status() == "QUEUED"
    _advance(clock, 10)
    assert status() == "RUNNING"
    assert research.cancel_run(new_id).ok
    assert status() == "CANCELLED"
    assert not research.cancel_run(new_id).ok
    _advance(clock, 600)
    assert status() == "CANCELLED"

def test_create_scenario(research):
    request = ScenarioCreate("Тестовый сценарий", "", 3600, 1.0, 5, 900, True)
    assert research.create_scenario(request).ok
    assert len(research.list_scenarios()) == 4
    assert not research.create_scenario(request).ok
    new = research.list_scenarios()[-1]
    assert new.disturbances

def test_screens_smoke(qapp, research):
    from src.client.ui.screens.audit_screen import AuditScreen
    from src.client.ui.screens.comparison_screen import ComparisonScreen
    from src.client.ui.screens.runs_screen import RunsScreen
    from src.client.ui.screens.scenarios_screen import ScenariosScreen

    for cls in (AuditScreen, ScenariosScreen, RunsScreen, ComparisonScreen):
        screen = cls(research)
        screen.show()
        qapp.processEvents()
        screen.stop() if hasattr(screen, "stop") else None
        screen.close()

def test_main_window_roles(qapp):
    from src.client.services.settings import ConnectionSettings
    from src.client.ui.login_window import UserSession
    from src.client.ui.main_window import MainWindow, PlaceholderScreen

    for roles in (("RESEARCHER",), ("ADMIN",), ("OPERATOR", "ADMIN", "RESEARCHER")):
        session = UserSession(1, "u", "Тест", roles, "t", "bearer", ConnectionSettings())
        window = MainWindow(session)
        window.show()
        qapp.processEvents()
        widgets = [window._stack.widget(i) for i in range(window._stack.count())]
        assert not any(isinstance(w, PlaceholderScreen) for w in widgets)
        window.close()