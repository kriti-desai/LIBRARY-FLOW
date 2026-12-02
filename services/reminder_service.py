"""
Automatic Book Due-Date Reminder & Notification Service for LIBRARY FLOW.

Handles:
- Evaluating active borrowings via existing `LibraryService.build_due_metadata`
- Generating persisted student dashboard notifications (2-day, 1-day, due-today, overdue)
- Optional SMTP email reminders configured via environment variables (no hardcoded secrets)
- Idempotent duplicate prevention across repeated runs and restarts
- Safe background scheduling with duplicate-scheduler protection + CLI/cron entrypoint
"""

from __future__ import annotations

import logging
import os
import smtplib
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Callable, Optional

from services.constants import (
    DEFAULT_OVERDUE_REMINDER_INTERVAL_DAYS,
    DEFAULT_REMINDER_CHECK_INTERVAL_SECONDS,
    DUE_STATUS_DUE_TODAY,
    DUE_STATUS_DUE_SOON,
    DUE_STATUS_OVERDUE,
    REMINDER_STAGE_1_DAY,
    REMINDER_STAGE_2_DAYS,
    REMINDER_STAGE_DUE_TODAY,
    REMINDER_STAGE_OVERDUE,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from services.library_service import LibraryService, parse_iso_datetime
from services.student_service import validate_optional_email

logger = logging.getLogger(__name__)

_SCHEDULER_REGISTRY_LOCK = threading.Lock()
_ACTIVE_SCHEDULERS: dict[str, "ReminderScheduler"] = {}


def _parse_bool_env(raw: Optional[str], default: bool) -> bool:
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class EmailSettings:
    """Optional SMTP configuration loaded from environment or app config."""

    enabled: bool = False
    host: str = ""
    port: int = 587
    username: str = ""
    password: str = ""
    use_tls: bool = True
    from_email: str = ""

    @property
    def is_configured(self) -> bool:
        return bool(self.host.strip() and self.effective_from_email)

    @property
    def is_enabled(self) -> bool:
        return bool(self.enabled and self.is_configured)

    @property
    def effective_from_email(self) -> str:
        raw = self.from_email.strip() or self.username.strip()
        if not raw:
            return ""
        try:
            return validate_optional_email(raw) or ""
        except ValidationError:
            return ""

    def to_safe_status(self) -> dict[str, Any]:
        """Return non-sensitive email status flags for monitoring UI."""
        return {
            "configured": self.is_configured,
            "enabled": self.is_enabled,
            "use_tls": self.use_tls,
        }

    def __repr__(self) -> str:
        return (
            f"EmailSettings(enabled={self.enabled!r}, configured={self.is_configured!r}, "
            f"port={self.port!r}, use_tls={self.use_tls!r})"
        )

    @classmethod
    def from_env(cls) -> "EmailSettings":
        host = os.environ.get("SMTP_HOST", "").strip()
        raw_port = os.environ.get("SMTP_PORT", "587").strip()
        try:
            port = int(raw_port)
        except ValueError:
            port = 587
        username = os.environ.get("SMTP_USERNAME", "").strip()
        password = os.environ.get("SMTP_PASSWORD", "")
        use_tls = _parse_bool_env(os.environ.get("SMTP_USE_TLS"), default=True)
        from_email = os.environ.get("SMTP_FROM_EMAIL", "").strip()
        raw_enabled = os.environ.get("SMTP_ENABLED")
        enabled = _parse_bool_env(raw_enabled, default=bool(host))
        return cls(
            enabled=enabled,
            host=host,
            port=port,
            username=username,
            password=password,
            use_tls=use_tls,
            from_email=from_email,
        )


def send_reminder_email(
    to_email: str,
    subject: str,
    body: str,
    settings: EmailSettings,
    smtp_factory: Optional[Callable[[str, int, int], Any]] = None,
) -> dict[str, str]:
    """
    Deliver a single reminder email via SMTP without exposing credentials in logs or errors.
    """
    if not settings.is_enabled:
        return {"status": "SKIPPED_NOT_CONFIGURED"}

    try:
        clean_recipient = validate_optional_email(to_email)
    except ValidationError:
        return {"status": "SKIPPED_INVALID_EMAIL"}

    if not clean_recipient:
        return {"status": "SKIPPED_NO_EMAIL"}

    msg = EmailMessage()
    msg["From"] = settings.effective_from_email
    msg["To"] = clean_recipient
    msg["Subject"] = subject
    msg.set_content(body)

    factory = smtp_factory or (lambda host, port, timeout: smtplib.SMTP(host, port, timeout=timeout))
    try:
        with factory(settings.host, settings.port, 10) as server:
            if settings.use_tls:
                server.starttls()
            if settings.username and settings.password:
                server.login(settings.username, settings.password)
            server.send_message(msg)
        return {"status": "SENT"}
    except (smtplib.SMTPException, OSError, ValueError, RuntimeError) as exc:
        logger.warning(
            "Reminder email delivery failed (%s); dashboard notification preserved.",
            type(exc).__name__,
        )
        return {"status": "FAILED", "error": type(exc).__name__}


class ReminderService:
    """Evaluates active loans, generates deduplicated notifications, and sends optional emails."""

    def __init__(
        self,
        library_service: LibraryService,
        email_settings: Optional[EmailSettings] = None,
        overdue_interval_days: int = DEFAULT_OVERDUE_REMINDER_INTERVAL_DAYS,
        smtp_factory: Optional[Callable[[str, int, int], Any]] = None,
    ) -> None:
        if (
            isinstance(overdue_interval_days, bool)
            or not isinstance(overdue_interval_days, int)
            or overdue_interval_days < 1
        ):
            raise ValidationError("Overdue reminder interval must be a positive integer (>= 1 day).")
        self.library = library_service
        self.email_settings = email_settings or EmailSettings.from_env()
        self.overdue_interval_days = overdue_interval_days
        self.smtp_factory = smtp_factory

    @staticmethod
    def determine_reminder_stage(due_info: dict[str, Any]) -> Optional[str]:
        """Map existing due-date evaluation status to a reminder stage."""
        status = due_info.get("status")
        days_remaining = due_info.get("days_remaining")
        if status == DUE_STATUS_DUE_SOON:
            if days_remaining == 2:
                return REMINDER_STAGE_2_DAYS
            if days_remaining == 1:
                return REMINDER_STAGE_1_DAY
        elif status == DUE_STATUS_DUE_TODAY:
            return REMINDER_STAGE_DUE_TODAY
        elif status == DUE_STATUS_OVERDUE:
            return REMINDER_STAGE_OVERDUE
        return None

    def _is_duplicate_reminder(
        self,
        allocation_id: str,
        stage: str,
        ref_dt: datetime,
    ) -> bool:
        """Check persisted reminder_history to prevent duplicate notifications/emails."""
        if stage in (REMINDER_STAGE_2_DAYS, REMINDER_STAGE_1_DAY, REMINDER_STAGE_DUE_TODAY):
            return any(
                r.get("allocation_id") == allocation_id and r.get("stage") == stage
                for r in self.library.reminder_history
            )

        # Overdue reminders obey the configurable frequency cooldown (never >1 per UTC day/interval)
        latest_sent_date = None
        for r in self.library.reminder_history:
            if r.get("allocation_id") == allocation_id and r.get("stage") == REMINDER_STAGE_OVERDUE:
                sent_date_str = r.get("sent_date")
                if sent_date_str:
                    try:
                        parsed_date = datetime.fromisoformat(sent_date_str).date()
                        if latest_sent_date is None or parsed_date > latest_sent_date:
                            latest_sent_date = parsed_date
                    except ValueError:
                        continue
        if latest_sent_date is None:
            return False
        days_since = (ref_dt.date() - latest_sent_date).days
        return days_since < self.overdue_interval_days

    @staticmethod
    def _build_reminder_copy(
        stage: str,
        book_title: str,
        book_id: str,
        due_date: str,
        overdue_days: int,
    ) -> tuple[str, str]:
        if stage == REMINDER_STAGE_2_DAYS:
            return (
                "Due in 2 Days",
                f"Reminder: '{book_title}' ({book_id}) is due on {due_date} (2 days remaining).",
            )
        if stage == REMINDER_STAGE_1_DAY:
            return (
                "Due Tomorrow",
                f"Reminder: '{book_title}' ({book_id}) is due tomorrow on {due_date} (1 day remaining).",
            )
        if stage == REMINDER_STAGE_DUE_TODAY:
            return (
                "Due Today",
                f"Reminder: '{book_title}' ({book_id}) is due today ({due_date}). Please return it on time.",
            )
        return (
            f"Overdue ({overdue_days}d)",
            f"Overdue notice: '{book_title}' ({book_id}) was due on {due_date} ({overdue_days} day(s) overdue).",
        )

    def process_due_reminders(
        self,
        reference_time: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """
        Inspect active allocations and generate deduplicated dashboard notifications
        and optional email reminders safely under LibraryService._lock.
        """
        ref_dt = (
            reference_time.replace(tzinfo=timezone.utc)
            if reference_time and reference_time.tzinfo is None
            else reference_time.astimezone(timezone.utc)
            if reference_time
            else datetime.now(timezone.utc)
        )
        run_at = ref_dt.isoformat()
        sent_date_str = ref_dt.date().isoformat()

        pending_deliveries: list[dict[str, Any]] = []
        skipped_duplicates = 0
        checked_allocations = 0

        with self.library.state_lock:
            for alloc in self.library.active_allocations:
                checked_allocations += 1
                due_info = self.library.build_due_metadata(alloc, reference_time=ref_dt)
                stage = self.determine_reminder_stage(due_info)
                if stage is None or not due_info.get("due_date"):
                    continue

                alloc_id = alloc["allocation_id"]
                if self._is_duplicate_reminder(alloc_id, stage, ref_dt):
                    skipped_duplicates += 1
                    continue

                student_id = alloc["student_id"]
                book_id = alloc["book_id"]
                try:
                    student = self.library.students.get_student(student_id)
                    student_name = student["name"]
                    student_email = student.get("email")
                except NotFoundError:
                    student_name = student_id
                    student_email = None

                book_rec = self.library.books.book_index.get(book_id)
                book_title = book_rec["title"] if book_rec is not None else book_id

                title, message = self._build_reminder_copy(
                    stage=stage,
                    book_title=book_title,
                    book_id=book_id,
                    due_date=due_info["due_date"],
                    overdue_days=int(due_info.get("overdue_days", 0)),
                )

                notif_id = self.library._next_notification_id()
                rem_id = self.library._next_reminder_id()
                dedupe_key = (
                    f"{alloc_id}::{stage}::{sent_date_str}"
                    if stage == REMINDER_STAGE_OVERDUE
                    else f"{alloc_id}::{stage}"
                )

                notification = {
                    "notification_id": notif_id,
                    "student_id": student_id,
                    "student_name": student_name,
                    "book_id": book_id,
                    "book_title": book_title,
                    "allocation_id": alloc_id,
                    "stage": stage,
                    "due_status": due_info["status"],
                    "due_at": due_info["due_at"],
                    "due_date": due_info["due_date"],
                    "overdue_days": int(due_info.get("overdue_days", 0)),
                    "title": title,
                    "message": message,
                    "is_read": False,
                    "read_at": None,
                    "created_at": run_at,
                    "email_status": "PENDING",
                }
                history_entry = {
                    "reminder_id": rem_id,
                    "notification_id": notif_id,
                    "allocation_id": alloc_id,
                    "student_id": student_id,
                    "book_id": book_id,
                    "stage": stage,
                    "due_status": due_info["status"],
                    "due_date": due_info["due_date"],
                    "sent_date": sent_date_str,
                    "dedupe_key": dedupe_key,
                    "email_status": "PENDING",
                    "created_at": run_at,
                }
                self.library.notifications.append(notification)
                self.library.reminder_history.append(history_entry)

                pending_deliveries.append(
                    {
                        "notification_id": notif_id,
                        "reminder_id": rem_id,
                        "student_name": student_name,
                        "student_email": student_email,
                        "subject": f"[LIBRARY FLOW] {title}: {book_title} ({book_id})",
                        "body": (
                            f"Hello {student_name},\n\n"
                            f"{message}\n\n"
                            f"Allocation ID: {alloc_id}\n"
                            f"Due Date: {due_info['due_date']}\n\n"
                            "Please return or manage your book via LIBRARY FLOW."
                        ),
                    }
                )

            self.library.meta["last_reminder_run_at"] = run_at
            self.library.save()

        # Perform SMTP delivery outside lock (dedupe records are already persisted)
        emails_sent = 0
        emails_failed = 0
        emails_skipped = 0
        delivery_updates: dict[str, str] = {}

        for item in pending_deliveries:
            if not self.email_settings.is_enabled:
                email_status = "SKIPPED_NOT_CONFIGURED"
                emails_skipped += 1
            elif not item["student_email"]:
                email_status = "SKIPPED_NO_EMAIL"
                emails_skipped += 1
            else:
                res = send_reminder_email(
                    to_email=item["student_email"],
                    subject=item["subject"],
                    body=item["body"],
                    settings=self.email_settings,
                    smtp_factory=self.smtp_factory,
                )
                email_status = res["status"]
                if email_status == "SENT":
                    emails_sent += 1
                elif email_status == "FAILED":
                    emails_failed += 1
                else:
                    emails_skipped += 1
            delivery_updates[item["notification_id"]] = email_status

        if delivery_updates:
            with self.library.state_lock:
                for n in self.library.notifications:
                    nid = n.get("notification_id")
                    if nid in delivery_updates:
                        n["email_status"] = delivery_updates[nid]
                for h in self.library.reminder_history:
                    nid = h.get("notification_id")
                    if nid in delivery_updates:
                        h["email_status"] = delivery_updates[nid]
                self.library.save()

        return {
            "run_at": run_at,
            "checked_allocations": checked_allocations,
            "created_notifications": len(pending_deliveries),
            "skipped_duplicates": skipped_duplicates,
            "emails_sent": emails_sent,
            "emails_failed": emails_failed,
            "emails_skipped": emails_skipped,
        }

    def get_student_notifications(
        self,
        student_id: str,
        unread_only: bool = False,
    ) -> dict[str, Any]:
        """Return notifications strictly isolated to a single validated student."""
        if not isinstance(student_id, str) or not student_id.strip():
            raise ValidationError("Student ID is required.")
        clean_id = student_id.strip()

        with self.library.state_lock:
            student = self.library.students.get_student(clean_id)
            student_notifs = [
                dict(n)
                for n in reversed(self.library.notifications)
                if n.get("student_id") == clean_id
            ]
            unread_count = sum(1 for n in student_notifs if not n.get("is_read"))
            if unread_only:
                student_notifs = [n for n in student_notifs if not n.get("is_read")]

        return {
            "student": {
                "student_id": student["student_id"],
                "name": student["name"],
                "department": student["department"],
                "email": student.get("email"),
            },
            "unread_count": unread_count,
            "total_count": len(student_notifs) if not unread_only else None,
            "notifications": student_notifs,
        }

    def mark_notification_read(
        self,
        notification_id: str,
        student_id: str,
    ) -> dict[str, Any]:
        """Mark one notification read after verifying backend student ownership."""
        if not isinstance(student_id, str) or not student_id.strip():
            raise ValidationError("Student ID is required to mark a notification as read.")
        clean_student_id = student_id.strip()
        clean_notif_id = str(notification_id).strip()

        with self.library.state_lock:
            self.library.students.get_student(clean_student_id)
            target = next(
                (n for n in self.library.notifications if n.get("notification_id") == clean_notif_id),
                None,
            )
            if target is None:
                raise NotFoundError(f"Notification '{clean_notif_id}' not found.")
            if target.get("student_id") != clean_student_id:
                raise ForbiddenError(
                    "You cannot access or modify another student's notification."
                )
            if not target.get("is_read"):
                target["is_read"] = True
                target["read_at"] = datetime.now(timezone.utc).isoformat()
                self.library.save()
            return dict(target)

    def mark_all_student_notifications_read(self, student_id: str) -> dict[str, Any]:
        """Mark all unread notifications for a single validated student as read."""
        if not isinstance(student_id, str) or not student_id.strip():
            raise ValidationError("Student ID is required.")
        clean_student_id = student_id.strip()
        now_iso = datetime.now(timezone.utc).isoformat()

        with self.library.state_lock:
            self.library.students.get_student(clean_student_id)
            marked = 0
            for n in self.library.notifications:
                if n.get("student_id") == clean_student_id and not n.get("is_read"):
                    n["is_read"] = True
                    n["read_at"] = now_iso
                    marked += 1
            if marked > 0:
                self.library.save()
        return {"student_id": clean_student_id, "marked_read": marked}

    def get_admin_monitoring_status(
        self,
        scheduler: Optional["ReminderScheduler"] = None,
    ) -> dict[str, Any]:
        """
        Return aggregate reminder monitoring metrics and sanitized history
        for the administrator view (no SMTP credentials exposed).
        """
        with self.library.state_lock:
            total_notifications = len(self.library.notifications)
            unread_notifications = sum(
                1 for n in self.library.notifications if not n.get("is_read")
            )
            overdue_notifications = sum(
                1 for n in self.library.notifications if n.get("due_status") == DUE_STATUS_OVERDUE
            )
            upcoming_notifications = sum(
                1
                for n in self.library.notifications
                if n.get("due_status") in (DUE_STATUS_DUE_SOON, DUE_STATUS_DUE_TODAY)
            )
            history = [dict(h) for h in reversed(self.library.reminder_history[-100:])]
            last_run_at = self.library.meta.get("last_reminder_run_at")

        return {
            "summary": {
                "total_notifications": total_notifications,
                "unread_notifications": unread_notifications,
                "overdue_notifications": overdue_notifications,
                "upcoming_notifications": upcoming_notifications,
                "total_reminders_logged": len(self.library.reminder_history),
                "last_run_at": last_run_at,
                "overdue_interval_days": self.overdue_interval_days,
            },
            "email": self.email_settings.to_safe_status(),
            "scheduler": (
                scheduler.status()
                if scheduler is not None
                else {"enabled": False, "running": False, "interval_seconds": None}
            ),
            "history": history,
        }


class ReminderScheduler:
    """
    Lightweight singleton-guarded background scheduler thread for periodic due reminders.
    """

    def __init__(
        self,
        reminder_service: ReminderService,
        interval_seconds: int = DEFAULT_REMINDER_CHECK_INTERVAL_SECONDS,
        run_on_start: bool = True,
    ) -> None:
        self.reminder_service = reminder_service
        self.interval_seconds = max(5, int(interval_seconds))
        self.run_on_start = run_on_start
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._last_error: Optional[str] = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set()

    def start(self) -> bool:
        with self._lock:
            if self.is_running:
                return False
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="library-flow-reminder-scheduler",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self, timeout: float = 2.0) -> None:
        with self._lock:
            self._stop_event.set()
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def _run_loop(self) -> None:
        if self.run_on_start:
            self._safe_tick()
        while not self._stop_event.wait(self.interval_seconds):
            self._safe_tick()

    def _safe_tick(self) -> None:
        try:
            self.reminder_service.process_due_reminders()
            self._last_error = None
        except Exception as exc:  # pragma: no cover - defensive guard for daemon thread
            self._last_error = type(exc).__name__
            logger.warning("Reminder scheduler tick failed (%s).", type(exc).__name__)

    def status(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "running": self.is_running,
            "interval_seconds": self.interval_seconds,
            "last_error": self._last_error,
        }


def get_or_start_scheduler(
    store_path: Path,
    reminder_service: ReminderService,
    *,
    enabled: bool = True,
    interval_seconds: int = DEFAULT_REMINDER_CHECK_INTERVAL_SECONDS,
    run_on_start: bool = True,
) -> Optional[ReminderScheduler]:
    """
    Ensure at most one ReminderScheduler thread runs per persistence store path
    in the current Python process.
    """
    if not enabled:
        return None
    key = str(Path(store_path).resolve())
    with _SCHEDULER_REGISTRY_LOCK:
        existing = _ACTIVE_SCHEDULERS.get(key)
        if existing is not None and existing.is_running:
            return existing
        scheduler = ReminderScheduler(
            reminder_service=reminder_service,
            interval_seconds=interval_seconds,
            run_on_start=run_on_start,
        )
        scheduler.start()
        _ACTIVE_SCHEDULERS[key] = scheduler
        return scheduler


def stop_all_schedulers() -> None:
    """Stop any registered background reminder schedulers cleanly."""
    with _SCHEDULER_REGISTRY_LOCK:
        schedulers = list(_ACTIVE_SCHEDULERS.values())
        _ACTIVE_SCHEDULERS.clear()
    for scheduler in schedulers:
        scheduler.stop()


def main() -> int:
    """One-shot CLI entrypoint suitable for Render Cron Jobs or manual scheduled runs."""
    from persistence import DEFAULT_DATA_FILE

    store_path = Path(os.environ.get("STORE_PATH", str(DEFAULT_DATA_FILE)))
    lib = LibraryService(store_path=store_path)
    service = ReminderService(library_service=lib)
    summary = service.process_due_reminders()
    print(
        f"Processed {summary['checked_allocations']} active allocation(s): "
        f"{summary['created_notifications']} notification(s) created, "
        f"{summary['skipped_duplicates']} duplicate(s) skipped, "
        f"{summary['emails_sent']} email(s) sent."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
