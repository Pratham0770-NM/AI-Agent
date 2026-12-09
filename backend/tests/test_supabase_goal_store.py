import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from fnmatch import fnmatch
from typing import Any

from app.services.supabase_goal_store import SupabaseGoalStore


class FakeResponse:
    def __init__(self, data: Any) -> None:
        self.data = data


class FakeQuery:
    def __init__(self, client, table: str) -> None:
        self.client = client
        self.table_name = table
        self.operation = "select"
        self.payload: Any = None
        self.filters: list[tuple[str, str, Any]] = []
        self.columns = "*"
        self.limit_value: int | None = None
        self.ordering: tuple[str, bool] | None = None
        self.conflict_column: str | None = None

    def select(self, columns: str = "*"):
        self.columns = columns
        return self

    def insert(self, payload):
        self.operation = "insert"
        self.payload = payload
        return self

    def upsert(self, payload, on_conflict: str | None = None):
        self.operation = "upsert"
        self.payload = payload
        self.conflict_column = on_conflict
        return self

    def update(self, payload):
        self.operation = "update"
        self.payload = payload
        return self

    def delete(self):
        self.operation = "delete"
        return self

    def eq(self, column: str, value):
        self.filters.append(("eq", column, value))
        return self

    def neq(self, column: str, value):
        self.filters.append(("neq", column, value))
        return self

    def in_(self, column: str, values):
        self.filters.append(("in", column, values))
        return self

    def is_(self, column: str, value):
        self.filters.append(("is", column, value))
        return self

    def gte(self, column: str, value):
        self.filters.append(("gte", column, value))
        return self

    def like(self, column: str, value):
        self.filters.append(("like", column, value))
        return self

    def order(self, column: str, desc: bool = False):
        self.ordering = (column, desc)
        return self

    def limit(self, value: int):
        self.limit_value = value
        return self

    def _matches(self, row: dict[str, Any]) -> bool:
        for operation, column, value in self.filters:
            actual = row.get(column)
            if operation == "eq" and actual != value:
                return False
            if operation == "neq" and actual == value:
                return False
            if operation == "in" and actual not in value:
                return False
            if operation == "is" and ((value == "null") != (actual is None)):
                return False
            if operation == "gte" and (actual is None or actual < value):
                return False
            if operation == "like" and not fnmatch(actual or "", value.replace("%", "*")):
                return False
        return True

    def _project(self, row: dict[str, Any]) -> dict[str, Any]:
        if self.columns == "*":
            return dict(row)
        keys = [item.strip() for item in self.columns.split(",")]
        return {key: row.get(key) for key in keys}

    def execute(self):
        rows = self.client.tables.setdefault(self.table_name, [])
        if self.operation in {"insert", "upsert"}:
            payloads = self.payload if isinstance(self.payload, list) else [self.payload]
            result = []
            for payload in payloads:
                row = dict(payload)
                if self.operation == "upsert" and self.conflict_column:
                    existing = next(
                        (
                            item for item in rows
                            if item.get(self.conflict_column) == row.get(self.conflict_column)
                        ),
                        None,
                    )
                    if existing:
                        existing.update(row)
                        result.append(dict(existing))
                        continue
                row.setdefault("id", str(uuid.uuid4()))
                row.setdefault("created_at", datetime.now(timezone.utc).isoformat())
                row.setdefault("status", "pending" if self.table_name == "tasks" else "draft")
                row.setdefault("preferences", {})
                row.setdefault("is_read", False)
                rows.append(row)
                result.append(dict(row))
            return FakeResponse(result)

        selected = [row for row in rows if self._matches(row)]
        if self.operation == "update":
            for row in selected:
                row.update(self.payload)
            selected = [dict(row) for row in selected]
        elif self.operation == "delete":
            self.client.tables[self.table_name] = [
                row for row in rows if not self._matches(row)
            ]
            selected = [dict(row) for row in selected]
        else:
            selected = [dict(row) for row in selected]

        if self.ordering:
            key, descending = self.ordering
            selected.sort(key=lambda row: row.get(key) or "", reverse=descending)
        if self.limit_value is not None:
            selected = selected[: self.limit_value]
        return FakeResponse([self._project(row) for row in selected])


class FakeSupabaseClient:
    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {}

    def table(self, name: str) -> FakeQuery:
        return FakeQuery(self, name)


class SupabaseGoalStoreTests(unittest.TestCase):
    def create_approved_task(self, client: FakeSupabaseClient):
        store = SupabaseGoalStore(client)
        user = {
            "id": str(uuid.uuid4()),
            "email": "supabase-user@example.test",
            "name": "Supabase User",
        }
        store.ensure_user(user)
        goal = store.create_goal(
            user["id"],
            "pathfinder",
            "Learn Python",
            {
                "goal_title": "Learn Python",
                "description": "Build a small program.",
                "success_criteria": ["Run the program."],
                "estimated_duration": "1 week",
                "task_plan": [
                    {"step": 1, "title": "Build", "detail": "Build a small program."}
                ],
            },
            None,
        )
        _approved_goal, tasks = store.approve_goal(
            goal["id"],
            [
                {
                    "step": 1,
                    "title": "Build",
                    "description": "Build a small program.",
                    "acceptance_criteria": "Run the program.",
                }
            ],
            [date.today().isoformat()],
        )
        return store, user, goal, tasks[0]

    def test_goal_approval_persists_tasks_and_timeline_to_supabase_tables(self) -> None:
        client = FakeSupabaseClient()
        store = SupabaseGoalStore(client)
        user = {
            "id": str(uuid.uuid4()),
            "email": "supabase-user@example.test",
            "name": "Supabase User",
        }
        store.ensure_user(user)
        goal = store.create_goal(
            user["id"],
            "pathfinder",
            "Learn Python",
            {
                "goal_title": "Learn Python",
                "description": "Build a small program.",
                "success_criteria": ["Run the program."],
                "estimated_duration": "3 weeks",
                "task_plan": [
                    {"step": number, "title": f"Milestone {number}", "detail": f"Learn {number}"}
                    for number in range(1, 4)
                ],
            },
            None,
        )
        decomposition = [
            {
                "step": number,
                "title": f"Task {number}",
                "description": f"Complete item {number}.",
                "acceptance_criteria": "Demonstrate the result.",
            }
            for number in range(1, 4)
        ]
        due_dates = [
            (date.today()).isoformat(),
            (date.today()).isoformat(),
            (date.today()).isoformat(),
        ]
        approved_goal, tasks = store.approve_goal(goal["id"], decomposition, due_dates)

        self.assertEqual(approved_goal["status"], "approved")
        self.assertEqual(len(tasks), 3)
        self.assertEqual(tasks[0]["status"], "not_completed")
        self.assertEqual(tasks[0]["due_date"], due_dates[0])
        self.assertEqual(len(client.tables["goals"]), 1)
        self.assertEqual(len(client.tables["goal_milestones"]), 3)
        self.assertEqual(len(client.tables["tasks"]), 3)
        self.assertEqual(len(client.tables["schedules"]), 1)
        self.assertEqual(len(client.tables["schedule_items"]), 3)
        self.assertEqual(
            client.tables["user_activity"][-1]["activity_type"],
            "goal_approved",
        )

    def test_verification_result_completes_task_and_records_activity(self) -> None:
        client = FakeSupabaseClient()
        store, user, _goal, task = self.create_approved_task(client)
        verification = store.create_verification(task["id"], ["How did you build it?"])

        saved_verification, saved_task = store.save_verification_result(
            task["id"],
            verification["id"],
            ["I built it with a short Python script."],
            None,
            {
                "score": 0.9,
                "passed": True,
                "feedback": ["Clear explanation."],
                "summary": "The answer demonstrates the task outcome.",
            },
        )

        self.assertTrue(saved_verification["passed"])
        self.assertEqual(saved_verification["feedback"], ["Clear explanation."])
        self.assertEqual(saved_task["status"], "completed")
        self.assertEqual(client.tables["tasks"][0]["board_column"], "done")
        self.assertEqual(
            client.tables["user_activity"][-1]["activity_type"],
            "task_completed",
        )
        self.assertEqual(client.tables["user_activity"][-1]["user_id"], user["id"])

    def test_reschedule_analytics_and_notification_records_are_persisted(self) -> None:
        client = FakeSupabaseClient()
        store, user, goal, task = self.create_approved_task(client)
        new_date = (date.today() + timedelta(days=1)).isoformat()

        store.record_reschedule_decisions(
            user["id"],
            goal["id"],
            [task],
            {task["id"]: new_date},
            "I missed yesterday.",
            {
                "what_changed": "Moved the remaining task.",
                "assistant_reply": "The schedule has been updated.",
            },
        )
        metrics = {"total_tasks": 1, "completed_tasks": 0, "completion_percent": 0}
        store.record_analytics_report(user["id"], goal["id"], metrics)
        store.sync_reschedule_notifications(user["id"], goal["id"])

        self.assertEqual(len(client.tables["reschedule_decisions"]), 1)
        self.assertEqual(client.tables["reschedule_decisions"][0]["new_date"], new_date)
        self.assertEqual(client.tables["reports"][0]["data"], metrics)
        notifications = store.list_notifications(user["id"], goal["id"])
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0]["category"], "reschedule")
        marked = store.mark_notifications_read(
            user["id"],
            goal["id"],
            [notifications[0]["id"]],
        )
        self.assertTrue(marked[0]["is_read"])
