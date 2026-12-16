from __future__ import annotations

import dataclasses
from datetime import date, datetime, timedelta

import pytest

from src.client.services.demo_data import (
    REPORT_MODES,
    EventFilter,
    ReportParams,
)

ALL_OBJECTS = tuple(range(1, 7))
MONTH = EventFilter(date_from=datetime.now() - timedelta(days=30))

def test_event_filter_fields_are_subset_of_server_contract():
    schemas = pytest.importorskip("src.shared.schemas.events")
    server_fields = set(schemas.EventLogFilter.model_fields)
    client_fields = {f.name for f in dataclasses.fields(EventFilter)}
    assert client_fields - {"limit"} <= server_fields

def test_events_are_sorted_and_filtered(provider):
    events = provider.list_events(MONTH)
    assert len(events) == 28
    assert [e.occurred_at for e in events] == sorted((e.occurred_at for e in events), reverse=True)
    critical = provider.list_events(dataclasses.replace(MONTH, severity="CRITICAL"))
    assert critical and all(e.severity == "CRITICAL" for e in critical)
    open_events = provider.list_events(dataclasses.replace(MONTH, only_unacknowledged=True))
    assert open_events and not any(e.is_acknowledged for e in open_events)
    for event in provider.list_events(dataclasses.replace(MONTH, traffic_object_id=2)):
        assert event.traffic_object_id == 2

def test_acknowledge_updates_events_and_unread_counter(provider):
    before = provider.snapshot().unread_count
    result = provider.acknowledge_events((1, 2))
    assert result.ok
    assert provider.snapshot().unread_count == before - 2
    acknowledged = {e.event_log_id: e for e in provider.list_events(MONTH)}
    assert acknowledged[1].is_acknowledged and acknowledged[1].acknowledged_by_name
    assert not provider.acknowledge_events((1, 2)).ok

def test_seed_events_match_overview_notifications(provider):
    events = {e.event_log_id: e for e in provider.list_events(MONTH)}
    assert {1, 2, 3, 4, 5, 6} <= set(events)
    open_seed = [i for i in range(1, 7) if not events[i].is_acknowledged]
    assert provider.snapshot().unread_count == len(open_seed)

def test_operator_actions_appear_in_journal(provider):
    events_before = len(provider.list_events(MONTH))
    changes_before = len(provider.list_state_changes(MONTH))
    assert provider.take_over(4, None).ok
    assert len(provider.list_events(MONTH)) == events_before + 1
    changes = provider.list_state_changes(MONTH)
    assert len(changes) == changes_before + 1
    assert changes[0].to_state_code == "MANUAL" and changes[0].traffic_object_id == 4

def test_decision_log_has_rows(provider):
    rows = provider.list_decision_log(MONTH)
    assert rows
    assert all(r.object_name and r.control_method_code for r in rows)

def test_default_report_matches_mock_kpi(provider):
    today = date.today()
    result = provider.build_report(ReportParams(today, today, ALL_OBJECTS))
    kpi = result.kpi
    assert (kpi.avg_wait_s, kpi.max_queue_m, kpi.accepted, kpi.rejected, kpi.critical_events) == (
        24.0, 62.0, 14, 3, 2,
    )
    assert len(result.rows) == 6
    assert len(result.wait_series) == 6 and len(result.hour_labels) == 24

def test_report_respects_selected_objects_and_metrics(provider):
    today = date.today()
    result = provider.build_report(ReportParams(today, today, (1, 2), (REPORT_MODES,)))
    assert [r.object_id for r in result.rows] == [1, 2]
    assert result.kpi.max_queue_m is None and result.kpi.accepted is None
    assert all(r.auto_share_pct is not None for r in result.rows)
    assert result.wait_series == ()

def test_report_is_deterministic(provider):
    params = ReportParams(date.today() - timedelta(days=6), date.today(), (1, 2, 3, 4))
    assert provider.build_report(params).kpi == provider.build_report(params).kpi