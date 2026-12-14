"""SQLAlchemy / PostgreSQL-backed ED Command Action Queue Service."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..db.config import DatabaseConfig, get_database_config
from ..db.models import (
    ActionAuditEventORM,
    ActionIdempotencyRecordORM,
    ActionItemORM,
    ActionStatusHistoryORM,
    UserReferenceORM,
)
from ..db.session import (
    DatabaseUnavailableError,
    DuplicateActionError,
    IdempotencyConflictError,
    OptimisticLockError,
    build_engine,
    check_database_health,
    create_session_factory,
    init_database_schema,
    session_scope,
)
from ..schemas.action_queue import (
    ActionItem,
    ActionQueueResponse,
    ActionStatus,
    ActionSummary,
    CreateActionRequest,
)
from ..schemas.hospital_state import HospitalState
from ..schemas.orchestrator import OrchestratorResponse

logger = logging.getLogger("erflow.action_queue_service")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def parse_iso_datetime(raw: Optional[str], default: Optional[datetime] = None) -> Optional[datetime]:
    if raw is None or not str(raw).strip():
        return default
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _hash_payload(payload: Dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _audit_event_to_dict(ev: ActionAuditEventORM) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "timestamp": _format_iso(ev.event_timestamp),
        "event": ev.event_type,
    }
    if ev.actor is not None:
        data["actor"] = ev.actor
    if ev.previous_priority is not None:
        data["previous_priority"] = ev.previous_priority
    if ev.new_priority is not None:
        data["new_priority"] = ev.new_priority
    if ev.previous_status is not None:
        data["previous_status"] = ev.previous_status
    if ev.new_status is not None:
        data["new_status"] = ev.new_status
    if ev.details is not None:
        data["details"] = ev.details
    if isinstance(ev.metadata_json, dict):
        data.update(ev.metadata_json)
    return data


def _status_history_to_dict(sh: ActionStatusHistoryORM) -> Dict[str, Any]:
    return {
        "previous_status": sh.previous_status,
        "new_status": sh.new_status,
        "changed_by": sh.changed_by,
        "assigned_to": sh.assigned_to,
        "response_option": sh.response_option,
        "notes": sh.notes,
        "changed_at": _format_iso(sh.changed_at),
    }


def _orm_to_action_item(row: ActionItemORM) -> ActionItem:
    return ActionItem(
        id=row.id,
        category=row.category,
        title=row.title,
        recommendation=row.recommendation,
        priority=row.priority,
        created_at=_format_iso(row.created_at) or _format_iso(_utc_now()),
        updated_at=_format_iso(row.updated_at),
        due_time=row.due_time,
        facility_id=getattr(row, "facility_id", None) or "default-ed",
        status=ActionStatus(row.status),
        assigned_to=row.assigned_to,
        assigned_user_id=row.assigned_user_id,
        created_by=getattr(row, "created_by", None),
        created_by_user_id=getattr(row, "created_by_user_id", None),
        updated_by=getattr(row, "updated_by", None),
        updated_by_user_id=getattr(row, "updated_by_user_id", None),
        response_option=row.response_option,
        notes=row.notes,
        acknowledged_at=_format_iso(row.acknowledged_at),
        contributing_factors=list(row.contributing_factors or []),
        contributing_signals=list(row.contributing_signals or []),
        source_prediction=row.source_prediction,
        urgency=row.urgency,
        reason=row.reason,
        explanation_detail=row.explanation_detail,
        priority_score=row.priority_score,
        model_confidence=row.model_confidence,
        issue_trend=row.issue_trend,
        escalation_detected=bool(row.escalation_detected),
        requires_human_confirmation_to_resolve=bool(row.requires_human_confirmation_to_resolve),
        historical_occurrence_count=int(row.historical_occurrence_count or 1),
        audit_history=[_audit_event_to_dict(ev) for ev in (row.audit_events or [])],
        status_history=[_status_history_to_dict(sh) for sh in (row.status_history_entries or [])],
        condition_changed_since_ack=bool(row.condition_changed_since_ack),
        condition_change_summary=row.condition_change_summary,
        resolved_at=_format_iso(row.resolved_at),
        resolution_notes=row.resolution_notes,
        resolved_by=row.resolved_by,
        acknowledged_by=row.acknowledged_by,
        version=int(row.version or 1),
        idempotency_key=row.idempotency_key,
    )


class EDActionQueueService:
    """
    Transactional PostgreSQL/SQLAlchemy ED Command Action Queue Service.
    Manages operational task state (NEW -> ACKNOWLEDGED -> MONITORING -> COMPLETED)
    with connection pooling, optimistic locking, idempotency, pagination, and normalized audit tables.
    """

    def __init__(
        self,
        data_dir: Optional[Path] = None,
        database_url: Optional[str] = None,
        auto_create_tables: bool = True,
    ) -> None:
        self._data_dir = data_dir
        if database_url is not None:
            self._db_config: DatabaseConfig = get_database_config(explicit_url=database_url)
        elif data_dir is not None:
            Path(data_dir).mkdir(parents=True, exist_ok=True)
            sqlite_path = (Path(data_dir) / "erflow_action_queue.db").resolve().as_posix()
            self._db_config = get_database_config(explicit_url=f"sqlite:///{sqlite_path}")
        else:
            self._db_config = get_database_config()

        self._engine = build_engine(self._db_config)
        self._session_factory = create_session_factory(self._engine)
        if auto_create_tables:
            try:
                init_database_schema(self._engine)
            except DatabaseUnavailableError:
                logger.warning("Database unavailable during initial schema check; will retry per request.")

    def check_health(self) -> Dict[str, Any]:
        """Return safe database health status without exposing connection credentials."""
        return {
            "dialect": "postgresql" if self._db_config.is_postgres else "sqlite",
            "connected": check_database_health(self._engine),
            "pool_size": self._db_config.pool_size if self._db_config.is_postgres else None,
        }

    def _load_item_orm(
        self,
        session: Session,
        action_id: str,
        *,
        for_update: bool = False,
    ) -> Optional[ActionItemORM]:
        stmt = (
            select(ActionItemORM)
            .where(ActionItemORM.id == action_id)
            .options(
                selectinload(ActionItemORM.audit_events),
                selectinload(ActionItemORM.status_history_entries),
            )
            .execution_options(populate_existing=True)
        )
        if for_update and self._db_config.is_postgres:
            stmt = stmt.with_for_update()
        return session.execute(stmt).scalar_one_or_none()

    def _ensure_user_reference(
        self,
        session: Session,
        user_id: Optional[str],
        username: Optional[str] = None,
    ) -> Optional[str]:
        if not user_id or not str(user_id).strip():
            return None
        uid = str(user_id).strip()
        existing = session.get(UserReferenceORM, uid)
        if existing is None:
            uname = (username or uid).strip()
            existing_by_name = session.execute(
                select(UserReferenceORM).where(UserReferenceORM.username == uname)
            ).scalar_one_or_none()
            if existing_by_name is not None:
                return existing_by_name.id
            session.add(
                UserReferenceORM(
                    id=uid,
                    username=uname,
                    display_name=username or uid,
                    is_active=True,
                    created_at=_utc_now(),
                )
            )
            session.flush()
        return uid

    def list_actions(self) -> List[ActionItem]:
        """Load all persisted action items cleanly via database query."""
        with session_scope(self._session_factory) as session:
            rows = (
                session.execute(
                    select(ActionItemORM)
                    .options(
                        selectinload(ActionItemORM.audit_events),
                        selectinload(ActionItemORM.status_history_entries),
                    )
                    .order_by(ActionItemORM.created_at.desc(), ActionItemORM.id.asc())
                )
                .scalars()
                .all()
            )
            return [_orm_to_action_item(r) for r in rows]

    @property
    def _actions(self) -> Dict[str, ActionItem]:
        """Backward-compatible read snapshot for legacy callers; writes go strictly through DB."""
        return {item.id: item for item in self.list_actions()}

    @_actions.setter
    def _actions(self, value: Dict[str, ActionItem]) -> None:
        if isinstance(value, dict) and len(value) == 0:
            self.clear_actions()

    def clear_actions(self) -> None:
        """Delete all action queue items cleanly within a transaction (primarily for test isolation)."""
        with session_scope(self._session_factory) as session:
            session.query(ActionIdempotencyRecordORM).delete()
            session.query(ActionAuditEventORM).delete()
            session.query(ActionStatusHistoryORM).delete()
            session.query(ActionItemORM).delete()

    def get_action_statuses(self) -> Dict[str, str]:
        """Return lightweight {action_id: status} map without loading full audit payloads."""
        try:
            with session_scope(self._session_factory) as session:
                rows = session.execute(select(ActionItemORM.id, ActionItemORM.status)).all()
                return {row_id: str(row_status) for row_id, row_status in rows}
        except DatabaseUnavailableError as exc:
            logger.warning("Could not query action statuses for orchestrator prioritization: %s", exc)
            return {}

    def create_action(
        self,
        req: CreateActionRequest,
        *,
        actor_user: Optional[Any] = None,
        facility_id: Optional[str] = None,
    ) -> Tuple[ActionItem, bool]:
        """
        Create an operational action item transactionally with idempotency protection.
        Returns `(ActionItem, created_new_bool)`.
        """
        now = _utc_now()
        action_id = (req.id or f"act-{uuid.uuid4().hex[:10]}").strip()
        target_facility = (facility_id or getattr(req, "facility_id", None) or "default-ed").strip()
        actor_label = (getattr(actor_user, "full_name", None) or getattr(actor_user, "email", None)) if actor_user is not None else None
        actor_uid = getattr(actor_user, "id", None) if actor_user is not None else None
        req_hash = _hash_payload({**req.model_dump(exclude={"idempotency_key"}), "facility_id": target_facility})

        try:
            with session_scope(self._session_factory) as session:
                if req.idempotency_key:
                    existing_idem = session.execute(
                        select(ActionIdempotencyRecordORM).where(
                            ActionIdempotencyRecordORM.idempotency_key == req.idempotency_key,
                            ActionIdempotencyRecordORM.operation == "CREATE_ACTION",
                        )
                    ).scalar_one_or_none()
                    if existing_idem is not None:
                        if existing_idem.request_hash != req_hash:
                            raise IdempotencyConflictError(
                                f"Idempotency key '{req.idempotency_key}' already used with a different action payload."
                            )
                        existing_item = self._load_item_orm(session, existing_idem.action_id)
                        if existing_item is not None:
                            return _orm_to_action_item(existing_item), False

                existing_by_id = self._load_item_orm(session, action_id)
                if existing_by_id is not None:
                    raise DuplicateActionError(f"Action '{action_id}' already exists.")

                assigned_uid = self._ensure_user_reference(session, req.assigned_user_id, req.assigned_to)
                creator_uid = self._ensure_user_reference(session, actor_uid, getattr(actor_user, "email", None) if actor_user is not None else None)
                item_orm = ActionItemORM(
                    id=action_id,
                    facility_id=target_facility,
                    category=req.category,
                    title=req.title,
                    recommendation=req.recommendation,
                    priority=req.priority.upper().strip(),
                    status=ActionStatus.NEW.value,
                    due_time=req.due_time,
                    assigned_to=req.assigned_to,
                    assigned_user_id=assigned_uid,
                    created_by=actor_label,
                    created_by_user_id=creator_uid,
                    updated_by=actor_label,
                    updated_by_user_id=creator_uid,
                    contributing_factors=list(req.contributing_factors or []),
                    contributing_signals=list(req.contributing_signals or []),
                    source_prediction=req.source_prediction,
                    urgency=req.urgency,
                    reason=req.reason,
                    idempotency_key=req.idempotency_key,
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
                session.add(item_orm)
                session.flush()

                session.add(
                    ActionStatusHistoryORM(
                        action_id=action_id,
                        previous_status=None,
                        new_status=ActionStatus.NEW.value,
                        changed_by=actor_label,
                        changed_by_user_id=creator_uid,
                        assigned_to=req.assigned_to,
                        changed_at=now,
                    )
                )
                session.add(
                    ActionAuditEventORM(
                        action_id=action_id,
                        event_type="ACTION_CREATED",
                        event_timestamp=now,
                        actor=actor_label or req.assigned_to,
                        actor_user_id=creator_uid,
                        new_priority=item_orm.priority,
                        new_status=ActionStatus.NEW.value,
                        details=f"Action created with {item_orm.priority} priority.",
                    )
                )
                if req.idempotency_key:
                    session.add(
                        ActionIdempotencyRecordORM(
                            idempotency_key=req.idempotency_key,
                            operation="CREATE_ACTION",
                            action_id=action_id,
                            request_hash=req_hash,
                            created_at=now,
                        )
                    )
                session.flush()
                reloaded = self._load_item_orm(session, action_id)
                return _orm_to_action_item(reloaded), True
        except IntegrityError as exc:
            raise DuplicateActionError(f"Duplicate action or idempotency constraint violated for '{action_id}'.") from exc

    def get_action_by_id(self, action_id: str) -> Optional[ActionItem]:
        with session_scope(self._session_factory) as session:
            row = self._load_item_orm(session, action_id)
            return _orm_to_action_item(row) if row is not None else None

    def sync_with_orchestrator(
        self,
        orch_res: OrchestratorResponse,
        *,
        facility_id: str = "default-ed",
        actor_user: Optional[Any] = None,
    ) -> List[ActionItem]:
        """
        Syncs recommended actions from Orchestrator response into PostgreSQL transactionally.
        Preserves existing task status (ACKNOWLEDGED, MONITORING, COMPLETED) for previously created actions.
        """
        now = _utc_now()
        with session_scope(self._session_factory) as session:
            for rec in orch_res.recommended_actions:
                action_id = rec.id
                if rec.source_prediction:
                    source_pred = rec.source_prediction
                elif rec.category == "BED CAPACITY":
                    source_pred = "Supervised XGBoost Classifier (Crowding Risk)"
                elif rec.category in ("TRIAGE CAPACITY", "WAITING QUEUE"):
                    source_pred = "Supervised XGBoost Regressor (Wait Time)"
                elif rec.category == "STAFFING":
                    source_pred = "HospitalState Staff Ratio Analysis"
                elif rec.category in ("ARRIVAL PRESSURE", "SURGE"):
                    source_pred = "Hybrid K-Means and Statistical Surge Detector"
                elif rec.category == "FLOW":
                    source_pred = "2-Layer Keras LSTM Neural Network"
                else:
                    source_pred = "Unified Multi-Model Operational Engine"

                factor_strings = [
                    f"{f.name} (+{f.contribution_score:.0f}%)" if f.contribution_score > 0 else f.name
                    for f in rec.contributing_factors
                ] or ["Live Operational Telemetry"]
                signals_list = list(getattr(rec, "contributing_signals", None) or [])
                due_iso = (now + timedelta(minutes=rec.due_in_minutes)).strftime("%I:%M %p")
                expl_dict = rec.explanation_detail.model_dump() if rec.explanation_detail else None

                existing = self._load_item_orm(session, action_id, for_update=True)
                if existing is not None:
                    cond_changed = existing.condition_changed_since_ack
                    cond_summary = existing.condition_change_summary
                    if existing.status in (ActionStatus.ACKNOWLEDGED.value, ActionStatus.MONITORING.value):
                        if existing.priority != rec.priority or rec.escalation_detected:
                            cond_changed = True
                            cond_summary = (
                                f"Operational severity updated from {existing.priority} to {rec.priority} "
                                f"({rec.issue_trend})"
                            )
                            session.add(
                                ActionAuditEventORM(
                                    action_id=action_id,
                                    event_type="UNDERLYING_CONDITION_CHANGED",
                                    event_timestamp=now,
                                    previous_priority=existing.priority,
                                    new_priority=rec.priority,
                                    details=cond_summary,
                                    metadata_json={
                                        "issue_trend": rec.issue_trend,
                                        "escalation_detected": rec.escalation_detected,
                                    },
                                )
                            )

                    current_version = int(existing.version or 1)
                    upd = (
                        update(ActionItemORM)
                        .where(ActionItemORM.id == action_id, ActionItemORM.version == current_version)
                        .values(
                            title=rec.title,
                            recommendation=rec.recommended_action,
                            priority=rec.priority,
                            contributing_factors=factor_strings,
                            contributing_signals=signals_list,
                            source_prediction=source_pred,
                            urgency=rec.urgency,
                            reason=rec.reason,
                            explanation_detail=expl_dict,
                            priority_score=rec.priority_score,
                            model_confidence=rec.model_confidence,
                            issue_trend=rec.issue_trend,
                            escalation_detected=rec.escalation_detected,
                            requires_human_confirmation_to_resolve=rec.requires_human_confirmation_to_resolve,
                            historical_occurrence_count=rec.historical_occurrence_count,
                            condition_changed_since_ack=cond_changed,
                            condition_change_summary=cond_summary,
                            version=current_version + 1,
                            updated_at=now,
                        )
                    )
                    res = session.execute(upd)
                    if res.rowcount != 1:
                        raise OptimisticLockError(f"Concurrent update conflict syncing action '{action_id}'.")
                else:
                    actor_label = (getattr(actor_user, "full_name", None) or getattr(actor_user, "email", None)) if actor_user is not None else None
                    creator_uid = self._ensure_user_reference(
                        session,
                        getattr(actor_user, "id", None) if actor_user is not None else None,
                        getattr(actor_user, "email", None) if actor_user is not None else None,
                    )
                    new_orm = ActionItemORM(
                        id=action_id,
                        facility_id=facility_id,
                        category=rec.category,
                        title=rec.title,
                        recommendation=rec.recommended_action,
                        priority=rec.priority,
                        status=ActionStatus.NEW.value,
                        due_time=due_iso,
                        created_by=actor_label,
                        created_by_user_id=creator_uid,
                        updated_by=actor_label,
                        updated_by_user_id=creator_uid,
                        contributing_factors=factor_strings,
                        contributing_signals=signals_list,
                        source_prediction=source_pred,
                        urgency=rec.urgency,
                        reason=rec.reason,
                        explanation_detail=expl_dict,
                        priority_score=rec.priority_score,
                        model_confidence=rec.model_confidence,
                        issue_trend=rec.issue_trend,
                        escalation_detected=rec.escalation_detected,
                        requires_human_confirmation_to_resolve=rec.requires_human_confirmation_to_resolve,
                        historical_occurrence_count=rec.historical_occurrence_count,
                        version=1,
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(new_orm)
                    session.flush()
                    session.add(
                        ActionStatusHistoryORM(
                            action_id=action_id,
                            previous_status=None,
                            new_status=ActionStatus.NEW.value,
                            changed_at=now,
                        )
                    )
                    session.add(
                        ActionAuditEventORM(
                            action_id=action_id,
                            event_type="ACTION_DETECTED",
                            event_timestamp=now,
                            new_priority=rec.priority,
                            new_status=ActionStatus.NEW.value,
                            details=f"Issue detected with {rec.priority} priority by {source_pred}",
                            metadata_json={"priority": rec.priority},
                        )
                    )

            session.flush()
            session.expire_all()
            rows = (
                session.execute(
                    select(ActionItemORM)
                    .options(
                        selectinload(ActionItemORM.audit_events),
                        selectinload(ActionItemORM.status_history_entries),
                    )
                    .order_by(ActionItemORM.created_at.desc(), ActionItemORM.id.asc())
                )
                .scalars()
                .all()
            )
            return [_orm_to_action_item(r) for r in rows]

    def get_action_queue(
        self,
        hospital_state: Optional[HospitalState] = None,
        filter_status: str = "ALL",
        overview: Optional[Any] = None,
        *,
        priority: Optional[str] = None,
        assigned_to: Optional[str] = None,
        facility_ids: Optional[List[str]] = None,
        facility_id: Optional[str] = None,
        actor_user: Optional[Any] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> ActionQueueResponse:
        """
        Retrieves action queue with SQL filtering, facility isolation, pagination, and summary metrics.
        Executes orchestrator sync if hospital_state is provided or DB queue is empty.
        """
        target_fac = (
            facility_id
            or (getattr(hospital_state, "facility_id", None) if hospital_state is not None else None)
            or "default-ed"
        )
        if hospital_state is not None:
            from .orchestrator_service import orchestrator_service
            orch_res = orchestrator_service.analyze_operations(hospital_state, overview=overview)
            self.sync_with_orchestrator(orch_res, facility_id=target_fac, actor_user=actor_user)
        else:
            with session_scope(self._session_factory) as session:
                total_existing = session.execute(select(func.count(ActionItemORM.id))).scalar_one()
            if total_existing == 0:
                from .orchestrator_service import orchestrator_service
                orch_res = orchestrator_service.analyze_operations(HospitalState(), overview=overview)
                self.sync_with_orchestrator(orch_res, facility_id=target_fac, actor_user=actor_user)

        filter_upper = (filter_status or "ALL").upper().strip()
        if filter_upper not in {"HIGH PRIORITY", "NEW", "ACKNOWLEDGED", "MONITORING", "COMPLETED"}:
            filter_upper = "ALL"

        with session_scope(self._session_factory) as session:
            base_conditions = []
            if facility_ids is not None:
                if not facility_ids:
                    base_conditions.append(ActionItemORM.facility_id == "__none__")
                else:
                    base_conditions.append(ActionItemORM.facility_id.in_(facility_ids))
            elif facility_id:
                base_conditions.append(ActionItemORM.facility_id == facility_id)

            # Summary counts scoped to accessible facilities
            total_cnt = int(session.execute(select(func.count(ActionItemORM.id)).where(*base_conditions)).scalar_one() or 0)
            open_cnt = int(
                session.execute(
                    select(func.count(ActionItemORM.id)).where(*base_conditions, ActionItemORM.status != ActionStatus.COMPLETED.value)
                ).scalar_one()
                or 0
            )
            high_cnt = int(
                session.execute(
                    select(func.count(ActionItemORM.id)).where(*base_conditions, ActionItemORM.priority.in_(["HIGH", "CRITICAL"]))
                ).scalar_one()
                or 0
            )
            completed_cnt = int(
                session.execute(
                    select(func.count(ActionItemORM.id)).where(*base_conditions, ActionItemORM.status == ActionStatus.COMPLETED.value)
                ).scalar_one()
                or 0
            )

            # Build filtered query
            conditions = list(base_conditions)
            if filter_upper == "HIGH PRIORITY":
                conditions.append(ActionItemORM.priority.in_(["HIGH", "CRITICAL"]))
            elif filter_upper in {"NEW", "ACKNOWLEDGED", "MONITORING", "COMPLETED"}:
                conditions.append(ActionItemORM.status == filter_upper)

            if priority and priority.strip():
                conditions.append(ActionItemORM.priority == priority.strip().upper())
            if assigned_to and assigned_to.strip():
                conditions.append(ActionItemORM.assigned_to == assigned_to.strip())

            count_stmt = select(func.count(ActionItemORM.id))
            data_stmt = (
                select(ActionItemORM)
                .options(
                    selectinload(ActionItemORM.audit_events),
                    selectinload(ActionItemORM.status_history_entries),
                )
                .order_by(ActionItemORM.created_at.desc(), ActionItemORM.id.asc())
            )
            if conditions:
                count_stmt = count_stmt.where(*conditions)
                data_stmt = data_stmt.where(*conditions)

            total_filtered = int(session.execute(count_stmt).scalar_one() or 0)
            total_pages = max(1, math.ceil(total_filtered / page_size)) if total_filtered > 0 else 1
            offset = (page - 1) * page_size

            rows = session.execute(data_stmt.offset(offset).limit(page_size)).scalars().all()
            items = [_orm_to_action_item(r) for r in rows]

        summary = ActionSummary(
            open_actions=open_cnt,
            high_priority=high_cnt,
            completed=completed_cnt,
            total_actions=total_cnt,
        )

        return ActionQueueResponse(
            summary=summary,
            actions=items,
            filter_applied=filter_upper,
            page=page,
            page_size=page_size,
            total_filtered=total_filtered,
            total_pages=total_pages,
            has_next=(page < total_pages),
            timestamp=_format_iso(_utc_now()),
        )

    def update_action_status(
        self,
        action_id: str,
        new_status: ActionStatus,
        response_option: Optional[str] = None,
        notes: Optional[str] = None,
        acknowledged_at: Optional[str] = None,
        acknowledged_by: Optional[str] = None,
        resolved_at: Optional[str] = None,
        resolution_notes: Optional[str] = None,
        resolved_by: Optional[str] = None,
        assigned_to: Optional[str] = None,
        assigned_user_id: Optional[str] = None,
        expected_version: Optional[int] = None,
        idempotency_key: Optional[str] = None,
        extra_data: Optional[Dict[str, Any]] = None,
        actor_user: Optional[Any] = None,
    ) -> ActionItem:
        """
        Transactionally updates an action item's status, assignment, and lifecycle metadata
        with row-level locking, optimistic version verification, and idempotency protection.
        """
        now = _utc_now()
        extra_data = extra_data or {}
        target_status = ActionStatus(new_status)
        req_hash = _hash_payload({
            "action_id": action_id,
            "status": target_status.value,
            "response_option": response_option,
            "notes": notes,
            "acknowledged_at": acknowledged_at,
            "acknowledged_by": acknowledged_by,
            "resolved_at": resolved_at,
            "resolution_notes": resolution_notes,
            "resolved_by": resolved_by,
            "assigned_to": assigned_to,
        })

        with session_scope(self._session_factory) as session:
            if idempotency_key:
                existing_idem = session.execute(
                    select(ActionIdempotencyRecordORM).where(
                        ActionIdempotencyRecordORM.idempotency_key == idempotency_key,
                        ActionIdempotencyRecordORM.operation == "UPDATE_STATUS",
                    )
                ).scalar_one_or_none()
                if existing_idem is not None:
                    if existing_idem.request_hash != req_hash:
                        raise IdempotencyConflictError(
                            f"Idempotency key '{idempotency_key}' conflicts with a different status update."
                        )
                    existing_item = self._load_item_orm(session, existing_idem.action_id)
                    if existing_item is not None:
                        return _orm_to_action_item(existing_item)

            row = self._load_item_orm(session, action_id, for_update=True)
            if row is None:
                # Prefix/substring fallback search preserving existing behavior
                candidates = session.execute(select(ActionItemORM.id)).scalars().all()
                matched = next((cid for cid in candidates if action_id in cid or cid in action_id), None)
                if matched:
                    action_id = matched
                    row = self._load_item_orm(session, action_id, for_update=True)
                else:
                    # Seed default orchestrator recommendations if store is completely empty
                    if not candidates:
                        from .orchestrator_service import orchestrator_service
                        orch_res = orchestrator_service.analyze_operations(HospitalState())
                        session.commit()
                        self.sync_with_orchestrator(orch_res)
                        row = self._load_item_orm(session, action_id, for_update=True)

            if row is None:
                # Create on-demand operational action matching existing API contract
                row = ActionItemORM(
                    id=action_id,
                    category=extra_data.get("category") or "OPERATIONAL ISSUE",
                    title=extra_data.get("title") or f"Operational Action {action_id}",
                    recommendation=extra_data.get("recommendation") or "Review operational parameters",
                    priority=extra_data.get("priority") or "HIGH",
                    status=ActionStatus.NEW.value,
                    due_time=extra_data.get("due_time") or "In 30 mins",
                    contributing_factors=["Telemetry Load"],
                    contributing_signals=[],
                    source_prediction="ED Command Orchestrator",
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                session.flush()
                session.add(
                    ActionAuditEventORM(
                        action_id=action_id,
                        event_type="ACTION_CREATED_ON_DEMAND",
                        event_timestamp=now,
                        details=f"Created via status update request for '{action_id}'.",
                    )
                )
                session.flush()
                row = self._load_item_orm(session, action_id, for_update=True)

            current_version = int(row.version or 1)
            if expected_version is not None and current_version != expected_version:
                raise OptimisticLockError(
                    f"Action '{action_id}' was modified concurrently (expected version {expected_version}, actual {current_version})."
                )

            prev_status = row.status
            trusted_actor_label = (
                (getattr(actor_user, "full_name", None) or getattr(actor_user, "email", None))
                if actor_user is not None
                else None
            )
            trusted_actor_uid = (
                self._ensure_user_reference(
                    session,
                    getattr(actor_user, "id", None),
                    getattr(actor_user, "email", None),
                )
                if actor_user is not None
                else None
            )

            updates: Dict[str, Any] = {
                "status": target_status.value,
                "version": current_version + 1,
                "updated_at": now,
            }
            if trusted_actor_label:
                updates["updated_by"] = trusted_actor_label
                updates["updated_by_user_id"] = trusted_actor_uid

            if extra_data.get("title") and not row.title:
                updates["title"] = extra_data["title"]
            if extra_data.get("category") and not row.category:
                updates["category"] = extra_data["category"]
            if extra_data.get("recommendation") and not row.recommendation:
                updates["recommendation"] = extra_data["recommendation"]

            if assigned_to is not None:
                updates["assigned_to"] = assigned_to
            if assigned_user_id is not None:
                updates["assigned_user_id"] = self._ensure_user_reference(
                    session, assigned_user_id, assigned_to
                )

            actor_label: Optional[str] = trusted_actor_label or assigned_to

            if target_status == ActionStatus.ACKNOWLEDGED:
                ack_dt = parse_iso_datetime(acknowledged_at, default=row.acknowledged_at or now)
                updates["response_option"] = response_option or row.response_option or "Action Planned"
                if notes is not None:
                    updates["notes"] = notes
                updates["acknowledged_at"] = ack_dt
                # Never trust client-supplied acknowledged_by when authenticated actor is present
                effective_ack_by = trusted_actor_label or acknowledged_by
                if effective_ack_by:
                    updates["acknowledged_by"] = effective_ack_by
                    actor_label = effective_ack_by
                if trusted_actor_uid:
                    updates["acknowledged_by_user_id"] = trusted_actor_uid
                updates["condition_changed_since_ack"] = False
                updates["condition_change_summary"] = None

                session.add(
                    ActionAuditEventORM(
                        action_id=action_id,
                        event_type="ACTION_ACKNOWLEDGED",
                        event_timestamp=ack_dt,
                        actor=effective_ack_by or row.acknowledged_by,
                        actor_user_id=trusted_actor_uid,
                        previous_status=prev_status,
                        new_status=target_status.value,
                        metadata_json={
                            "response_option": updates["response_option"],
                            "notes": updates.get("notes", row.notes),
                            "acknowledged_by": effective_ack_by or row.acknowledged_by,
                        },
                    )
                )

            elif target_status == ActionStatus.COMPLETED:
                res_dt = parse_iso_datetime(resolved_at, default=now)
                res_notes_val = resolution_notes or notes or row.resolution_notes or "Marked resolved by command staff."
                updates["resolved_at"] = res_dt
                updates["resolution_notes"] = res_notes_val
                # Never trust client-supplied resolved_by when authenticated actor is present
                effective_res_by = trusted_actor_label or resolved_by
                if effective_res_by:
                    updates["resolved_by"] = effective_res_by
                    actor_label = effective_res_by
                if trusted_actor_uid:
                    updates["resolved_by_user_id"] = trusted_actor_uid

                session.add(
                    ActionAuditEventORM(
                        action_id=action_id,
                        event_type="ACTION_RESOLVED",
                        event_timestamp=res_dt,
                        actor=effective_res_by or row.resolved_by,
                        actor_user_id=trusted_actor_uid,
                        previous_status=prev_status,
                        new_status=target_status.value,
                        metadata_json={
                            "resolution_notes": res_notes_val,
                            "resolved_by": effective_res_by or row.resolved_by,
                        },
                    )
                )

            elif target_status == ActionStatus.NEW and prev_status == ActionStatus.COMPLETED.value:
                session.add(
                    ActionAuditEventORM(
                        action_id=action_id,
                        event_type="ACTION_REOPENED",
                        event_timestamp=now,
                        actor=actor_label,
                        previous_status=prev_status,
                        new_status=target_status.value,
                        details="Operational action reopened for continued monitoring.",
                    )
                )

            if assigned_to is not None and assigned_to != row.assigned_to:
                session.add(
                    ActionAuditEventORM(
                        action_id=action_id,
                        event_type="ACTION_ASSIGNED",
                        event_timestamp=now,
                        actor=assigned_to,
                        details=f"Assigned operational owner to '{assigned_to}'.",
                        metadata_json={"assigned_to": assigned_to},
                    )
                )

            if prev_status != target_status.value:
                session.add(
                    ActionStatusHistoryORM(
                        action_id=action_id,
                        previous_status=prev_status,
                        new_status=target_status.value,
                        changed_by=actor_label,
                        assigned_to=updates.get("assigned_to", row.assigned_to),
                        response_option=updates.get("response_option", row.response_option),
                        notes=updates.get("notes", updates.get("resolution_notes", notes)),
                        changed_at=now,
                    )
                )

            atomic_res = session.execute(
                update(ActionItemORM)
                .where(ActionItemORM.id == action_id, ActionItemORM.version == current_version)
                .values(**updates)
            )
            if atomic_res.rowcount != 1:
                raise OptimisticLockError(
                    f"Action '{action_id}' failed optimistic concurrency check on version {current_version}."
                )

            if idempotency_key:
                session.add(
                    ActionIdempotencyRecordORM(
                        idempotency_key=idempotency_key,
                        operation="UPDATE_STATUS",
                        action_id=action_id,
                        request_hash=req_hash,
                        created_at=now,
                    )
                )

            session.flush()
            session.expire_all()
            updated_row = self._load_item_orm(session, action_id)
            logger.info(
                "Action '%s' updated status '%s' -> '%s' (version %s -> %s)",
                action_id,
                prev_status,
                target_status.value,
                current_version,
                current_version + 1,
            )
            return _orm_to_action_item(updated_row)


action_queue_service = EDActionQueueService()
