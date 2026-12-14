"""Safe, idempotent, verified migration utility from JSON action_queue_store to PostgreSQL/SQLAlchemy."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..db.config import DatabaseConfig, get_database_config, sanitize_database_url
from ..db.models import (
    ActionAuditEventORM,
    ActionItemORM,
    ActionStatusHistoryORM,
    UserReferenceORM,
)
from ..db.session import build_engine, create_session_factory, init_database_schema, session_scope
from ..schemas.action_queue import ActionItem
from ..services.action_queue_service import _format_iso, parse_iso_datetime

logger = logging.getLogger("erflow.migrate_action_queue")

DEFAULT_JSON_PATH = Path(__file__).resolve().parent.parent / "data" / "action_queue_store.json"


@dataclass
class MigrationReport:
    source_path: str
    database_dialect: str
    database_target: str
    dry_run: bool
    total_records: int = 0
    migrated_count: int = 0
    skipped_existing_count: int = 0
    updated_count: int = 0
    invalid_count: int = 0
    audit_events_imported: int = 0
    status_history_imported: int = 0
    skipped_records: List[Dict[str, str]] = field(default_factory=list)
    verification: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_path": self.source_path,
            "database_dialect": self.database_dialect,
            "database_target": self.database_target,
            "dry_run": self.dry_run,
            "total_records": self.total_records,
            "migrated_count": self.migrated_count,
            "skipped_existing_count": self.skipped_existing_count,
            "updated_count": self.updated_count,
            "invalid_count": self.invalid_count,
            "audit_events_imported": self.audit_events_imported,
            "status_history_imported": self.status_history_imported,
            "skipped_records": self.skipped_records,
            "verification": self.verification,
        }


def _load_raw_json_records(json_path: Path) -> List[Tuple[str, Any]]:
    if not json_path.exists():
        raise FileNotFoundError(f"Action queue JSON store not found: {json_path}")

    with json_path.open("r", encoding="utf-8") as fh:
        raw_payload = json.load(fh)

    if isinstance(raw_payload, dict):
        if "actions" in raw_payload and isinstance(raw_payload["actions"], list):
            return [
                (str(item.get("id") or f"index-{idx}"), item)
                for idx, item in enumerate(raw_payload["actions"])
            ]
        return [(str(key), val) for key, val in raw_payload.items()]
    if isinstance(raw_payload, list):
        return [
            (str(item.get("id") if isinstance(item, dict) and item.get("id") else f"index-{idx}"), item)
            for idx, item in enumerate(raw_payload)
        ]
    raise ValueError(f"Unsupported JSON root structure in {json_path}: expected dict or list")


def _validate_record(raw_key: str, raw_item: Any) -> ActionItem:
    if not isinstance(raw_item, dict):
        raise ValueError("Record must be a JSON object")
    candidate = dict(raw_item)
    if not candidate.get("id"):
        candidate["id"] = raw_key
    return ActionItem(**candidate)


def _get_or_create_user_id(session, actor: Optional[str]) -> Optional[str]:
    if not actor or not str(actor).strip():
        return None
    username = str(actor).strip()[:128]
    existing = session.scalar(select(UserReferenceORM).where(UserReferenceORM.username == username))
    if existing is not None:
        return existing.id
    digest = hashlib.sha256(username.encode("utf-8")).hexdigest()[:12]
    user = UserReferenceORM(
        id=f"usr-{digest}",
        username=username,
        display_name=username,
        role="ED_STAFF",
    )
    session.add(user)
    session.flush()
    return user.id


def _build_audit_and_status_rows(
    session,
    item: ActionItem,
    created_dt: datetime,
    ack_dt: Optional[datetime],
    resolved_dt: Optional[datetime],
) -> Tuple[List[ActionAuditEventORM], List[ActionStatusHistoryORM]]:
    known_keys = {
        "timestamp",
        "event",
        "actor",
        "previous_priority",
        "new_priority",
        "previous_status",
        "new_status",
        "details",
    }
    audit_rows: List[ActionAuditEventORM] = []
    status_rows: List[ActionStatusHistoryORM] = []

    raw_audit = list(item.audit_history or [])
    for entry in raw_audit:
        if not isinstance(entry, dict):
            continue
        ev_ts = parse_iso_datetime(entry.get("timestamp"), default=created_dt) or created_dt
        actor = entry.get("actor")
        actor_uid = _get_or_create_user_id(session, actor)
        extra_meta = {k: v for k, v in entry.items() if k not in known_keys}
        audit_rows.append(
            ActionAuditEventORM(
                action_id=item.id,
                event_type=str(entry.get("event") or "EVENT"),
                event_timestamp=ev_ts,
                actor=actor,
                actor_user_id=actor_uid,
                previous_priority=entry.get("previous_priority"),
                new_priority=entry.get("new_priority"),
                previous_status=entry.get("previous_status"),
                new_status=entry.get("new_status"),
                details=entry.get("details"),
                metadata_json=extra_meta or None,
            )
        )

    raw_status_hist = list(getattr(item, "status_history", None) or [])
    if raw_status_hist:
        for sh in raw_status_hist:
            if not isinstance(sh, dict):
                continue
            changed_by = sh.get("changed_by")
            status_rows.append(
                ActionStatusHistoryORM(
                    action_id=item.id,
                    previous_status=sh.get("previous_status"),
                    new_status=str(sh.get("new_status") or item.status.value),
                    changed_by=changed_by,
                    changed_by_user_id=_get_or_create_user_id(session, changed_by),
                    assigned_to=sh.get("assigned_to"),
                    response_option=sh.get("response_option"),
                    notes=sh.get("notes"),
                    changed_at=parse_iso_datetime(sh.get("changed_at"), default=created_dt) or created_dt,
                )
            )
    else:
        # Derive clean status transitions from lifecycle timestamps & audit trail
        status_rows.append(
            ActionStatusHistoryORM(
                action_id=item.id,
                previous_status=None,
                new_status="NEW",
                changed_by="MIGRATION",
                changed_at=created_dt,
            )
        )
        seen_statuses = {"NEW"}
        for ev in audit_rows:
            if ev.new_status and ev.new_status not in seen_statuses:
                status_rows.append(
                    ActionStatusHistoryORM(
                        action_id=item.id,
                        previous_status=ev.previous_status,
                        new_status=ev.new_status,
                        changed_by=ev.actor,
                        changed_by_user_id=ev.actor_user_id,
                        response_option=item.response_option,
                        notes=ev.details,
                        changed_at=ev.event_timestamp,
                    )
                )
                seen_statuses.add(ev.new_status)
        if item.status.value not in seen_statuses:
            transition_ts = resolved_dt or ack_dt or created_dt
            actor = item.resolved_by or item.acknowledged_by or "MIGRATION"
            status_rows.append(
                ActionStatusHistoryORM(
                    action_id=item.id,
                    previous_status="ACKNOWLEDGED" if item.status.value in {"MONITORING", "COMPLETED"} else "NEW",
                    new_status=item.status.value,
                    changed_by=actor,
                    changed_by_user_id=_get_or_create_user_id(session, actor),
                    assigned_to=item.assigned_to,
                    response_option=item.response_option,
                    notes=item.resolution_notes or item.notes,
                    changed_at=transition_ts,
                )
            )

    return audit_rows, status_rows


def verify_json_migration(
    json_path: Path = DEFAULT_JSON_PATH,
    database_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Verifies every valid JSON action item exists in the target database with matching
    status, priority, UTC timestamps, notes, actors, and audit event count.
    Never modifies the source JSON file.
    """
    raw_records = _load_raw_json_records(Path(json_path))
    db_config: DatabaseConfig = get_database_config(explicit_url=database_url)
    engine = build_engine(db_config)
    session_factory = create_session_factory(engine)

    valid_items: List[ActionItem] = []
    skipped_invalid: List[Dict[str, str]] = []
    for raw_key, raw_val in raw_records:
        try:
            valid_items.append(_validate_record(raw_key, raw_val))
        except Exception as exc:
            skipped_invalid.append({"id": raw_key, "error": str(exc)})

    try:
        mismatches: List[Dict[str, Any]] = []
        missing_ids: List[str] = []
        verified_count = 0

        with session_scope(session_factory) as session:
            rows = session.scalars(
                select(ActionItemORM).options(selectinload(ActionItemORM.audit_events))
            ).all()
            db_by_id = {row.id: row for row in rows}

            for expected in valid_items:
                actual = db_by_id.get(expected.id)
                if actual is None:
                    missing_ids.append(expected.id)
                    continue

                item_diffs: List[str] = []
                if actual.status != expected.status.value:
                    item_diffs.append(f"status: db={actual.status} vs json={expected.status.value}")
                if actual.priority != expected.priority:
                    item_diffs.append(f"priority: db={actual.priority} vs json={expected.priority}")
                if actual.title != expected.title:
                    item_diffs.append("title mismatch")
                if actual.recommendation != expected.recommendation:
                    item_diffs.append("recommendation mismatch")
                if (actual.response_option or None) != (expected.response_option or None):
                    item_diffs.append("response_option mismatch")
                if (actual.notes or None) != (expected.notes or None):
                    item_diffs.append("notes mismatch")
                if (actual.resolution_notes or None) != (expected.resolution_notes or None):
                    item_diffs.append("resolution_notes mismatch")
                if (actual.acknowledged_by or None) != (expected.acknowledged_by or None):
                    item_diffs.append("acknowledged_by mismatch")
                if (actual.resolved_by or None) != (expected.resolved_by or None):
                    item_diffs.append("resolved_by mismatch")

                for ts_name in ("created_at", "acknowledged_at", "resolved_at"):
                    expected_dt = parse_iso_datetime(getattr(expected, ts_name))
                    actual_dt = getattr(actual, ts_name)
                    if actual_dt is not None:
                        actual_dt = actual_dt.replace(tzinfo=timezone.utc) if actual_dt.tzinfo is None else actual_dt.astimezone(timezone.utc)
                    if expected_dt != actual_dt:
                        item_diffs.append(f"{ts_name}: db={_format_iso(actual_dt)} vs json={_format_iso(expected_dt)}")

                expected_audit_len = len(expected.audit_history or [])
                actual_audit_len = len(actual.audit_events or [])
                if actual_audit_len < expected_audit_len:
                    item_diffs.append(f"audit_events: db={actual_audit_len} < json={expected_audit_len}")

                if item_diffs:
                    mismatches.append({"id": expected.id, "differences": item_diffs})
                else:
                    verified_count += 1

        return {
            "verified": len(missing_ids) == 0 and len(mismatches) == 0,
            "valid_json_records": len(valid_items),
            "verified_records": verified_count,
            "missing_ids": missing_ids,
            "mismatches": mismatches,
            "skipped_invalid_json_records": skipped_invalid,
        }
    finally:
        engine.dispose()


def migrate_json_to_database(
    json_path: Path = DEFAULT_JSON_PATH,
    database_url: Optional[str] = None,
    *,
    dry_run: bool = False,
    overwrite_existing: bool = False,
    verify: bool = True,
) -> MigrationReport:
    """
    Migrates action items from JSON store into PostgreSQL/SQLAlchemy tables inside a transaction.
    Preserves the source JSON file untouched and logs/skips invalid records individually.
    """
    src_path = Path(json_path)
    raw_records = _load_raw_json_records(src_path)
    db_config: DatabaseConfig = get_database_config(explicit_url=database_url)
    engine = build_engine(db_config)
    init_database_schema(engine)
    session_factory = create_session_factory(engine)

    report = MigrationReport(
        source_path=str(src_path),
        database_dialect="postgresql" if db_config.is_postgres else "sqlite",
        database_target=sanitize_database_url(db_config.database_url),
        dry_run=dry_run,
        total_records=len(raw_records),
    )

    try:
        valid_items: List[ActionItem] = []
        for raw_key, raw_val in raw_records:
            try:
                valid_items.append(_validate_record(raw_key, raw_val))
            except Exception as exc:
                report.invalid_count += 1
                report.skipped_records.append({"id": raw_key, "error": str(exc)})
                logger.warning("Skipping invalid JSON action record '%s': %s", raw_key, exc)

        if dry_run:
            with session_scope(session_factory) as session:
                existing_ids = set(session.scalars(select(ActionItemORM.id)).all())
                for item in valid_items:
                    if item.id in existing_ids:
                        if overwrite_existing:
                            report.updated_count += 1
                        else:
                            report.skipped_existing_count += 1
                    else:
                        report.migrated_count += 1
                        report.audit_events_imported += len(item.audit_history or [])
            return report

        with session_scope(session_factory) as session:
            for item in valid_items:
                existing = session.scalar(
                    select(ActionItemORM)
                    .where(ActionItemORM.id == item.id)
                    .options(
                        selectinload(ActionItemORM.audit_events),
                        selectinload(ActionItemORM.status_history_entries),
                    )
                )
                if existing is not None and not overwrite_existing:
                    report.skipped_existing_count += 1
                    continue

                created_dt = parse_iso_datetime(item.created_at) or datetime.now(timezone.utc)
                updated_dt = parse_iso_datetime(item.updated_at) or created_dt
                ack_dt = parse_iso_datetime(item.acknowledged_at)
                resolved_dt = parse_iso_datetime(item.resolved_at)

                assigned_uid = item.assigned_user_id or _get_or_create_user_id(session, item.assigned_to)
                ack_uid = _get_or_create_user_id(session, item.acknowledged_by)
                resolved_uid = _get_or_create_user_id(session, item.resolved_by)

                if existing is None:
                    row = ActionItemORM(
                        id=item.id,
                        category=item.category,
                        title=item.title,
                        recommendation=item.recommendation,
                        priority=item.priority,
                        status=item.status.value,
                        due_time=item.due_time,
                        assigned_to=item.assigned_to,
                        assigned_user_id=assigned_uid,
                        response_option=item.response_option,
                        notes=item.notes,
                        acknowledged_at=ack_dt,
                        acknowledged_by=item.acknowledged_by,
                        acknowledged_by_user_id=ack_uid,
                        resolved_at=resolved_dt,
                        resolution_notes=item.resolution_notes,
                        resolved_by=item.resolved_by,
                        resolved_by_user_id=resolved_uid,
                        contributing_factors=list(item.contributing_factors or []),
                        contributing_signals=list(item.contributing_signals or []),
                        source_prediction=item.source_prediction,
                        urgency=item.urgency,
                        reason=item.reason,
                        explanation_detail=item.explanation_detail,
                        priority_score=item.priority_score,
                        model_confidence=item.model_confidence,
                        issue_trend=item.issue_trend,
                        escalation_detected=bool(item.escalation_detected),
                        requires_human_confirmation_to_resolve=bool(item.requires_human_confirmation_to_resolve),
                        historical_occurrence_count=int(item.historical_occurrence_count or 1),
                        condition_changed_since_ack=bool(item.condition_changed_since_ack),
                        condition_change_summary=item.condition_change_summary,
                        version=int(item.version or 1),
                        idempotency_key=item.idempotency_key,
                        created_at=created_dt,
                        updated_at=updated_dt,
                    )
                    session.add(row)
                    session.flush()
                    report.migrated_count += 1
                else:
                    row = existing
                    row.category = item.category
                    row.title = item.title
                    row.recommendation = item.recommendation
                    row.priority = item.priority
                    row.status = item.status.value
                    row.due_time = item.due_time
                    row.assigned_to = item.assigned_to
                    row.assigned_user_id = assigned_uid
                    row.response_option = item.response_option
                    row.notes = item.notes
                    row.acknowledged_at = ack_dt
                    row.acknowledged_by = item.acknowledged_by
                    row.acknowledged_by_user_id = ack_uid
                    row.resolved_at = resolved_dt
                    row.resolution_notes = item.resolution_notes
                    row.resolved_by = item.resolved_by
                    row.resolved_by_user_id = resolved_uid
                    row.contributing_factors = list(item.contributing_factors or [])
                    row.contributing_signals = list(item.contributing_signals or [])
                    row.source_prediction = item.source_prediction
                    row.urgency = item.urgency
                    row.reason = item.reason
                    row.explanation_detail = item.explanation_detail
                    row.priority_score = item.priority_score
                    row.model_confidence = item.model_confidence
                    row.issue_trend = item.issue_trend
                    row.escalation_detected = bool(item.escalation_detected)
                    row.requires_human_confirmation_to_resolve = bool(item.requires_human_confirmation_to_resolve)
                    row.historical_occurrence_count = int(item.historical_occurrence_count or 1)
                    row.condition_changed_since_ack = bool(item.condition_changed_since_ack)
                    row.condition_change_summary = item.condition_change_summary
                    row.updated_at = updated_dt
                    row.audit_events.clear()
                    row.status_history_entries.clear()
                    session.flush()
                    report.updated_count += 1

                audit_rows, status_rows = _build_audit_and_status_rows(
                    session, item, created_dt, ack_dt, resolved_dt
                )
                for ev in audit_rows:
                    session.add(ev)
                for sh in status_rows:
                    session.add(sh)
                report.audit_events_imported += len(audit_rows)
                report.status_history_imported += len(status_rows)

        if verify:
            report.verification = verify_json_migration(json_path=src_path, database_url=database_url)

        return report
    finally:
        engine.dispose()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Migrate ERFlow action queue records from JSON file store to PostgreSQL/SQLAlchemy."
    )
    parser.add_argument(
        "--json",
        type=Path,
        default=DEFAULT_JSON_PATH,
        help="Path to source action_queue_store.json (never modified or deleted).",
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Optional explicit SQLAlchemy database URL (defaults to DATABASE_URL env or local SQLite fallback).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate JSON records and preview counts without writing to the database.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Update existing action rows matching JSON IDs instead of skipping them.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        default=True,
        help="Verify database rows match JSON source records after migration (default: enabled).",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Run post-migration verification checks only without writing records.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    if args.verify_only:
        verification = verify_json_migration(json_path=args.json, database_url=args.database_url)
        print(json.dumps(verification, indent=2))
        return 0 if verification["verified"] else 1

    report = migrate_json_to_database(
        json_path=args.json,
        database_url=args.database_url,
        dry_run=args.dry_run,
        overwrite_existing=args.overwrite,
        verify=args.verify,
    )
    print(json.dumps(report.to_dict(), indent=2))
    if report.verification and not report.verification.get("verified", False):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
