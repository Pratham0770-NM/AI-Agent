from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import threading
import uuid
from typing import Any

from app.services.supabase_goal_store import estimate_task_hours


DEFAULT_SCHEDULE_PREFERENCES = {
    "hours_per_day": 3.0,
    "work_days": [0, 1, 2, 3, 4],
    "unavailable_dates": [],
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class LocalDemoGoalStore:
    """Process-local dashboard storage for demos without Supabase credentials."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._goals: dict[str, dict[str, Any]] = {}
        self._tasks: dict[str, dict[str, Any]] = {}
        self._chats: dict[str, list[dict[str, Any]]] = {}
        self._verifications: dict[str, list[dict[str, Any]]] = {}
        self._notifications: dict[str, dict[str, Any]] = {}
        self._reports: list[dict[str, Any]] = []
        self._activity: list[dict[str, Any]] = []
        self._decisions: list[dict[str, Any]] = []

    def ensure_user(self, _user: dict[str, Any]) -> None:
        return None

    def clear(self) -> None:
        with self._lock:
            self._goals.clear()
            self._tasks.clear()
            self._chats.clear()
            self._verifications.clear()
            self._notifications.clear()
            self._reports.clear()
            self._activity.clear()
            self._decisions.clear()

    def _record_activity(
        self,
        user_id: str,
        activity_type: str,
        metadata: dict[str, Any],
    ) -> None:
        self._activity.insert(
            0,
            {
                "user_id": user_id,
                "activity_type": activity_type,
                "metadata": deepcopy(metadata),
                "created_at": _now(),
            },
        )

    def create_goal(
        self,
        user_id: str,
        agent: str,
        details: str,
        plan: dict[str, Any],
        target_deadline: str | None,
    ) -> dict[str, Any]:
        goal_id = str(uuid.uuid4())
        goal = {
            "id": goal_id,
            "user_id": user_id,
            "agent": agent,
            "details": details,
            "goal_title": plan.get("goal_title") or plan.get("sprint_goal") or "",
            "description": plan["description"],
            "success_criteria": deepcopy(
                plan.get("success_criteria") or plan.get("acceptance_criteria") or []
            ),
            "estimated_duration": plan["estimated_duration"],
            "plan_json": deepcopy(plan),
            "target_deadline": target_deadline,
            "schedule_preferences": deepcopy(DEFAULT_SCHEDULE_PREFERENCES),
            "status": "draft",
            "created_at": _now(),
        }
        with self._lock:
            self._goals[goal_id] = goal
            self._chats[goal_id] = []
            self._record_activity(
                user_id,
                "goal_created",
                {"goal_id": goal_id, "agent": agent, "title": goal["goal_title"]},
            )
            return deepcopy(goal)

    def get_goal(
        self,
        user_id: str,
        goal_id: str,
        agent: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            goal = self._goals.get(goal_id)
            if goal is None or goal["user_id"] != user_id:
                return None
            if agent is not None and goal["agent"] != agent:
                return None
            return deepcopy(goal)

    def current_goal(self, user_id: str, agent: str) -> dict[str, Any] | None:
        goals = self.list_user_goals(user_id)
        return next((goal for goal in goals if goal["agent"] == agent), None)

    def list_user_goals(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            goals = [
                deepcopy(goal)
                for goal in self._goals.values()
                if goal["user_id"] == user_id
                and (goal_id is None or goal["id"] == goal_id)
            ]
        return sorted(goals, key=lambda goal: (goal["created_at"], goal["id"]), reverse=True)

    def list_tasks(self, goal_id: str) -> list[dict[str, Any]]:
        with self._lock:
            tasks = [
                deepcopy(task)
                for task in self._tasks.values()
                if task["goal_id"] == goal_id
            ]
        return sorted(tasks, key=lambda task: (task["step"], task["created_at"], task["id"]))

    def list_user_tasks(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> list[dict[str, Any]]:
        goals = self.list_user_goals(user_id, goal_id)
        goal_ids = {goal["id"] for goal in goals}
        with self._lock:
            tasks = [
                deepcopy(task)
                for task in self._tasks.values()
                if task["goal_id"] in goal_ids
            ]
        return sorted(
            tasks,
            key=lambda task: (
                task.get("due_date") is None,
                task.get("due_date") or "",
                task["step"],
                task["id"],
            ),
        )

    def analytics_counts(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> dict[str, int]:
        goals = self.list_user_goals(user_id, goal_id)
        tasks = self.list_user_tasks(user_id, goal_id)
        completed = sum(task["status"] == "completed" for task in tasks)
        return {
            "total_goals": len(goals),
            "total_tasks": len(tasks),
            "completed_tasks": completed,
            "pending_tasks": len(tasks) - completed,
        }

    def get_task(
        self,
        user_id: str,
        task_id: str,
        agent: str,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            goal = self._goals.get(task["goal_id"])
            if (
                goal is None
                or goal["user_id"] != user_id
                or goal["agent"] != agent
            ):
                return None
            return deepcopy(task), deepcopy(goal)

    def append_chat(
        self,
        goal_id: str,
        role: str,
        message: str,
    ) -> dict[str, Any]:
        entry = {
            "id": str(uuid.uuid4()),
            "role": role,
            "message": message,
            "created_at": _now(),
        }
        with self._lock:
            self._chats.setdefault(goal_id, []).append(entry)
            return deepcopy(entry)

    def chat_history(self, goal_id: str, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock:
            return deepcopy(self._chats.get(goal_id, [])[-limit:])

    def update_plan(
        self,
        goal_id: str,
        plan: dict[str, Any],
        title: str,
        criteria: list[str],
        estimated_duration: str,
    ) -> dict[str, Any] | None:
        with self._lock:
            goal = self._goals.get(goal_id)
            if goal is None:
                return None
            goal.update(
                {
                    "goal_title": title,
                    "description": plan["description"],
                    "success_criteria": deepcopy(criteria),
                    "estimated_duration": estimated_duration,
                    "plan_json": deepcopy(plan),
                    "status": "draft",
                }
            )
            return deepcopy(goal)

    def set_goal_status(self, goal_id: str, status: str) -> dict[str, Any] | None:
        with self._lock:
            goal = self._goals.get(goal_id)
            if goal is None:
                return None
            goal["status"] = status
            return deepcopy(goal)

    def approve_goal(
        self,
        goal_id: str,
        decomposition: list[dict[str, Any]],
        due_dates: list[str],
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with self._lock:
            goal = self._goals.get(goal_id)
            if goal is None:
                raise KeyError("Goal not found.")
            if goal["status"] == "approved":
                return deepcopy(goal), self.list_tasks(goal_id)
            if len(decomposition) != len(due_dates):
                raise ValueError("Each decomposed task must receive one due date.")

            tasks = []
            for item, due_date in zip(decomposition, due_dates):
                task = {
                    "id": str(uuid.uuid4()),
                    "goal_id": goal_id,
                    "agent": goal["agent"],
                    "step": item["step"],
                    "title": item["title"],
                    "description": item["description"],
                    "acceptance_criteria": item["acceptance_criteria"],
                    "time_box": item.get("time_box"),
                    "status": "not_completed",
                    "column": "todo",
                    "due_date": due_date,
                    "priority": item.get("priority", "medium"),
                    "estimated_hours": estimate_task_hours(item),
                    "completed_at": None,
                    "created_at": _now(),
                }
                self._tasks[task["id"]] = task
                tasks.append(deepcopy(task))
            goal["status"] = "approved"
            self._record_activity(
                goal["user_id"],
                "goal_approved",
                {"goal_id": goal_id, "task_count": len(tasks)},
            )
            return deepcopy(goal), tasks

    def create_task(
        self,
        goal_id: str,
        item: dict[str, Any],
        due_date: str,
    ) -> dict[str, Any]:
        with self._lock:
            goal = self._goals.get(goal_id)
            if goal is None:
                raise KeyError("Goal not found.")
            task = {
                "id": str(uuid.uuid4()),
                "goal_id": goal_id,
                "agent": goal["agent"],
                "step": item["step"],
                "title": item["title"],
                "description": item["description"],
                "acceptance_criteria": item["acceptance_criteria"],
                "time_box": item.get("time_box"),
                "status": "not_completed",
                "column": "todo",
                "due_date": due_date,
                "priority": item.get("priority", "medium"),
                "estimated_hours": estimate_task_hours(item),
                "completed_at": None,
                "created_at": _now(),
            }
            self._tasks[task["id"]] = task
            return deepcopy(task)

    def save_schedule(
        self,
        goal_id: str,
        preferences: dict[str, Any],
        due_dates: dict[str, str | None],
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with self._lock:
            goal = self._goals.get(goal_id)
            if goal is None:
                raise KeyError("Goal not found.")
            goal["schedule_preferences"] = deepcopy(preferences)
            for task_id, due_date in due_dates.items():
                task = self._tasks.get(task_id)
                if (
                    task is not None
                    and task["goal_id"] == goal_id
                    and task["status"] != "completed"
                ):
                    task["due_date"] = due_date
            return deepcopy(goal), self.list_tasks(goal_id)

    def clear_schedule(
        self,
        user_id: str,
        goal_id: str,
        agent: str,
    ) -> bool:
        with self._lock:
            goal = self._goals.get(goal_id)
            if goal is None or goal["user_id"] != user_id or goal["agent"] != agent:
                return False
            goal["schedule_preferences"] = deepcopy(DEFAULT_SCHEDULE_PREFERENCES)
            for task in self._tasks.values():
                if task["goal_id"] == goal_id:
                    task["due_date"] = None
            return True

    def update_task_schedule(
        self,
        task_id: str,
        due_date: str,
        priority: str | None,
        estimated_hours: float | None,
    ) -> dict[str, Any] | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None or task["status"] == "completed":
                return None
            task["due_date"] = due_date
            if priority is not None:
                task["priority"] = priority
            if estimated_hours is not None:
                task["estimated_hours"] = estimated_hours
            return deepcopy(task)

    def delete_goal(self, user_id: str, goal_id: str, agent: str) -> bool:
        with self._lock:
            goal = self._goals.get(goal_id)
            if goal is None or goal["user_id"] != user_id or goal["agent"] != agent:
                return False
            del self._goals[goal_id]
            self._chats.pop(goal_id, None)
            task_ids = {
                task_id
                for task_id, task in self._tasks.items()
                if task["goal_id"] == goal_id
            }
            for task_id in task_ids:
                self._tasks.pop(task_id, None)
                self._verifications.pop(task_id, None)
            self._notifications = {
                notification_id: notification
                for notification_id, notification in self._notifications.items()
                if notification["goal_id"] != goal_id
            }
            return True

    def delete_task(self, user_id: str, task_id: str, agent: str) -> bool:
        with self._lock:
            row = self.get_task(user_id, task_id, agent)
            if row is None:
                return False
            self._tasks.pop(task_id, None)
            self._verifications.pop(task_id, None)
            return True

    def move_task(self, task_id: str, column: str) -> dict[str, Any] | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            task["column"] = column
            return deepcopy(task)

    def latest_verification(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            rows = self._verifications.get(task_id, [])
            return deepcopy(rows[-1]) if rows else None

    def create_verification(
        self,
        task_id: str,
        questions: list[str],
    ) -> dict[str, Any]:
        verification = {
            "id": str(uuid.uuid4()),
            "task_id": task_id,
            "questions": deepcopy(questions),
            "answers": [],
            "artifact": None,
            "score": 0.0,
            "passed": False,
            "feedback": [],
            "summary": "Verification has not been submitted.",
            "created_at": _now(),
        }
        with self._lock:
            if task_id not in self._tasks:
                raise KeyError("Task not found.")
            self._verifications.setdefault(task_id, []).append(verification)
            return deepcopy(verification)

    def save_verification_result(
        self,
        task_id: str,
        verification_id: str,
        answers: list[str],
        artifact: str | None,
        grade: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with self._lock:
            task = self._tasks.get(task_id)
            verification = next(
                (
                    item
                    for item in self._verifications.get(task_id, [])
                    if item["id"] == verification_id
                ),
                None,
            )
            if task is None or verification is None:
                return None
            verification.update(
                {
                    "answers": deepcopy(answers),
                    "artifact": artifact,
                    "score": grade["score"],
                    "passed": grade["passed"],
                    "feedback": deepcopy(grade["feedback"]),
                    "summary": grade["summary"],
                }
            )
            if grade["passed"]:
                task["status"] = "completed"
                task["column"] = "done"
                task["completed_at"] = _now()
                goal = self._goals[task["goal_id"]]
                self._record_activity(
                    goal["user_id"],
                    "task_completed",
                    {
                        "task_id": task_id,
                        "goal_id": task["goal_id"],
                        "score": grade["score"],
                    },
                )
            return deepcopy(verification), deepcopy(task)

    def create_notification(
        self,
        user_id: str,
        goal_id: str,
        category: str,
        title: str,
        message: str,
        dedupe_key: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if dedupe_key:
                existing = next(
                    (
                        item
                        for item in self._notifications.values()
                        if item["user_id"] == user_id
                        and item["goal_id"] == goal_id
                        and item.get("dedupe_key") == dedupe_key
                    ),
                    None,
                )
                if existing:
                    return deepcopy(existing)
            notification = {
                "id": str(uuid.uuid4()),
                "user_id": user_id,
                "goal_id": goal_id,
                "category": category,
                "type": category,
                "title": title,
                "message": message,
                "is_read": False,
                "created_at": _now(),
                "snoozed_until": None,
                "dismissed_at": None,
                "dedupe_key": dedupe_key,
            }
            self._notifications[notification["id"]] = notification
            return deepcopy(notification)

    def list_notifications(
        self,
        user_id: str,
        goal_id: str,
        include_dismissed: bool = False,
    ) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                deepcopy(notification)
                for notification in self._notifications.values()
                if notification["user_id"] == user_id
                and notification["goal_id"] == goal_id
                and (include_dismissed or notification["dismissed_at"] is None)
            ]
        return sorted(
            items,
            key=lambda item: (item["created_at"] or "", item["id"]),
            reverse=True,
        )

    def mark_notifications_read(
        self,
        user_id: str,
        goal_id: str,
        notification_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        selected = set(notification_ids) if notification_ids is not None else None
        with self._lock:
            updated = []
            for notification in self._notifications.values():
                if (
                    notification["user_id"] == user_id
                    and notification["goal_id"] == goal_id
                    and not notification["is_read"]
                    and notification["dismissed_at"] is None
                    and (selected is None or notification["id"] in selected)
                ):
                    notification["is_read"] = True
                    updated.append(deepcopy(notification))
            return updated

    def snooze_notification(
        self,
        user_id: str,
        notification_id: str,
        snoozed_until: str,
    ) -> dict[str, Any] | None:
        with self._lock:
            notification = self._notifications.get(notification_id)
            if (
                notification is None
                or notification["user_id"] != user_id
                or notification["dismissed_at"] is not None
            ):
                return None
            notification["snoozed_until"] = snoozed_until
            return deepcopy(notification)

    def dismiss_notification(
        self,
        user_id: str,
        notification_id: str,
    ) -> dict[str, Any] | None:
        with self._lock:
            notification = self._notifications.get(notification_id)
            if (
                notification is None
                or notification["user_id"] != user_id
                or notification["dismissed_at"] is not None
            ):
                return None
            notification["dismissed_at"] = _now()
            return deepcopy(notification)

    def record_reschedule_decisions(
        self,
        user_id: str,
        goal_id: str,
        old_tasks: list[dict[str, Any]],
        new_dates: dict[str, str],
        reason: str,
        ai_response: dict[str, Any],
    ) -> None:
        created_at = _now()
        with self._lock:
            for task in old_tasks:
                new_date = new_dates.get(task["id"])
                if new_date is None or new_date == task.get("due_date"):
                    continue
                self._decisions.insert(
                    0,
                    {
                        "id": str(uuid.uuid4()),
                        "user_id": user_id,
                        "goal_id": goal_id,
                        "task_id": task["id"],
                        "original_date": task.get("due_date"),
                        "new_date": new_date,
                        "reason": reason,
                        "ai_response": deepcopy(ai_response),
                        "created_at": created_at,
                    },
                )
            self._record_activity(
                user_id,
                "schedule_rescheduled",
                {
                    "goal_id": goal_id,
                    "constraint": reason,
                    "task_dates": new_dates,
                    "what_changed": ai_response.get("what_changed"),
                },
            )

    def record_analytics_report(
        self,
        user_id: str,
        goal_id: str | None,
        metrics: dict[str, Any],
    ) -> None:
        report_type = f"goal_analytics_{date.today().isoformat()}"
        with self._lock:
            existing = next(
                (
                    item
                    for item in self._reports
                    if item["user_id"] == user_id
                    and item["goal_id"] == goal_id
                    and item["report_type"] == report_type
                ),
                None,
            )
            if existing is not None:
                existing["data"] = deepcopy(metrics)
                existing["generated_at"] = _now()
                return
            self._reports.insert(
                0,
                {
                    "user_id": user_id,
                    "goal_id": goal_id,
                    "report_type": report_type,
                    "data": deepcopy(metrics),
                    "generated_at": _now(),
                },
            )

    def sync_reschedule_notifications(self, user_id: str, goal_id: str) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=7)
        with self._lock:
            decisions = [
                deepcopy(item)
                for item in self._decisions
                if item["user_id"] == user_id
                and item["goal_id"] == goal_id
                and datetime.fromisoformat(item["created_at"]) >= cutoff
            ]
        for decision in decisions:
            self.create_notification(
                user_id,
                goal_id,
                "reschedule",
                "Schedule updated",
                decision["reason"] or "BearX changed the schedule.",
                dedupe_key=f"reschedule:{decision['id']}",
            )

    def analytics_history(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        with self._lock:
            reports = [
                deepcopy(item)
                for item in self._reports
                if item["user_id"] == user_id
                and (goal_id is None or item["goal_id"] == goal_id)
            ][:90]
            activity = [
                deepcopy(item)
                for item in self._activity
                if item["user_id"] == user_id
                and (
                    goal_id is None
                    or (item.get("metadata") or {}).get("goal_id") == goal_id
                )
            ][:100]
        return reports, activity

    def get_schedules(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return [
            {
                "schedule_id": goal["id"],
                "goal_id": goal["id"],
                "title": goal["goal_title"],
                "target_deadline": goal.get("target_deadline"),
                "schedule_preferences": deepcopy(goal["schedule_preferences"]),
                "tasks": self.list_tasks(goal["id"]),
            }
            for goal in self.list_user_goals(user_id, goal_id)
        ]

