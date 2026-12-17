from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.application.control_service import load_state_locked
from src.server.operational import repository
from src.server.operational.adapters import TrafficController
from src.server.operational.domain import ControllerCommand
from src.server.operational.state_estimator import DataQuality
from src.server.operational.topology_loader import LoadedObject
from src.server.operational.validation import (
    BasePhase,
    CommandPhase,
    ValidationContext,
    validate,
)
from src.shared.db import get_async_session_factory
from src.shared.models import ControlDecision, DecisionPhase
from src.shared.schemas import (
    CommandStatusCode,
    ControlStateCode,
    DecisionStatusCode,
    EventTypeCode,
    ValidationReport,
)

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], AsyncSession]

@dataclass(frozen=True)
class _Prepared:
    command_id: int
    command: ControllerCommand
    automated: bool

def _default_session_factory() -> AsyncSession:
    return get_async_session_factory()()

def _validate(
    loaded: LoadedObject,
    phases: tuple[CommandPhase, ...],
    state: ControlStateCode,
    quality: DataQuality | None,
    *,
    is_manual: bool,
) -> ValidationReport:
    topology = loaded.topology
    all_phases = [p for program in topology.programs for p in program.phases]
    return validate(ValidationContext(
        phases=phases,
        base_phases={
            p.phase_id: BasePhase(
                p.phase_id, p.signal_program_id, p.min_green_s,
                p.max_green_s, p.yellow_s, p.all_red_s,
            )
            for p in all_phases
        },
        program_phases={
            program.signal_program_id: frozenset(p.phase_id for p in program.phases)
            for program in topology.programs
        },
        limits=topology.limits,
        is_controllable=topology.is_controllable,
        has_road_controller=loaded.road_controller_id is not None,
        is_manual_command=is_manual,
        control_state=state,
        observation_age_s=quality.age_s if quality else None,
        data_confidence=quality.confidence if quality else None,
    ))

class CommandExecutor:
    def __init__(
        self,
        refs: repository.References,
        session_factory: SessionFactory = _default_session_factory,
    ) -> None:
        self._refs = refs
        self._session_factory = session_factory

    async def execute(
        self,
        decision_id: int,
        loaded: LoadedObject,
        controller: TrafficController,
        quality: DataQuality | None,
    ) -> bool:

        prepared = await self._prepare(decision_id, loaded, controller, quality)
        if prepared is None:
            return False

        # Вызов TraCI - из потока цикла, вне транзакции БД.
        result = controller.apply(prepared.command)

        object_id = loaded.traffic_object_id
        status = CommandStatusCode.EXECUTED if result.ok else CommandStatusCode.FAILED
        async with self._session_factory() as session, session.begin():
            await repository.finish_command(
                session, self._refs, prepared.command_id, status, result.message
            )
            if not result.ok:
                await repository.record_event(
                    session, self._refs, EventTypeCode.DECISION_REJECTED,
                    f"Команда по решению id={decision_id} не исполнена: {result.message}",
                    object_id=object_id, decision_id=decision_id,
                )
            elif prepared.automated:
                await repository.record_event(
                    session, self._refs, EventTypeCode.DECISION_APPLIED,
                    f"Решение id={decision_id} применено автоматически",
                    object_id=object_id, decision_id=decision_id,
                )
        if not result.ok:
            logger.warning("Решение %s не исполнено: %s", decision_id, result.message)
        return result.ok

    async def _prepare(
        self,
        decision_id: int,
        loaded: LoadedObject,
        controller: TrafficController,
        quality: DataQuality | None,
    ) -> _Prepared | None:
        refs = self._refs
        object_id = loaded.traffic_object_id
        async with self._session_factory() as session, session.begin():
            # Режим блокируется первым, чтобы он не сменился во время проверки.
            _row, state = await load_state_locked(session, object_id)
            decision = await session.scalar(
                select(ControlDecision)
                .where(
                    ControlDecision.control_decision_id == decision_id,
                    ControlDecision.traffic_object_id == object_id,
                )
                .with_for_update()
            )
            if decision is None:
                return None
            status = refs.status_code(decision.decision_status_id)
            if status not in (DecisionStatusCode.CONFIRMED, DecisionStatusCode.CREATED):
                return None
            is_manual = refs.method_code(decision.control_method_id) == "MANUAL"
            automated = status == DecisionStatusCode.CREATED

            reason = await self._refusal(
                session, loaded, controller, quality, decision, state,
                is_manual=is_manual, automated=automated,
            )
            phases: tuple[CommandPhase, ...] = ()
            if reason is None:
                rows = await session.scalars(
                    select(DecisionPhase)
                    .where(DecisionPhase.control_decision_id == decision_id)
                    .order_by(DecisionPhase.sequence_no)
                )
                phases = tuple(
                    CommandPhase(r.sequence_no, r.phase_id, r.green_s) for r in rows.all()
                )
                report = _validate(loaded, phases, state, quality, is_manual=is_manual)
                # Предупреждения оператор уже принял; автоматика их не допускает.
                if not report.is_admissible or (automated and report.has_warnings):
                    reason = "не прошло повторную проверку допустимости: " + "; ".join(
                        i.details for i in report.items if i.details
                    )
            if reason is not None:
                await repository.cancel_decision(session, refs, decision, f"Отменено: {reason}")
                await repository.record_event(
                    session, refs, EventTypeCode.DECISION_REJECTED,
                    f"Решение id={decision_id} не передано контроллеру: {reason}",
                    object_id=object_id, decision_id=decision_id,
                )
                logger.info("Решение %s отменено: %s", decision_id, reason)
                return None

            ttl_s = loaded.topology.command_ttl_s
            command_id = await repository.create_command(
                session, refs, decision, loaded.road_controller_id, ttl_s
            )
            command = ControllerCommand(phases, ttl_s, decision.offset_s)
        return _Prepared(command_id, command, automated)

    async def _refusal(
        self,
        session: AsyncSession,
        loaded: LoadedObject,
        controller: TrafficController,
        quality: DataQuality | None,
        decision: ControlDecision,
        state: ControlStateCode,
        *,
        is_manual: bool,
        automated: bool,
    ) -> str | None:
        if is_manual:
            if state is not ControlStateCode.MANUAL:
                return "объект больше не на ручном управлении"
        elif automated:
            if state is not ControlStateCode.AUTOMATED:
                return "объект не в автоматизированном режиме"
            if not await repository.has_active_admission(session, loaded.traffic_object_id):
                return "нет активного допуска к автоматизированному режиму"
        elif state is not ControlStateCode.DECISION_SUPPORT:
            return "объект не в режиме поддержки принятия решений"

        if loaded.road_controller_id is None or not loaded.topology.command_ttl_s:
            return "для объекта не настроен дорожный контроллер"
        since = decision.decided_at or decision.created_at
        if (datetime.now(UTC) - since).total_seconds() > loaded.topology.command_ttl_s:
            return "истёк срок актуальности решения"
        if not is_manual and (quality is None or not quality.is_reliable):
            return "данные наблюдения ненадёжны"
        if not controller.is_connected():
            return "нет связи с контроллером"
        return None