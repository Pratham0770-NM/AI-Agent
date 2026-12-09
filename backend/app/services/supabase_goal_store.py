from datetime import date, datetime, timedelta, timezone
import logging
import re
import uuid
from typing import Any

from app.config import ConfigurationError
from app.services.supabase_client import SupabaseStoreError, get_supabase_client


logger = logging.getLogger(__name__)
DEFAULT_SCHEDULE_PREFERENCES = {
    "hours_per_day": 3.0,
    "work_days": [0, 1, 2, 3, 4],
    "unavailable_dates": [],
}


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


def _rows(data: Any) -> list[dict[str, Any]]:
    if data is None:
        return []
    if isinstance(data, dict):
        return [data]
    return [dict(row) for row in data]


def _goal_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "user_id": str(row["user_id"]),
        "agent": row.get("agent") or "pathfinder",
        "details": row.get("details") or "",
        "goal_title": row.get("title") or "",
        "description": row.get("description") or "",
        "success_criteria": list(row.get("success_criteria") or []),
        "estimated_duration": row.get("estimated_duration") or "",
        "plan_json": dict(row.get("plan_json") or {}),
        "target_deadline": row.get("target_date"),
        "schedule_preferences": dict(
            row.get("schedule_preferences") or DEFAULT_SCHEDULE_PREFERENCES
        ),
        "status": row.get("status") or "draft",
        "created_at": row.get("created_at"),
    }


def _task_dict(row: dict[str, Any], due_date: str | None = None) -> dict[str, Any]:
    status = "completed" if row.get("status") == "completed" else "not_completed"
    return {
        "id": str(row["id"]),
        "goal_id": str(row["goal_id"]),
        "agent": row.get("agent") or "pathfinder",
        "step": int(row.get("order_index") or 0),
        "title": row.get("title") or "",
        "description": row.get("description") or "",
        "acceptance_criteria": row.get("acceptance_criteria") or "",
        "time_box": row.get("time_box"),
        "status": status,
        "column": "done" if status == "completed" else row.get("board_column", "todo"),
        "due_date": due_date,
        "priority": row.get("priority") or "medium",
        "estimated_hours": float(row.get("estimated_hours") or 2.0),
        "completed_at": row.get("completed_at"),
        "created_at": row.get("created_at"),
    }


def _verification_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "questions": list(row.get("questions") or []),
        "answers": list(row.get("answers") or []),
        "artifact": row.get("artifact"),
        "score": float(row.get("score") or 0.0),
        "passed": bool(row.get("passed")),
        "feedback": list(row.get("feedback") or []),
        "summary": row.get("summary") or "",
        "created_at": row.get("created_at"),
    }


def _notification_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "goal_id": str(row["goal_id"]),
        "category": row.get("category") or row.get("type") or "info",
        "type": row.get("category") or row.get("type") or "info",
        "title": row.get("title") or "",
        "message": row.get("message") or "",
        "is_read": bool(row.get("is_read")),
        "created_at": row.get("created_at"),
        "snoozed_until": row.get("snoozed_until"),
        "dismissed_at": row.get("dismissed_at"),
        "dedupe_key": row.get("dedupe_key"),
    }


class SupabaseGoalStore:
    """User-scoped Goal Studio persistence through the Supabase REST API."""

    def __init__(self, client: Any | None = None) -> None:
        self._injected_client = client

    @property
    def client(self) -> Any:
        return self._injected_client or get_supabase_client()

    def _execute(self, query: Any, action: str) -> list[dict[str, Any]]:
        try:
            response = query.execute()
        except ConfigurationError:
            raise
        except Exception as exc:
            logger.warning("Supabase request failed while %s (%s).", action, type(exc).__name__)
            raise SupabaseStoreError(f"Supabase could not complete the request while {action}.") from exc
        return _rows(response.data)

    def ensure_user(self, user: dict[str, Any]) -> None:
        self._execute(
            self.client.table("users").upsert(
                {
                    "id": str(user["id"]),
                    "email": user["email"],
                    "full_name": user.get("name") or "",
                },
                on_conflict="id",
            ),
            "synchronizing the signed-in user",
        )

    def _schedule_for_goal(
        self,
        goal_id: str,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        query = (
            self.client.table("schedules")
            .select("*")
            .eq("goal_id", goal_id)
            .order("created_at", desc=True)
            .limit(1)
        )
        if user_id is not None:
            query = query.eq("user_id", user_id)
        rows = self._execute(query, "reading the goal schedule")
        return rows[0] if rows else None

    def _schedule_items(self, schedule_id: str) -> list[dict[str, Any]]:
        return self._execute(
            self.client.table("schedule_items")
            .select("*")
            .eq("schedule_id", schedule_id)
            .order("scheduled_date"),
            "reading scheduled task dates",
        )

    def _with_schedule_preferences(self, row: dict[str, Any]) -> dict[str, Any]:
        goal = _goal_dict(row)
        schedule = self._schedule_for_goal(goal["id"], goal["user_id"])
        if schedule and schedule.get("preferences"):
            goal["schedule_preferences"] = dict(schedule["preferences"])
        return goal

    def _task_rows(self, goal_id: str) -> list[dict[str, Any]]:
        return self._execute(
            self.client.table("tasks")
            .select("*")
            .eq("goal_id", goal_id)
            .order("order_index"),
            "reading goal tasks",
        )

    def _tasks_with_schedule_items(
        self,
        rows: list[dict[str, Any]],
        schedule_id: str | None,
    ) -> list[dict[str, Any]]:
        if not rows:
            return []
        due_dates: dict[str, str] = {}
        if schedule_id:
            for item in self._schedule_items(schedule_id):
                due_dates[str(item["task_id"])] = item.get("scheduled_date")
        return [_task_dict(row, due_dates.get(str(row["id"]))) for row in rows]

    def _ensure_schedule(
        self,
        goal: dict[str, Any],
        preferences: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        selected_preferences = preferences or goal["schedule_preferences"]
        schedule = self._schedule_for_goal(goal["id"], goal["user_id"])
        if schedule:
            updated = self._execute(
                self.client.table("schedules")
                .update(
                    {
                        "title": goal["goal_title"],
                        "preferences": selected_preferences,
                    }
                )
                .eq("id", schedule["id"])
                .eq("user_id", goal["user_id"])
                .select("*"),
                "updating a schedule",
            )
            return updated[0] if updated else schedule
        created = self._execute(
            self.client.table("schedules")
            .insert(
                {
                    "id": str(uuid.uuid4()),
                    "user_id": goal["user_id"],
                    "goal_id": goal["id"],
                    "title": goal["goal_title"],
                    "preferences": selected_preferences,
                }
            )
            .select("*"),
            "creating a schedule",
        )
        if not created:
            raise SupabaseStoreError("Supabase did not return the created schedule.")
        return created[0]

    def _record_activity(
        self,
        user_id: str,
        activity_type: str,
        metadata: dict[str, Any],
    ) -> None:
        self._execute(
            self.client.table("user_activity").insert(
                {
                    "user_id": user_id,
                    "activity_type": activity_type,
                    "metadata": metadata,
                }
            ),
            "recording user activity",
        )

    def _replace_milestones(self, goal_id: str, plan: dict[str, Any]) -> None:
        self._execute(
            self.client.table("goal_milestones").delete().eq("goal_id", goal_id),
            "replacing goal milestones",
        )
        milestones = []
        for item in plan.get("task_plan", []):
            milestones.append(
                {
                    "id": str(uuid.uuid4()),
                    "goal_id": goal_id,
                    "title": item["title"],
                    "detail": item.get("detail") or item.get("description") or "",
                    "step_no": item["step"],
                    "time_box": item.get("time_box"),
                    "acceptance_criteria": item.get("acceptance_criteria") or "",
                    "status": "pending",
                }
            )
        if milestones:
            self._execute(
                self.client.table("goal_milestones").insert(milestones),
                "saving goal milestones",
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
        goal_title = plan.get("goal_title") or plan.get("sprint_goal")
        row = {
            "id": goal_id,
            "user_id": user_id,
            "agent": agent,
            "details": details,
            "title": goal_title,
            "description": plan["description"],
            "success_criteria": plan.get("success_criteria") or plan.get("acceptance_criteria"),
            "estimated_duration": plan["estimated_duration"],
            "plan_json": plan,
            "status": "draft",
            "target_date": target_deadline,
            "schedule_preferences": dict(DEFAULT_SCHEDULE_PREFERENCES),
        }
        created = self._execute(
            self.client.table("goals").insert(row).select("*"),
            "saving the analyzed goal",
        )
        if not created:
            raise SupabaseStoreError("Supabase did not return the created goal.")
        self._replace_milestones(goal_id, plan)
        self._record_activity(
            user_id,
            "goal_created",
            {"goal_id": goal_id, "agent": agent, "title": goal_title},
        )
        return _goal_dict(created[0])

    def get_goal(
        self,
        user_id: str,
        goal_id: str,
        agent: str | None = None,
    ) -> dict[str, Any] | None:
        query = (
            self.client.table("goals")
            .select("*")
            .eq("id", goal_id)
            .eq("user_id", user_id)
        )
        if agent is not None:
            query = query.eq("agent", agent)
        rows = self._execute(query.limit(1), "reading a goal")
        return self._with_schedule_preferences(rows[0]) if rows else None

    def current_goal(self, user_id: str, agent: str) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table("goals")
            .select("*")
            .eq("user_id", user_id)
            .eq("agent", agent)
            .order("created_at", desc=True)
            .limit(1),
            "reading the current goal",
        )
        return self._with_schedule_preferences(rows[0]) if rows else None

    def list_user_goals(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> list[dict[str, Any]]:
        query = (
            self.client.table("goals")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
        )
        if goal_id is not None:
            query = query.eq("id", goal_id)
        return [self._with_schedule_preferences(row) for row in self._execute(query, "listing goals")]

    def list_tasks(self, goal_id: str) -> list[dict[str, Any]]:
        rows = self._task_rows(goal_id)
        schedule = self._schedule_for_goal(goal_id)
        return self._tasks_with_schedule_items(rows, schedule["id"] if schedule else None)

    def list_user_tasks(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> list[dict[str, Any]]:
        goals = self.list_user_goals(user_id, goal_id)
        goal_ids = [goal["id"] for goal in goals]
        if not goal_ids:
            return []
        task_rows = self._execute(
            self.client.table("tasks")
            .select("*")
            .in_("goal_id", goal_ids)
            .order("order_index"),
            "listing user tasks",
        )
        schedules = self._execute(
            self.client.table("schedules")
            .select("id,goal_id")
            .eq("user_id", user_id)
            .in_("goal_id", goal_ids)
            .order("created_at", desc=True),
            "reading user schedules",
        )
        schedule_by_goal: dict[str, str] = {}
        for schedule in schedules:
            schedule_by_goal.setdefault(str(schedule["goal_id"]), str(schedule["id"]))
        schedule_ids = list(schedule_by_goal.values())
        items = []
        if schedule_ids:
            items = self._execute(
                self.client.table("schedule_items")
                .select("task_id,scheduled_date,schedule_id")
                .in_("schedule_id", schedule_ids),
                "reading user schedule items",
            )
        due_by_task: dict[str, str] = {}
        for item in items:
            due_by_task[str(item["task_id"])] = item.get("scheduled_date")
        result = [
            _task_dict(row, due_by_task.get(str(row["id"])))
            for row in task_rows
        ]
        return sorted(
            result,
            key=lambda item: (
                item["due_date"] is None,
                item["due_date"] or "",
                item["step"],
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
        rows = self._execute(
            self.client.table("tasks").select("*").eq("id", task_id).limit(1),
            "reading a task",
        )
        if not rows:
            return None
        goal = self.get_goal(user_id, str(rows[0]["goal_id"]), agent)
        if goal is None:
            return None
        schedule = self._schedule_for_goal(goal["id"], user_id)
        tasks = self._tasks_with_schedule_items(rows, schedule["id"] if schedule else None)
        return tasks[0], goal

    def append_chat(
        self,
        goal_id: str,
        role: str,
        message: str,
    ) -> dict[str, Any]:
        row = self._execute(
            self.client.table("goal_chat")
            .insert({"goal_id": goal_id, "role": role, "message": message})
            .select("*"),
            "saving goal chat",
        )
        if not row:
            raise SupabaseStoreError("Supabase did not return the saved chat message.")
        return {
            "id": str(row[0]["id"]),
            "role": row[0]["role"],
            "message": row[0]["message"],
            "created_at": row[0].get("created_at"),
        }

    def chat_history(self, goal_id: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = self._execute(
            self.client.table("goal_chat")
            .select("*")
            .eq("goal_id", goal_id)
            .order("created_at", desc=True)
            .limit(limit),
            "reading goal chat",
        )
        rows.reverse()
        return [
            {
                "id": str(row["id"]),
                "role": row["role"],
                "message": row["message"],
                "created_at": row.get("created_at"),
            }
            for row in rows
        ]

    def update_plan(
        self,
        goal_id: str,
        plan: dict[str, Any],
        title: str,
        criteria: list[str],
        estimated_duration: str,
    ) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table("goals")
            .update(
                {
                    "title": title,
                    "description": plan["description"],
                    "success_criteria": criteria,
                    "estimated_duration": estimated_duration,
                    "plan_json": plan,
                    "status": "draft",
                }
            )
            .eq("id", goal_id)
            .select("*"),
            "updating a goal plan",
        )
        if not rows:
            return None
        self._replace_milestones(goal_id, plan)
        return self._with_schedule_preferences(rows[0])

    def set_goal_status(self, goal_id: str, status: str) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table("goals")
            .update({"status": status})
            .eq("id", goal_id)
            .select("*"),
            "updating goal status",
        )
        return self._with_schedule_preferences(rows[0]) if rows else None

    def approve_goal(
        self,
        goal_id: str,
        decomposition: list[dict[str, Any]],
        due_dates: list[str],
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        goal_rows = self._execute(
            self.client.table("goals").select("*").eq("id", goal_id).limit(1),
            "reading a goal for approval",
        )
        if not goal_rows:
            raise KeyError("Goal not found.")
        goal = self._with_schedule_preferences(goal_rows[0])
        if goal["status"] == "approved":
            return goal, self.list_tasks(goal_id)
        if len(decomposition) != len(due_dates):
            raise ValueError("Each decomposed task must receive one due date.")

        task_payloads = []
        for item in decomposition:
            task_payloads.append(
                {
                    "id": str(uuid.uuid4()),
                    "goal_id": goal_id,
                    "agent": goal["agent"],
                    "title": item["title"],
                    "description": item["description"],
                    "acceptance_criteria": item["acceptance_criteria"],
                    "time_box": item.get("time_box"),
                    "status": "pending",
                    "order_index": item["step"],
                    "priority": item.get("priority", "medium"),
                    "estimated_hours": estimate_task_hours(item),
                    "board_column": "todo",
                }
            )
        created_tasks = self._execute(
            self.client.table("tasks").insert(task_payloads).select("*"),
            "creating approved tasks",
        )
        schedule = self._ensure_schedule(goal)
        schedule_items = [
            {
                "schedule_id": schedule["id"],
                "task_id": task["id"],
                "scheduled_date": due_date,
            }
            for task, due_date in zip(created_tasks, due_dates)
        ]
        if schedule_items:
            self._execute(
                self.client.table("schedule_items").insert(schedule_items),
                "saving task schedule items",
            )
        updated = self._execute(
            self.client.table("goals")
            .update({"status": "approved"})
            .eq("id", goal_id)
            .select("*"),
            "approving a goal",
        )
        if not updated:
            raise SupabaseStoreError("Supabase did not return the approved goal.")
        self._record_activity(
            goal["user_id"],
            "goal_approved",
            {"goal_id": goal_id, "task_count": len(created_tasks)},
        )
        return self._with_schedule_preferences(updated[0]), self.list_tasks(goal_id)

    def create_task(
        self,
        goal_id: str,
        item: dict[str, Any],
        due_date: str,
    ) -> dict[str, Any]:
        goal_rows = self._execute(
            self.client.table("goals").select("*").eq("id", goal_id).limit(1),
            "reading a goal for task creation",
        )
        if not goal_rows:
            raise KeyError("Goal not found.")
        goal = self._with_schedule_preferences(goal_rows[0])
        task = self._execute(
            self.client.table("tasks")
            .insert(
                {
                    "id": str(uuid.uuid4()),
                    "goal_id": goal_id,
                    "agent": goal["agent"],
                    "title": item["title"],
                    "description": item["description"],
                    "acceptance_criteria": item["acceptance_criteria"],
                    "time_box": item.get("time_box"),
                    "status": "pending",
                    "order_index": item["step"],
                    "priority": item.get("priority", "medium"),
                    "estimated_hours": estimate_task_hours(item),
                    "board_column": "todo",
                }
            )
            .select("*"),
            "creating a task",
        )
        if not task:
            raise SupabaseStoreError("Supabase did not return the created task.")
        schedule = self._ensure_schedule(goal)
        self._execute(
            self.client.table("schedule_items").insert(
                {
                    "schedule_id": schedule["id"],
                    "task_id": task[0]["id"],
                    "scheduled_date": due_date,
                }
            ),
            "scheduling a task",
        )
        self._record_activity(
            goal["user_id"],
            "task_created",
            {"goal_id": goal_id, "task_id": task[0]["id"]},
        )
        return _task_dict(task[0], due_date)

    def save_schedule(
        self,
        goal_id: str,
        preferences: dict[str, Any],
        due_dates: dict[str, str | None],
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        goal_rows = self._execute(
            self.client.table("goals").select("*").eq("id", goal_id).limit(1),
            "reading a goal for schedule update",
        )
        if not goal_rows:
            raise KeyError("Goal not found.")
        goal = self._with_schedule_preferences(goal_rows[0])
        self._execute(
            self.client.table("goals")
            .update({"schedule_preferences": preferences})
            .eq("id", goal_id),
            "saving schedule preferences",
        )
        schedule = self._ensure_schedule(goal, preferences)
        existing_items = self._schedule_items(schedule["id"])
        item_by_task = {str(item["task_id"]): item for item in existing_items}
        task_rows = {str(task["id"]): task for task in self._task_rows(goal_id)}
        for task_id, due_date in due_dates.items():
            task = task_rows.get(task_id)
            if task is None or task.get("status") == "completed":
                continue
            existing = item_by_task.get(task_id)
            if existing:
                self._execute(
                    self.client.table("schedule_items")
                    .update({"scheduled_date": due_date})
                    .eq("id", existing["id"]),
                    "updating a scheduled task",
                )
            else:
                self._execute(
                    self.client.table("schedule_items").insert(
                        {
                            "schedule_id": schedule["id"],
                            "task_id": task_id,
                            "scheduled_date": due_date,
                        }
                    ),
                    "adding a scheduled task",
                )
        updated_goal = self.get_goal(goal["user_id"], goal_id, goal["agent"])
        if updated_goal is None:
            raise SupabaseStoreError("Supabase lost the goal while saving its schedule.")
        return updated_goal, self.list_tasks(goal_id)

    def clear_schedule(
        self,
        user_id: str,
        goal_id: str,
        agent: str,
    ) -> bool:
        goal = self.get_goal(user_id, goal_id, agent)
        if goal is None:
            return False
        schedule = self._schedule_for_goal(goal_id, user_id)
        if schedule:
            self._execute(
                self.client.table("schedule_items")
                .delete()
                .eq("schedule_id", schedule["id"]),
                "clearing scheduled task dates",
            )
            self._execute(
                self.client.table("schedules")
                .update({"preferences": dict(DEFAULT_SCHEDULE_PREFERENCES)})
                .eq("id", schedule["id"])
                .eq("user_id", user_id),
                "resetting schedule preferences",
            )
        self._execute(
            self.client.table("goals")
            .update({"schedule_preferences": dict(DEFAULT_SCHEDULE_PREFERENCES)})
            .eq("id", goal_id)
            .eq("user_id", user_id),
            "resetting goal schedule preferences",
        )
        return True

    def update_task_schedule(
        self,
        task_id: str,
        due_date: str,
        priority: str | None,
        estimated_hours: float | None,
    ) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table("tasks")
            .select("*")
            .eq("id", task_id)
            .neq("status", "completed")
            .limit(1),
            "reading a task for schedule update",
        )
        if not rows:
            return None
        task = rows[0]
        goal_rows = self._execute(
            self.client.table("goals")
            .select("*")
            .eq("id", task["goal_id"])
            .limit(1),
            "reading task goal",
        )
        if not goal_rows:
            return None
        goal = self._with_schedule_preferences(goal_rows[0])
        schedule = self._ensure_schedule(goal)
        schedule_items = self._schedule_items(schedule["id"])
        existing = next(
            (item for item in schedule_items if str(item["task_id"]) == task_id),
            None,
        )
        if existing:
            self._execute(
                self.client.table("schedule_items")
                .update({"scheduled_date": due_date})
                .eq("id", existing["id"]),
                "updating a task due date",
            )
        else:
            self._execute(
                self.client.table("schedule_items").insert(
                    {
                        "schedule_id": schedule["id"],
                        "task_id": task_id,
                        "scheduled_date": due_date,
                    }
                ),
                "creating a task due date",
            )
        updates: dict[str, Any] = {}
        if priority is not None:
            updates["priority"] = priority
        if estimated_hours is not None:
            updates["estimated_hours"] = estimated_hours
        if updates:
            self._execute(
                self.client.table("tasks").update(updates).eq("id", task_id),
                "updating task scheduling metadata",
            )
        refreshed = self._execute(
            self.client.table("tasks").select("*").eq("id", task_id).limit(1),
            "reading the updated task",
        )
        return _task_dict(refreshed[0], due_date) if refreshed else None

    def delete_goal(self, user_id: str, goal_id: str, agent: str) -> bool:
        goal = self.get_goal(user_id, goal_id, agent)
        if goal is None:
            return False
        tasks = self._task_rows(goal_id)
        task_ids = [str(task["id"]) for task in tasks]
        schedules = self._execute(
            self.client.table("schedules")
            .select("id")
            .eq("goal_id", goal_id)
            .eq("user_id", user_id),
            "reading goal schedules for deletion",
        )
        schedule_ids = [str(item["id"]) for item in schedules]
        self._execute(
            self.client.table("notifications").delete()
            .eq("goal_id", goal_id).eq("user_id", user_id),
            "deleting goal notifications",
        )
        self._execute(
            self.client.table("goal_chat").delete().eq("goal_id", goal_id),
            "deleting goal chat",
        )
        self._execute(
            self.client.table("goal_milestones").delete().eq("goal_id", goal_id),
            "deleting goal milestones",
        )
        if task_ids:
            self._execute(
                self.client.table("task_verifications").delete().in_("task_id", task_ids),
                "deleting task verification history",
            )
        if schedule_ids:
            self._execute(
                self.client.table("schedule_items").delete().in_("schedule_id", schedule_ids),
                "deleting schedule items",
            )
            self._execute(
                self.client.table("schedules").delete().in_("id", schedule_ids),
                "deleting schedules",
            )
        if task_ids:
            self._execute(
                self.client.table("tasks").delete().in_("id", task_ids),
                "deleting goal tasks",
            )
        self._execute(
            self.client.table("goals")
            .delete()
            .eq("id", goal_id)
            .eq("user_id", user_id),
            "deleting a goal",
        )
        return True

    def delete_task(self, user_id: str, task_id: str, agent: str) -> bool:
        row = self.get_task(user_id, task_id, agent)
        if row is None:
            return False
        task, _goal = row
        self._execute(
            self.client.table("task_verifications").delete().eq("task_id", task_id),
            "deleting task verifications",
        )
        schedules = self._execute(
            self.client.table("schedules")
            .select("id")
            .eq("goal_id", task["goal_id"])
            .eq("user_id", user_id),
            "reading task schedules",
        )
        schedule_ids = [str(item["id"]) for item in schedules]
        if schedule_ids:
            self._execute(
                self.client.table("schedule_items")
                .delete()
                .eq("task_id", task_id)
                .in_("schedule_id", schedule_ids),
                "deleting task schedule items",
            )
        self._execute(
            self.client.table("tasks").delete().eq("id", task_id),
            "deleting a task",
        )
        return True

    def move_task(self, task_id: str, column: str) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table("tasks")
            .update({"board_column": column})
            .eq("id", task_id)
            .select("*"),
            "moving a task",
        )
        if not rows:
            return None
        schedule = self._schedule_for_goal(str(rows[0]["goal_id"]))
        return self._tasks_with_schedule_items(
            rows,
            schedule["id"] if schedule else None,
        )[0]

    def _get_goal_owner(self, goal_id: str) -> str | None:
        rows = self._execute(
            self.client.table("goals").select("user_id").eq("id", goal_id).limit(1),
            "reading task owner",
        )
        return str(rows[0]["user_id"]) if rows else None

    def latest_verification(self, task_id: str) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table("task_verifications")
            .select("*")
            .eq("task_id", task_id)
            .order("created_at", desc=True)
            .limit(1),
            "reading task verification",
        )
        return _verification_dict(rows[0]) if rows else None

    def create_verification(
        self,
        task_id: str,
        questions: list[str],
    ) -> dict[str, Any]:
        rows = self._execute(
            self.client.table("task_verifications")
            .insert(
                {
                    "task_id": task_id,
                    "questions": questions,
                    "answers": [],
                    "artifact": None,
                    "score": 0.0,
                    "passed": False,
                    "feedback": [],
                    "summary": "Verification has not been submitted.",
                }
            )
            .select("*"),
            "creating task verification questions",
        )
        if not rows:
            raise SupabaseStoreError("Supabase did not return the saved verification.")
        return _verification_dict(rows[0])

    def save_verification_result(
        self,
        task_id: str,
        verification_id: str,
        answers: list[str],
        artifact: str | None,
        grade: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        verification_rows = self._execute(
            self.client.table("task_verifications")
            .update(
                {
                    "answers": answers,
                    "artifact": artifact,
                    "score": grade["score"],
                    "passed": grade["passed"],
                    "feedback": grade["feedback"],
                    "summary": grade["summary"],
                }
            )
            .eq("task_id", task_id)
            .eq("id", verification_id)
            .select("*"),
            "saving task verification results",
        )
        if not verification_rows:
            return None
        task_rows = self._execute(
            self.client.table("tasks")
            .select("*")
            .eq("id", task_id)
            .limit(1),
            "reading the verified task",
        )
        if not task_rows:
            return None
        task_row = task_rows[0]
        if grade["passed"]:
            updated = self._execute(
                self.client.table("tasks")
                .update(
                    {
                        "status": "completed",
                        "board_column": "done",
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
                .eq("id", task_id)
                .select("*"),
                "marking a verified task complete",
            )
            if not updated:
                raise SupabaseStoreError(
                    "Supabase did not confirm the task completion update."
                )
            task_row = updated[0]
            owner_id = self._get_goal_owner(str(task_row["goal_id"]))
            if owner_id:
                self._record_activity(
                    owner_id,
                    "task_completed",
                    {"task_id": task_id, "goal_id": str(task_row["goal_id"]), "score": grade["score"]},
                )
        schedule = self._schedule_for_goal(str(task_row["goal_id"]))
        items = self._tasks_with_schedule_items(
            [task_row],
            schedule["id"] if schedule else None,
        )
        return _verification_dict(verification_rows[0]), items[0]

    def create_notification(
        self,
        user_id: str,
        goal_id: str,
        category: str,
        title: str,
        message: str,
        dedupe_key: str | None = None,
    ) -> dict[str, Any]:
        if dedupe_key:
            existing = self._execute(
                self.client.table("notifications")
                .select("*")
                .eq("user_id", user_id)
                .eq("goal_id", goal_id)
                .eq("dedupe_key", dedupe_key)
                .limit(1),
                "checking notification duplicates",
            )
            if existing:
                return _notification_dict(existing[0])
        rows = self._execute(
            self.client.table("notifications")
            .insert(
                {
                    "user_id": user_id,
                    "goal_id": goal_id,
                    "category": category,
                    "title": title,
                    "message": message,
                    "is_read": False,
                    "dedupe_key": dedupe_key,
                }
            )
            .select("*"),
            "saving a notification",
        )
        if not rows:
            raise SupabaseStoreError("Supabase did not return the saved notification.")
        return _notification_dict(rows[0])

    def list_notifications(
        self,
        user_id: str,
        goal_id: str,
        include_dismissed: bool = False,
    ) -> list[dict[str, Any]]:
        rows = self._execute(
            self.client.table("notifications")
            .select("*")
            .eq("user_id", user_id)
            .eq("goal_id", goal_id)
            .order("created_at", desc=True),
            "reading notifications",
        )
        if not include_dismissed:
            rows = [row for row in rows if row.get("dismissed_at") is None]
        return [_notification_dict(row) for row in rows]

    def mark_notifications_read(
        self,
        user_id: str,
        goal_id: str,
        notification_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        query = (
            self.client.table("notifications")
            .update({"is_read": True})
            .eq("user_id", user_id)
            .eq("goal_id", goal_id)
            .eq("is_read", False)
            .is_("dismissed_at", "null")
        )
        if notification_ids is not None:
            if not notification_ids:
                return []
            query = query.in_("id", notification_ids)
        return [
            _notification_dict(row)
            for row in self._execute(query.select("*"), "marking notifications as read")
        ]

    def snooze_notification(
        self,
        user_id: str,
        notification_id: str,
        snoozed_until: str,
    ) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table("notifications")
            .update({"snoozed_until": snoozed_until})
            .eq("user_id", user_id)
            .eq("id", notification_id)
            .is_("dismissed_at", "null")
            .select("*"),
            "snoozing a notification",
        )
        return _notification_dict(rows[0]) if rows else None

    def dismiss_notification(
        self,
        user_id: str,
        notification_id: str,
    ) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table("notifications")
            .update({"dismissed_at": datetime.now(timezone.utc).isoformat()})
            .eq("user_id", user_id)
            .eq("id", notification_id)
            .is_("dismissed_at", "null")
            .select("*"),
            "dismissing a notification",
        )
        return _notification_dict(rows[0]) if rows else None

    def record_reschedule_decisions(
        self,
        user_id: str,
        goal_id: str,
        old_tasks: list[dict[str, Any]],
        new_dates: dict[str, str],
        reason: str,
        ai_response: dict[str, Any],
    ) -> None:
        schedule = self._schedule_for_goal(goal_id, user_id)
        if schedule is None:
            raise SupabaseStoreError("Supabase could not find the schedule being rescheduled.")
        rows = []
        for task in old_tasks:
            new_date = new_dates.get(task["id"])
            if new_date is None or new_date == task.get("due_date"):
                continue
            rows.append(
                {
                    "user_id": user_id,
                    "goal_id": goal_id,
                    "task_id": task["id"],
                    "schedule_id": schedule["id"],
                    "original_date": task.get("due_date"),
                    "new_date": new_date,
                    "reason": reason,
                    "ai_response": ai_response,
                }
            )
        if rows:
            self._execute(
                self.client.table("reschedule_decisions").insert(rows),
                "recording AI reschedule decisions",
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
        query = (
            self.client.table("reports")
            .select("*")
            .eq("user_id", user_id)
            .eq("report_type", report_type)
        )
        if goal_id is not None:
            query = query.eq("goal_id", goal_id)
        existing = self._execute(query.limit(1), "checking daily analytics report")
        if existing:
            self._execute(
                self.client.table("reports")
                .update({"data": metrics})
                .eq("id", existing[0]["id"]),
                "updating analytics history",
            )
        else:
            self._execute(
                self.client.table("reports").insert(
                    {
                        "user_id": user_id,
                        "goal_id": goal_id,
                        "report_type": report_type,
                        "data": metrics,
                    }
                ),
                "saving analytics history",
            )

    def sync_reschedule_notifications(
        self,
        user_id: str,
        goal_id: str,
    ) -> None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        decisions = self._execute(
            self.client.table("reschedule_decisions")
            .select("*")
            .eq("user_id", user_id)
            .eq("goal_id", goal_id)
            .gte("created_at", cutoff)
            .order("created_at", desc=True),
            "reading recent reschedule decisions",
        )
        for decision in decisions:
            self.create_notification(
                user_id,
                goal_id,
                "reschedule",
                "Schedule updated",
                decision.get("reason") or "BearX changed the schedule.",
                dedupe_key=f"reschedule:{decision['id']}",
            )

    def analytics_history(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        reports_query = (
            self.client.table("reports")
            .select("*")
            .eq("user_id", user_id)
            .like("report_type", "goal_analytics_%")
            .order("generated_at", desc=True)
            .limit(90)
        )
        activity_query = (
            self.client.table("user_activity")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(100)
        )
        reports = self._execute(reports_query, "reading analytics history")
        activity = self._execute(activity_query, "reading recent user activity")
        if goal_id is not None:
            reports = [row for row in reports if row.get("goal_id") == goal_id]
            activity = [
                row for row in activity
                if (row.get("metadata") or {}).get("goal_id") == goal_id
            ]
        return reports, activity

    def get_schedules(
        self,
        user_id: str,
        goal_id: str | None = None,
    ) -> list[dict[str, Any]]:
        query = (
            self.client.table("schedules")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
        )
        if goal_id is not None:
            query = query.eq("goal_id", goal_id)
        schedules = self._execute(query, "listing schedules")
        result = []
        for schedule in schedules:
            goal = self.get_goal(user_id, str(schedule["goal_id"]))
            if goal is None:
                continue
            result.append(
                {
                    "schedule_id": str(schedule["id"]),
                    "goal_id": goal["id"],
                    "title": schedule.get("title") or goal["goal_title"],
                    "target_deadline": goal.get("target_deadline"),
                    "schedule_preferences": schedule.get("preferences")
                    or goal["schedule_preferences"],
                    "tasks": self._tasks_with_schedule_items(
                        self._task_rows(goal["id"]),
                        str(schedule["id"]),
                    ),
                }
            )
        return result
