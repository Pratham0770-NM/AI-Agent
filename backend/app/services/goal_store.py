from datetime import date, datetime, timezone
import re
from typing import Any
import uuid

from sqlalchemy import case, func, select

from app import database
from app.models import Goal, GoalChat, GoalNotification, GoalTask, TaskVerification


DEFAULT_SCHEDULE_PREFERENCES = {
    "hours_per_day": 3.0,
    "work_days": [0, 1, 2, 3, 4],
    "unavailable_dates": [],
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | date | None) -> str | None:
    return value.isoformat() if value is not None else None


def estimate_task_hours(item: dict[str, Any]) -> float:
    explicit = item.get("estimated_hours")
    if explicit is not None:
        return min(max(float(explicit), 0.25), 24.0)
    time_box = item.get("time_box") or ""
    match = re.search(
        r"(\d+(?:\.\d+)?)\s*(minute|minutes|min|hour|hours|hr|day|days|week|weeks)",
        time_box.lower(),
    )
    if not match:
        return 2.0
    amount = float(match.group(1))
    unit = match.group(2)
    multiplier = (
        1 / 60 if unit.startswith("min")
        else 6 if unit.startswith("day")
        else 30 if unit.startswith("week")
        else 1
    )
    return min(max(amount * multiplier, 0.25), 24.0)


def _goal_dict(goal: Goal) -> dict[str, Any]:
    return {
        "id": goal.id,
        "user_id": goal.user_id,
        "agent": goal.agent,
        "details": goal.details,
        "goal_title": goal.goal_title,
        "description": goal.description,
        "success_criteria": list(goal.success_criteria or []),
        "estimated_duration": goal.estimated_duration,
        "plan_json": dict(goal.plan_json or {}),
        "target_deadline": _iso(goal.target_deadline),
        "schedule_preferences": dict(goal.schedule_preferences or DEFAULT_SCHEDULE_PREFERENCES),
        "status": goal.status,
        "created_at": _iso(goal.created_at),
    }


def _task_dict(task: GoalTask) -> dict[str, Any]:
    return {
        "id": task.id,
        "goal_id": task.goal_id,
        "agent": task.agent,
        "step": task.step_no,
        "title": task.title,
        "description": task.description,
        "acceptance_criteria": task.acceptance_criteria,
        "time_box": task.time_box,
        "status": task.status,
        "column": task.board_column,
        "due_date": _iso(task.due_date),
        "priority": task.priority,
        "estimated_hours": task.estimated_hours,
        "completed_at": _iso(task.completed_at),
        "created_at": _iso(task.created_at),
    }


def _verification_dict(verification: TaskVerification) -> dict[str, Any]:
    return {
        "id": verification.id,
        "task_id": verification.task_id,
        "questions": list(verification.questions or []),
        "answers": list(verification.answers or []),
        "artifact": verification.artifact,
        "score": verification.score,
        "passed": verification.passed,
        "feedback": list(verification.feedback or []),
        "summary": verification.summary,
        "created_at": _iso(verification.created_at),
    }


def _notification_dict(notification: GoalNotification) -> dict[str, Any]:
    return {
        "id": notification.id,
        "goal_id": notification.goal_id,
        "category": notification.category,
        "type": notification.category,
        "title": notification.title,
        "message": notification.message,
        "is_read": notification.is_read,
        "created_at": _iso(notification.created_at),
        "snoozed_until": _iso(notification.snoozed_until),
        "dismissed_at": _iso(notification.dismissed_at),
        "dedupe_key": notification.dedupe_key,
    }


class GoalDashboardStore:
    """Persistent, user-scoped storage for Goal Studio and dashboard data."""

    def clear(self) -> None:
        with database.session_scope() as session:
            session.query(GoalNotification).delete(synchronize_session=False)
            session.query(Goal).delete(synchronize_session=False)

    def create_goal(
        self,
        user_id: str,
        agent: str,
        details: str,
        plan: dict[str, Any],
        target_deadline: str | None,
    ) -> dict[str, Any]:
        goal = Goal(
            id=str(uuid.uuid4()),
            user_id=user_id,
            agent=agent,
            details=details,
            goal_title=plan.get("goal_title") or plan.get("sprint_goal"),
            description=plan["description"],
            success_criteria=plan.get("success_criteria") or plan.get("acceptance_criteria"),
            estimated_duration=plan["estimated_duration"],
            plan_json=plan,
            target_deadline=date.fromisoformat(target_deadline) if target_deadline else None,
            schedule_preferences=dict(DEFAULT_SCHEDULE_PREFERENCES),
            status="draft",
        )
        with database.session_scope() as session:
            session.add(goal)
            session.flush()
            return _goal_dict(goal)

    def get_goal(
        self,
        user_id: str,
        goal_id: str,
        agent: str | None = None,
    ) -> dict[str, Any] | None:
        with database.session_scope() as session:
            query = select(Goal).where(Goal.id == goal_id, Goal.user_id == user_id)
            if agent is not None:
                query = query.where(Goal.agent == agent)
            goal = session.scalar(query)
            return _goal_dict(goal) if goal else None

    def current_goal(self, user_id: str, agent: str) -> dict[str, Any] | None:
        with database.session_scope() as session:
            goal = session.scalar(
                select(Goal)
                .where(Goal.user_id == user_id, Goal.agent == agent)
                .order_by(Goal.created_at.desc(), Goal.id.desc())
                .limit(1)
            )
            return _goal_dict(goal) if goal else None

    def list_user_goals(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with database.session_scope() as session:
            query = select(Goal).where(Goal.user_id == user_id)
            if goal_id is not None:
                query = query.where(Goal.id == goal_id)
            goals = session.scalars(
                query.order_by(Goal.created_at.desc(), Goal.id.desc())
            ).all()
            return [_goal_dict(goal) for goal in goals]

    def list_tasks(self, goal_id: str) -> list[dict[str, Any]]:
        with database.session_scope() as session:
            tasks = session.scalars(
                select(GoalTask)
                .where(GoalTask.goal_id == goal_id)
                .order_by(GoalTask.step_no, GoalTask.created_at, GoalTask.id)
            ).all()
            return [_task_dict(task) for task in tasks]

    def list_user_tasks(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with database.session_scope() as session:
            query = (
                select(GoalTask)
                .join(Goal, Goal.id == GoalTask.goal_id)
                .where(Goal.user_id == user_id)
            )
            if goal_id is not None:
                query = query.where(GoalTask.goal_id == goal_id)
            tasks = session.scalars(
                query.order_by(
                    GoalTask.due_date.is_(None),
                    GoalTask.due_date,
                    GoalTask.step_no,
                    GoalTask.id,
                )
            ).all()
            return [_task_dict(task) for task in tasks]

    def analytics_counts(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> dict[str, int]:
        with database.session_scope() as session:
            goals_query = select(func.count(Goal.id)).where(Goal.user_id == user_id)
            if goal_id is not None:
                goals_query = goals_query.where(Goal.id == goal_id)
            total_goals = int(session.scalar(goals_query) or 0)

            tasks_query = (
                select(
                    func.count(GoalTask.id),
                    func.coalesce(
                        func.sum(
                            case((GoalTask.status == "completed", 1), else_=0)
                        ),
                        0,
                    ),
                )
                .select_from(GoalTask)
                .join(Goal, Goal.id == GoalTask.goal_id)
                .where(Goal.user_id == user_id)
            )
            if goal_id is not None:
                tasks_query = tasks_query.where(GoalTask.goal_id == goal_id)
            total_tasks, completed_tasks = session.execute(tasks_query).one()
            total_tasks = int(total_tasks or 0)
            completed_tasks = int(completed_tasks or 0)
            return {
                "total_goals": total_goals,
                "total_tasks": total_tasks,
                "completed_tasks": completed_tasks,
                "pending_tasks": total_tasks - completed_tasks,
            }

    def get_task(
        self,
        user_id: str,
        task_id: str,
        agent: str,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with database.session_scope() as session:
            task = session.scalar(
                select(GoalTask).where(
                    GoalTask.id == task_id,
                    GoalTask.agent == agent,
                )
            )
            if task is None:
                return None
            goal = session.scalar(
                select(Goal).where(
                    Goal.id == task.goal_id,
                    Goal.user_id == user_id,
                    Goal.agent == agent,
                )
            )
            return (_task_dict(task), _goal_dict(goal)) if goal else None

    def append_chat(
        self,
        goal_id: str,
        role: str,
        message: str,
    ) -> dict[str, Any]:
        entry = GoalChat(
            id=str(uuid.uuid4()),
            goal_id=goal_id,
            role=role,
            message=message,
        )
        with database.session_scope() as session:
            session.add(entry)
            session.flush()
            return {
                "id": entry.id,
                "role": entry.role,
                "message": entry.message,
                "created_at": _iso(entry.created_at),
            }

    def chat_history(self, goal_id: str, limit: int = 10) -> list[dict[str, Any]]:
        with database.session_scope() as session:
            entries = session.scalars(
                select(GoalChat)
                .where(GoalChat.goal_id == goal_id)
                .order_by(GoalChat.created_at.desc(), GoalChat.id.desc())
                .limit(limit)
            ).all()
            entries.reverse()
            return [
                {
                    "id": item.id,
                    "role": item.role,
                    "message": item.message,
                    "created_at": _iso(item.created_at),
                }
                for item in entries
            ]

    def update_plan(
        self,
        goal_id: str,
        plan: dict[str, Any],
        title: str,
        criteria: list[str],
        estimated_duration: str,
    ) -> dict[str, Any] | None:
        with database.session_scope() as session:
            goal = session.get(Goal, goal_id)
            if goal is None:
                return None
            goal.goal_title = title
            goal.description = plan["description"]
            goal.success_criteria = criteria
            goal.estimated_duration = estimated_duration
            goal.plan_json = plan
            goal.status = "draft"
            session.flush()
            return _goal_dict(goal)

    def set_goal_status(self, goal_id: str, status: str) -> dict[str, Any] | None:
        with database.session_scope() as session:
            goal = session.get(Goal, goal_id)
            if goal is None:
                return None
            goal.status = status
            session.flush()
            return _goal_dict(goal)

    def approve_goal(
        self,
        goal_id: str,
        decomposition: list[dict[str, Any]],
        due_dates: list[str],
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with database.session_scope() as session:
            goal = session.scalar(
                select(Goal).where(Goal.id == goal_id).with_for_update()
            )
            if goal is None:
                raise KeyError("Goal not found.")
            existing = session.scalars(
                select(GoalTask)
                .where(GoalTask.goal_id == goal_id)
                .order_by(GoalTask.step_no, GoalTask.id)
            ).all()
            if goal.status == "approved":
                return _goal_dict(goal), [_task_dict(item) for item in existing]
            if len(decomposition) != len(due_dates):
                raise ValueError("Each decomposed task must receive one due date.")
            tasks = []
            for item, due_date in zip(decomposition, due_dates):
                task = GoalTask(
                    id=str(uuid.uuid4()),
                    goal_id=goal_id,
                    agent=goal.agent,
                    step_no=item["step"],
                    title=item["title"],
                    description=item["description"],
                    acceptance_criteria=item["acceptance_criteria"],
                    time_box=item.get("time_box"),
                    status="not_completed",
                    board_column="todo",
                    due_date=date.fromisoformat(due_date),
                    priority=item.get("priority", "medium"),
                    estimated_hours=estimate_task_hours(item),
                )
                session.add(task)
                tasks.append(task)
            goal.status = "approved"
            session.flush()
            return _goal_dict(goal), [_task_dict(task) for task in tasks]

    def create_task(
        self,
        goal_id: str,
        item: dict[str, Any],
        due_date: str,
    ) -> dict[str, Any]:
        with database.session_scope() as session:
            goal = session.get(Goal, goal_id)
            if goal is None:
                raise KeyError("Goal not found.")
            task = GoalTask(
                id=str(uuid.uuid4()),
                goal_id=goal_id,
                agent=goal.agent,
                step_no=item["step"],
                title=item["title"],
                description=item["description"],
                acceptance_criteria=item["acceptance_criteria"],
                time_box=item.get("time_box"),
                status="not_completed",
                board_column="todo",
                due_date=date.fromisoformat(due_date) if due_date else None,
                priority=item.get("priority", "medium"),
                estimated_hours=estimate_task_hours(item),
            )
            session.add(task)
            session.flush()
            return _task_dict(task)

    def save_schedule(
        self,
        goal_id: str,
        preferences: dict[str, Any],
        due_dates: dict[str, str | None],
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with database.session_scope() as session:
            goal = session.get(Goal, goal_id)
            if goal is None:
                raise KeyError("Goal not found.")
            goal.schedule_preferences = preferences
            if due_dates:
                tasks = session.scalars(
                    select(GoalTask).where(
                        GoalTask.goal_id == goal_id,
                        GoalTask.status != "completed",
                        GoalTask.id.in_(due_dates.keys()),
                    )
                ).all()
                for task in tasks:
                    due_date = due_dates[task.id]
                    task.due_date = date.fromisoformat(due_date) if due_date else None
            session.flush()
            tasks = session.scalars(
                select(GoalTask)
                .where(GoalTask.goal_id == goal_id)
                .order_by(GoalTask.step_no, GoalTask.id)
            ).all()
            return _goal_dict(goal), [_task_dict(task) for task in tasks]

    def clear_schedule(
        self,
        user_id: str,
        goal_id: str,
        agent: str,
    ) -> bool:
        with database.session_scope() as session:
            goal = session.scalar(
                select(Goal).where(
                    Goal.id == goal_id,
                    Goal.user_id == user_id,
                    Goal.agent == agent,
                )
            )
            if goal is None:
                return False
            goal.schedule_preferences = dict(DEFAULT_SCHEDULE_PREFERENCES)
            tasks = session.scalars(
                select(GoalTask).where(GoalTask.goal_id == goal_id)
            ).all()
            for task in tasks:
                task.due_date = None
            return True

    def update_task_schedule(
        self,
        task_id: str,
        due_date: str,
        priority: str | None,
        estimated_hours: float | None,
    ) -> dict[str, Any] | None:
        with database.session_scope() as session:
            task = session.scalar(
                select(GoalTask).where(
                    GoalTask.id == task_id,
                    GoalTask.status != "completed",
                )
            )
            if task is None:
                return None
            task.due_date = date.fromisoformat(due_date)
            if priority is not None:
                task.priority = priority
            if estimated_hours is not None:
                task.estimated_hours = estimated_hours
            session.flush()
            return _task_dict(task)

    def delete_goal(self, user_id: str, goal_id: str, agent: str) -> bool:
        with database.session_scope() as session:
            goal = session.scalar(
                select(Goal).where(
                    Goal.id == goal_id,
                    Goal.user_id == user_id,
                    Goal.agent == agent,
                )
            )
            if goal is None:
                return False
            session.delete(goal)
            return True

    def delete_task(self, user_id: str, task_id: str, agent: str) -> bool:
        with database.session_scope() as session:
            task = session.scalar(
                select(GoalTask)
                .join(Goal, Goal.id == GoalTask.goal_id)
                .where(
                    GoalTask.id == task_id,
                    GoalTask.agent == agent,
                    Goal.user_id == user_id,
                )
            )
            if task is None:
                return False
            session.delete(task)
            return True

    def move_task(self, task_id: str, column: str) -> dict[str, Any] | None:
        with database.session_scope() as session:
            task = session.get(GoalTask, task_id)
            if task is None:
                return None
            task.board_column = column
            session.flush()
            return _task_dict(task)

    def latest_verification(self, task_id: str) -> dict[str, Any] | None:
        with database.session_scope() as session:
            verification = session.scalar(
                select(TaskVerification)
                .where(TaskVerification.task_id == task_id)
                .order_by(TaskVerification.created_at.desc(), TaskVerification.id.desc())
                .limit(1)
            )
            return _verification_dict(verification) if verification else None

    def create_verification(
        self,
        task_id: str,
        questions: list[str],
    ) -> dict[str, Any]:
        verification = TaskVerification(
            id=str(uuid.uuid4()),
            task_id=task_id,
            questions=questions,
            answers=[],
            artifact=None,
            score=0.0,
            passed=False,
            feedback=[],
            summary="Verification has not been submitted.",
        )
        with database.session_scope() as session:
            session.add(verification)
            session.flush()
            return _verification_dict(verification)

    def save_verification_result(
        self,
        task_id: str,
        verification_id: str,
        answers: list[str],
        artifact: str | None,
        grade: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with database.session_scope() as session:
            task = session.scalar(
                select(GoalTask)
                .where(GoalTask.id == task_id)
                .with_for_update()
            )
            if task is None:
                return None
            verification = session.scalar(
                select(TaskVerification)
                .where(
                    TaskVerification.task_id == task_id,
                    TaskVerification.id == verification_id,
                )
                .with_for_update()
            )
            if verification is None:
                return None
            verification.answers = answers
            verification.artifact = artifact
            verification.score = grade["score"]
            verification.passed = grade["passed"]
            verification.feedback = grade["feedback"]
            verification.summary = grade["summary"]
            if grade["passed"]:
                task.status = "completed"
                task.board_column = "done"
                task.completed_at = utc_now()
            session.flush()
            return _verification_dict(verification), _task_dict(task)

    def create_notification(
        self,
        user_id: str,
        goal_id: str,
        category: str,
        title: str,
        message: str,
        dedupe_key: str | None = None,
    ) -> dict[str, Any]:
        with database.session_scope() as session:
            if dedupe_key:
                existing = session.scalar(
                    select(GoalNotification).where(
                        GoalNotification.user_id == user_id,
                        GoalNotification.goal_id == goal_id,
                        GoalNotification.dedupe_key == dedupe_key,
                    )
                )
                if existing:
                    return _notification_dict(existing)
            notification = GoalNotification(
                id=str(uuid.uuid4()),
                user_id=user_id,
                goal_id=goal_id,
                category=category,
                title=title,
                message=message,
                is_read=False,
                dedupe_key=dedupe_key,
            )
            session.add(notification)
            session.flush()
            return _notification_dict(notification)

    def list_notifications(
        self,
        user_id: str,
        goal_id: str,
        include_dismissed: bool = False,
    ) -> list[dict[str, Any]]:
        with database.session_scope() as session:
            query = select(GoalNotification).where(
                GoalNotification.user_id == user_id,
                GoalNotification.goal_id == goal_id,
            )
            if not include_dismissed:
                query = query.where(GoalNotification.dismissed_at.is_(None))
            notifications = session.scalars(
                query.order_by(GoalNotification.created_at.desc(), GoalNotification.id.desc())
            ).all()
            return [_notification_dict(item) for item in notifications]

    def mark_notifications_read(
        self,
        user_id: str,
        goal_id: str,
        notification_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        with database.session_scope() as session:
            query = select(GoalNotification).where(
                GoalNotification.user_id == user_id,
                GoalNotification.goal_id == goal_id,
                GoalNotification.dismissed_at.is_(None),
                GoalNotification.is_read.is_(False),
            )
            if notification_ids is not None:
                if not notification_ids:
                    return []
                query = query.where(GoalNotification.id.in_(notification_ids))
            notifications = session.scalars(query).all()
            for notification in notifications:
                notification.is_read = True
            session.flush()
            return [_notification_dict(item) for item in notifications]

    def snooze_notification(
        self,
        user_id: str,
        notification_id: str,
        snoozed_until: str,
    ) -> dict[str, Any] | None:
        with database.session_scope() as session:
            notification = session.scalar(
                select(GoalNotification).where(
                    GoalNotification.user_id == user_id,
                    GoalNotification.id == notification_id,
                    GoalNotification.dismissed_at.is_(None),
                )
            )
            if notification is None:
                return None
            notification.snoozed_until = datetime.fromisoformat(snoozed_until)
            session.flush()
            return _notification_dict(notification)

    def dismiss_notification(
        self,
        user_id: str,
        notification_id: str,
    ) -> dict[str, Any] | None:
        with database.session_scope() as session:
            notification = session.scalar(
                select(GoalNotification).where(
                    GoalNotification.user_id == user_id,
                    GoalNotification.id == notification_id,
                    GoalNotification.dismissed_at.is_(None),
                )
            )
            if notification is None:
                return None
            notification.dismissed_at = utc_now()
            session.flush()
            return _notification_dict(notification)


goal_dashboard_store = GoalDashboardStore()
