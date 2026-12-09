import os
import unittest
import uuid
from datetime import date, timedelta
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import app.database as database
from app.api import goal_routes
from app.api.goal_routes import GoalMode
from app.config import ConfigurationError
from app.main import app
from app.middleware.rate_limit import request_rate_limiter
from app.models import Base
from app.services.goal_store import goal_dashboard_store
from app.services.local_demo_goal_store import LocalDemoGoalStore
from fastapi.testclient import TestClient


class SQLiteGoalStoreAdapter:
    def __init__(self, store) -> None:
        self.store = store

    def __getattr__(self, name):
        return getattr(self.store, name)

    def ensure_user(self, _user) -> None:
        return None

    def record_reschedule_decisions(
        self,
        user_id,
        goal_id,
        _old_tasks,
        _new_dates,
        reason,
        ai_response,
    ) -> None:
        self.store.create_notification(
            user_id,
            goal_id,
            "reschedule",
            "Schedule updated",
            ai_response.get("assistant_reply") or reason,
        )

    def sync_reschedule_notifications(self, _user_id, _goal_id) -> None:
        return None

    def record_analytics_report(self, _user_id, _goal_id, _metrics) -> None:
        return None

    def analytics_history(self, _user_id, _goal_id=None):
        return [], []


class GoalApiTests(unittest.TestCase):
    def setUp(self) -> None:
        database.configure_database("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(database.engine)
        request_rate_limiter.clear()
        goal_dashboard_store.clear()
        self.store_patch = patch.object(
            goal_routes,
            "store",
            SQLiteGoalStoreAdapter(goal_dashboard_store),
        )
        self.store_patch.start()
        self.client = TestClient(app)
        response = self.client.post(
            "/auth/register",
            json={
                "name": "Goal Tester",
                "email": f"{uuid.uuid4()}@example.test",
                "password": "SecurePass123",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)

    def tearDown(self) -> None:
        self.client.close()
        self.store_patch.stop()
        goal_dashboard_store.clear()
        database.engine.dispose()
        request_rate_limiter.clear()

    @staticmethod
    def fake_agent(agent, mode, context, operation="default"):
        if mode == GoalMode.ANALYZE:
            if agent == "momentum":
                return {
                    "sprint_goal": "Ship a portfolio MVP",
                    "description": "Publish a small portfolio this week.",
                    "acceptance_criteria": ["Portfolio is publicly reachable."],
                    "estimated_duration": "5 days",
                    "task_plan": [
                        {"step": n, "title": f"Sprint task {n}", "detail": f"Visible deliverable {n}", "time_box": "2 hours"}
                        for n in range(1, 4)
                    ],
                }
            return {
                "goal_title": "Learn Python basics",
                "description": "Build up to a working Python project.",
                "success_criteria": ["Build and run one command-line project."],
                "estimated_duration": "3 weeks",
                "task_plan": [
                    {"step": n, "title": f"Milestone {n}", "detail": f"Demonstrate skill {n}"}
                    for n in range(1, 4)
                ],
            }
        if mode == GoalMode.CORRECT:
            if not context.get("chat_history"):
                raise AssertionError("Correction requests must include recent chat history.")
            plan = context["current_plan"]
            revised = dict(plan)
            if agent == "momentum":
                revised = {
                    "sprint_goal": "Ship the revised portfolio MVP",
                    "description": "Publish a smaller portfolio this week.",
                    "acceptance_criteria": ["Portfolio is publicly reachable."],
                    "task_plan": plan["task_plan"],
                }
            else:
                revised = {
                    "goal_title": "Learn Python by building",
                    "description": "Build up to a working Python project.",
                    "success_criteria": ["Build and run one command-line project."],
                    "task_plan": plan["task_plan"],
                }
            return {
                "what_changed": "Adjusted the plan to match the feedback.",
                "revised_plan": revised,
                "assistant_reply": "I updated the plan while keeping the rest intact.",
            }
        if mode == GoalMode.DECOMPOSE:
            return {
                "tasks": [
                    {
                        "step": step["step"],
                        "title": step["title"],
                        "description": step["detail"],
                        "acceptance_criteria": "Show the deliverable works.",
                        **({"time_box": step["time_box"]} if agent == "momentum" else {}),
                    }
                    for step in context["plan"]["task_plan"]
                ]
            }
        if mode == GoalMode.EXAMINE and operation == "questions":
            if agent == "momentum":
                return {
                    "asks": [
                        "Paste an artifact link or describe what you shipped",
                        "Write 2 lines: what worked, what didn't",
                    ]
                }
            return {
                "questions": [
                    "Explain the concept in your own words.",
                    "Apply it to a small scenario.",
                    "Why does it matter?",
                ]
            }
        if mode == GoalMode.EXAMINE and operation == "grade":
            return {
                "score": 0.8,
                "passed": True,
                "feedback": ["Good explanation."] * len(context["answers"]),
                "summary": "The response demonstrates understanding.",
            }
        if mode == GoalMode.RESCHEDULE:
            preferences = context["schedule_preferences"]
            unavailable = set(preferences["unavailable_dates"])
            candidate = date.today() + timedelta(days=1)
            task_dates = []
            for task in context["pending_tasks"]:
                while (
                    candidate.weekday() not in preferences["work_days"]
                    or candidate.isoformat() in unavailable
                ):
                    candidate += timedelta(days=1)
                task_dates.append(
                    {"task_id": task["id"], "due_date": candidate.isoformat()}
                )
                candidate += timedelta(days=1)
            return {
                "task_dates": task_dates,
                "what_changed": "Moved pending work to the next available days.",
                "assistant_reply": "The remaining work now follows your updated constraint.",
            }
        raise AssertionError(f"Unexpected agent operation: {agent} {mode} {operation}")

    def run_flow(self, agent: str) -> None:
        details = "I want to achieve a measurable learning or project goal."
        with patch("app.api.goal_routes.run_goal_agent", side_effect=self.fake_agent):
            analyzed = self.client.post(
                "/api/goal/analyze",
                json={
                    "agent": agent,
                    "details": details,
                    "constraints": "Keep the weekly time commitment realistic.",
                    "target_deadline": (date.today() + timedelta(days=2)).isoformat(),
                },
            )
            self.assertEqual(analyzed.status_code, 200, analyzed.text)
            draft = analyzed.json()
            self.assertEqual(draft["agent"], agent)
            self.assertEqual(draft["status"], "draft")
            self.assertEqual(draft["goal_id"], draft["goalId"])
            self.assertIn("Constraints:", draft["details"])
            reopened_client = TestClient(app)
            reopened_client.cookies.update(self.client.cookies)
            persisted_goal = reopened_client.get(f"/api/goals/current?agent={agent}")
            self.assertEqual(persisted_goal.status_code, 200, persisted_goal.text)
            self.assertEqual(persisted_goal.json()["goal"]["goalId"], draft["goalId"])
            reopened_client.close()

            correction_thread = self.client.post(
                "/api/goal/not-approve",
                json={"agent": agent, "goalId": draft["goalId"]},
            )
            self.assertEqual(correction_thread.status_code, 200, correction_thread.text)
            self.assertEqual(correction_thread.json()["chat"]["role"], "assistant")
            self.assertEqual(correction_thread.json()["chat_thread_id"], draft["goal_id"])

            corrected = self.client.post(
                "/api/goal/chat",
                json={
                    "agent": agent,
                    "goalId": draft["goalId"],
                    "message": "Make the first milestone smaller and keep the schedule realistic.",
                },
            )
            self.assertEqual(corrected.status_code, 200, corrected.text)
            self.assertEqual(corrected.json()["goal"]["status"], "draft")
            self.assertTrue(corrected.json()["what_changed"])

            approved = self.client.post(
                "/api/goal/approve",
                json={"agent": agent, "goalId": draft["goalId"]},
            )
            self.assertEqual(approved.status_code, 200, approved.text)
            tasks = approved.json()["tasks"]
            self.assertEqual(len(tasks), 3)
            self.assertTrue(
                all(
                    task["due_date"] <= (date.today() + timedelta(days=2)).isoformat()
                    for task in tasks
                )
            )
            tomorrow = date.today() + timedelta(days=1)
            scheduled = self.client.post(
                "/api/schedule/plan",
                json={
                    "agent": agent,
                    "goalId": draft["goalId"],
                    "hours_per_day": 1,
                    "work_days": list(range(7)),
                    "unavailable_dates": [tomorrow.isoformat()],
                },
            )
            self.assertEqual(scheduled.status_code, 200, scheduled.text)
            tasks = scheduled.json()["tasks"]
            scheduled_dates = [task["due_date"] for task in tasks]
            self.assertEqual(len(set(scheduled_dates)), len(tasks))
            self.assertNotIn(tomorrow.isoformat(), scheduled_dates)
            self.assertTrue(scheduled.json()["deadline_conflict"])
            self.assertEqual(
                scheduled.json()["schedule"]["schedule_preferences"]["hours_per_day"],
                1,
            )
            manually_scheduled = self.client.patch(
                f"/api/tasks/{tasks[1]['id']}/schedule",
                json={
                    "agent": agent,
                    "due_date": (date.today() + timedelta(days=10)).isoformat(),
                    "priority": "high",
                    "estimated_hours": 3.5,
                },
            )
            self.assertEqual(manually_scheduled.status_code, 200, manually_scheduled.text)
            self.assertEqual(manually_scheduled.json()["task"]["priority"], "high")
            self.assertEqual(manually_scheduled.json()["task"]["estimated_hours"], 3.5)
            listed_tasks = self.client.get(f"/api/tasks?goalId={draft['goal_id']}")
            self.assertEqual(listed_tasks.status_code, 200, listed_tasks.text)
            tasks = listed_tasks.json()["tasks"]
            first_task = tasks[0]
            self.assertTrue(first_task["due_date"])
            schedule = self.client.get(f"/api/schedule?goalId={draft['goal_id']}")
            self.assertEqual(schedule.status_code, 200, schedule.text)
            self.assertEqual(schedule.json()["tasks"][0]["due_date"], first_task["due_date"])
            self.assertEqual(schedule.json()["schedule_preferences"]["hours_per_day"], 1)
            scheduled_second_task = next(
                item for item in schedule.json()["tasks"] if item["id"] == tasks[1]["id"]
            )
            self.assertEqual(scheduled_second_task["priority"], "high")
            due_tomorrow_task = self.client.patch(
                f"/api/tasks/{tasks[-1]['id']}/schedule",
                json={"agent": agent, "due_date": tomorrow.isoformat()},
            )
            self.assertEqual(due_tomorrow_task.status_code, 200, due_tomorrow_task.text)
            full_schedule = self.client.get("/api/schedule")
            self.assertEqual(full_schedule.status_code, 200, full_schedule.text)
            self.assertEqual(len(full_schedule.json()["tasks"]), 3)
            deadline_notices = self.client.get(f"/api/notifications?goalId={draft['goal_id']}")
            self.assertEqual(deadline_notices.status_code, 200, deadline_notices.text)
            self.assertTrue(
                any(item["category"] == "deadline" for item in deadline_notices.json()["notifications"])
            )
            self.assertTrue(
                any(item["category"] == "task_due" for item in deadline_notices.json()["notifications"])
            )

            if agent == "momentum":
                moved = self.client.patch(
                    f"/api/tasks/{first_task['id']}/move",
                    json={"agent": agent, "column": "doing"},
                )
                self.assertEqual(moved.status_code, 200, moved.text)
                self.assertEqual(moved.json()["column"], "doing")
                bypassed = self.client.patch(
                    f"/api/tasks/{first_task['id']}/move",
                    json={"agent": agent, "column": "done"},
                )
                self.assertEqual(bypassed.status_code, 409)

                added = self.client.post(
                    f"/api/goals/{draft['goalId']}/tasks",
                    json={
                        "agent": agent,
                        "title": "User-added sprint task",
                        "description": "Complete an extra deliverable.",
                        "acceptance_criteria": "The deliverable is visible.",
                        "time_box": "1 hour",
                    },
                )
                self.assertEqual(added.status_code, 201, added.text)
                self.assertEqual(added.json()["column"], "todo")

            questions = self.client.post(
                f"/api/tasks/{first_task['id']}/complete",
                json={"agent": agent},
            )
            self.assertEqual(questions.status_code, 200, questions.text)
            self.assertIn("verification_id", questions.json())
            verification = goal_dashboard_store.latest_verification(first_task["id"])
            self.assertIsNotNone(verification)
            self.assertEqual(verification["id"], questions.json()["verification_id"])
            self.assertEqual(
                verification["questions"],
                questions.json().get("questions", questions.json().get("asks")),
            )

            if agent == "momentum":
                self.assertEqual(len(questions.json()["asks"]), 2)
                answers = ["https://example.test/portfolio", "The page works; responsive layout still needs polish."]
            else:
                self.assertEqual(len(questions.json()["questions"]), 3)
                answers = ["It is a reusable idea.", "I used it in a small example.", "It helps solve the goal."]

            verified = self.client.post(
                f"/api/tasks/{first_task['id']}/verify",
                json={
                    "agent": agent,
                    "answers": answers,
                    "artifact": answers[0] if agent == "momentum" else None,
                    "questions": questions.json().get("questions", questions.json().get("asks")),
                },
            )
            self.assertEqual(verified.status_code, 200, verified.text)
            self.assertTrue(verified.json()["passed"])
            self.assertEqual(verified.json()["task_status"], "completed")
            self.assertEqual(verified.json()["task"]["status"], "completed")
            completed_reschedule = self.client.patch(
                f"/api/tasks/{first_task['id']}/schedule",
                json={
                    "agent": agent,
                    "due_date": (date.today() + timedelta(days=12)).isoformat(),
                },
            )
            self.assertEqual(completed_reschedule.status_code, 409)
            repeated_complete = self.client.post(
                f"/api/tasks/{first_task['id']}/complete",
                json={"agent": agent},
            )
            self.assertEqual(repeated_complete.status_code, 400)
            repeated_verify = self.client.post(
                f"/api/tasks/{first_task['id']}/verify",
                json={"agent": agent, "answers": answers},
            )
            self.assertEqual(repeated_verify.status_code, 400)

            current = self.client.get(f"/api/goals/current?agent={agent}")
            self.assertEqual(current.status_code, 200, current.text)
            self.assertEqual(current.json()["tasks"][0]["status"], "completed")
            self.assertEqual(len(current.json()["chat"]), 3)
            analytics = self.client.get(f"/api/analytics?goalId={draft['goal_id']}")
            self.assertEqual(analytics.status_code, 200, analytics.text)
            self.assertEqual(analytics.json()["completed_tasks"], 1)
            self.assertEqual(analytics.json()["total_goals"], 1)
            self.assertGreaterEqual(analytics.json()["completion_percent"], 25)
            account_analytics = self.client.get("/api/analytics")
            self.assertEqual(account_analytics.status_code, 200, account_analytics.text)
            self.assertEqual(account_analytics.json()["total_goals"], 1)
            self.assertEqual(account_analytics.json()["total_tasks"], 4 if agent == "momentum" else 3)
            self.assertEqual(account_analytics.json()["completed_tasks"], 1)

            rescheduled = self.client.post(
                "/api/schedule/reschedule",
                json={
                    "agent": agent,
                    "goalId": draft["goal_id"],
                    "message": "I missed yesterday's tasks and only have one hour today.",
                    "hours_per_day": 1,
                    "work_days": list(range(7)),
                    "unavailable_dates": [tomorrow.isoformat()],
                },
            )
            self.assertEqual(rescheduled.status_code, 200, rescheduled.text)
            preserved = next(task for task in rescheduled.json()["tasks"] if task["id"] == first_task["id"])
            self.assertEqual(preserved["status"], "completed")
            self.assertEqual(preserved["due_date"], first_task["due_date"])
            pending_dates = [
                task["due_date"]
                for task in rescheduled.json()["tasks"]
                if task["status"] != "completed"
            ]
            self.assertNotIn(tomorrow.isoformat(), pending_dates)
            self.assertEqual(len(set(pending_dates)), len(pending_dates))
            self.assertEqual(
                rescheduled.json()["schedule"]["schedule_preferences"]["hours_per_day"],
                1,
            )
            ai_rescheduled = self.client.post(
                "/api/reschedule",
                json={
                    "agent": agent,
                    "goalId": draft["goal_id"],
                    "constraint": "I missed yesterday and have one hour today.",
                },
            )
            self.assertEqual(ai_rescheduled.status_code, 200, ai_rescheduled.text)
            self.assertEqual(
                ai_rescheduled.json()["assistant_reply"],
                "The remaining work now follows your updated constraint.",
            )
            completed_after_ai = next(
                task for task in ai_rescheduled.json()["tasks"]
                if task["id"] == first_task["id"]
            )
            self.assertEqual(completed_after_ai["due_date"], first_task["due_date"])
            self.assertTrue(ai_rescheduled.json()["deadline_conflict"])
            task_to_miss = next(
                task for task in ai_rescheduled.json()["tasks"]
                if task["status"] != "completed"
            )
            overdue_task = self.client.patch(
                f"/api/tasks/{task_to_miss['id']}/schedule",
                json={
                    "agent": agent,
                    "due_date": (date.today() - timedelta(days=1)).isoformat(),
                },
            )
            self.assertEqual(overdue_task.status_code, 200, overdue_task.text)
            notifications = self.client.get(f"/api/notifications?goalId={draft['goal_id']}")
            self.assertEqual(notifications.status_code, 200, notifications.text)
            reschedule_notice = next(
                item for item in notifications.json()["notifications"]
                if item["category"] == "reschedule"
            )
            self.assertTrue(
                any(item["category"] == "task_overdue" for item in notifications.json()["notifications"])
            )
            snoozed = self.client.post(
                f"/api/notifications/{reschedule_notice['id']}/remind-later",
                json={"agent": agent, "goalId": draft["goal_id"], "minutes": 30},
            )
            self.assertEqual(snoozed.status_code, 200, snoozed.text)
            self.assertTrue(snoozed.json()["notification"]["snoozed_until"])

            marked_read = self.client.post(
                "/api/notifications/read",
                json={"agent": agent, "goalId": draft["goal_id"]},
            )
            self.assertEqual(marked_read.status_code, 200, marked_read.text)
            self.assertGreater(marked_read.json()["updated"], 0)
            self.assertTrue(
                all(item["is_read"] for item in marked_read.json()["notifications"])
            )

            dismissed = self.client.post(
                f"/api/notifications/{reschedule_notice['id']}/dismiss",
                json={"agent": agent, "goalId": draft["goal_id"]},
            )
            self.assertEqual(dismissed.status_code, 200, dismissed.text)
            self.assertTrue(dismissed.json()["notification"]["dismissed_at"])
            active_notices = self.client.get(f"/api/notifications?goalId={draft['goal_id']}")
            self.assertFalse(
                any(item["id"] == reschedule_notice["id"] for item in active_notices.json()["notifications"])
            )

            cleared_schedule = self.client.request(
                "DELETE",
                f"/api/goals/{draft['goal_id']}/schedule",
                json={"agent": agent},
            )
            self.assertEqual(cleared_schedule.status_code, 200, cleared_schedule.text)
            self.assertEqual(len(cleared_schedule.json()["tasks"]), 4 if agent == "momentum" else 3)
            self.assertTrue(all(task["due_date"] is None for task in cleared_schedule.json()["tasks"]))
            self.assertEqual(
                cleared_schedule.json()["schedule"]["schedule_preferences"]["work_days"],
                [0, 1, 2, 3, 4],
            )

            deleted_task = self.client.request(
                "DELETE",
                f"/api/tasks/{first_task['id']}",
                json={"agent": agent},
            )
            self.assertEqual(deleted_task.status_code, 200, deleted_task.text)
            self.assertIsNone(goal_dashboard_store.latest_verification(first_task["id"]))
            remaining_tasks = self.client.get(f"/api/tasks?goalId={draft['goal_id']}")
            self.assertEqual(len(remaining_tasks.json()["tasks"]), 3 if agent == "momentum" else 2)

            deleted_goal = self.client.request(
                "DELETE",
                f"/api/goals/{draft['goal_id']}",
                json={"agent": agent},
            )
            self.assertEqual(deleted_goal.status_code, 200, deleted_goal.text)
            after_restart = self.client.get(f"/api/goals/current?agent={agent}")
            self.assertEqual(after_restart.status_code, 200, after_restart.text)
            self.assertIsNone(after_restart.json()["goal"])

    def test_pathfinder_full_goal_correction_and_verification_flow(self) -> None:
        self.run_flow("pathfinder")

    def test_momentum_full_sprint_correction_and_verification_flow(self) -> None:
        self.run_flow("momentum")

    def test_approval_spreads_tasks_across_workdays_without_a_deadline(self) -> None:
        with patch("app.api.goal_routes.run_goal_agent", side_effect=self.fake_agent):
            draft = self.client.post(
                "/api/goal/analyze",
                json={
                    "agent": "pathfinder",
                    "details": "Learn enough Python to build a useful project.",
                },
            )
            self.assertEqual(draft.status_code, 200, draft.text)
            approved = self.client.post(
                "/api/goal/approve",
                json={"agent": "pathfinder", "goalId": draft.json()["goalId"]},
            )

        self.assertEqual(approved.status_code, 200, approved.text)
        due_dates = [task["due_date"] for task in approved.json()["tasks"]]
        self.assertEqual(len(set(due_dates)), len(due_dates))
        self.assertEqual(due_dates, sorted(due_dates))

    def test_goal_routes_require_authentication(self) -> None:
        unauthenticated = TestClient(app)
        response = unauthenticated.post(
            "/api/goal/analyze",
            json={"agent": "pathfinder", "details": "A goal detailed enough for analysis."},
        )
        self.assertEqual(response.status_code, 401)
        unauthenticated.close()

    def test_goal_analyze_and_approve_work_in_local_demo_mode(self) -> None:
        demo_store = LocalDemoGoalStore()
        deadline = (date.today() + timedelta(days=14)).isoformat()
        with (
            patch.object(goal_routes, "store", demo_store),
            patch("app.api.goal_routes.run_goal_agent", side_effect=self.fake_agent),
        ):
            analyzed = self.client.post(
                "/api/goal/analyze",
                json={
                    "agent": "pathfinder",
                    "details": "full stack developer",
                    "constraints": "Current level: New.",
                    "target_deadline": deadline,
                },
            )
            self.assertEqual(analyzed.status_code, 200, analyzed.text)
            self.assertEqual(analyzed.json()["target_deadline"], deadline)

            approved = self.client.post(
                "/api/goal/approve",
                json={"agent": "pathfinder", "goalId": analyzed.json()["goalId"]},
            )
            self.assertEqual(approved.status_code, 200, approved.text)
            self.assertEqual(len(approved.json()["tasks"]), 3)

            analytics = self.client.get(
                f"/api/analytics?goalId={analyzed.json()['goalId']}"
            )
            self.assertEqual(analytics.status_code, 200, analytics.text)
            self.assertEqual(analytics.json()["total_tasks"], 3)

    def test_goal_chat_surfaces_missing_gemini_configuration(self) -> None:
        with patch("app.api.goal_routes.run_goal_agent", side_effect=self.fake_agent):
            analyzed = self.client.post(
                "/api/goal/analyze",
                json={
                    "agent": "pathfinder",
                    "details": "Learn enough Python to build a useful project.",
                },
            )
        self.assertEqual(analyzed.status_code, 200, analyzed.text)
        goal_id = analyzed.json()["goalId"]
        started = self.client.post(
            "/api/goal/not-approve",
            json={"agent": "pathfinder", "goalId": goal_id},
        )
        self.assertEqual(started.status_code, 200, started.text)
        with patch(
            "app.api.goal_routes.run_goal_agent",
            side_effect=ConfigurationError("GOOGLE_API_KEY is missing. Add it to backend/.env."),
        ):
            response = self.client.post(
                "/api/goal/chat",
                json={
                    "agent": "pathfinder",
                    "goalId": goal_id,
                    "message": "Please make the first milestone smaller.",
                },
            )
        self.assertEqual(response.status_code, 503)
        self.assertIn("GOOGLE_API_KEY is missing", response.json()["detail"])

