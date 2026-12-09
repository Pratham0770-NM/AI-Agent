import unittest
import uuid
from datetime import date

from app.services.local_demo_goal_store import LocalDemoGoalStore


class LocalDemoGoalStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = LocalDemoGoalStore()
        self.user_id = str(uuid.uuid4())
        self.goal = self.store.create_goal(
            self.user_id,
            "pathfinder",
            "Learn Python",
            {
                "goal_title": "Learn Python",
                "description": "Build a small program.",
                "success_criteria": ["Run the program."],
                "estimated_duration": "1 week",
                "task_plan": [
                    {"step": 1, "title": "Build", "detail": "Create a program."}
                ],
            },
            None,
        )

    def test_goal_task_verification_and_analytics_stay_in_memory(self) -> None:
        approved_goal, tasks = self.store.approve_goal(
            self.goal["id"],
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
        self.assertEqual(approved_goal["status"], "approved")
        self.assertEqual(len(tasks), 1)

        verification = self.store.create_verification(
            tasks[0]["id"],
            ["Explain how it works."],
        )
        saved_verification, saved_task = self.store.save_verification_result(
            tasks[0]["id"],
            verification["id"],
            ["It reads input and prints a result."],
            None,
            {
                "score": 0.9,
                "passed": True,
                "feedback": ["Clear explanation."],
                "summary": "The answer demonstrates understanding.",
            },
        )

        self.assertTrue(saved_verification["passed"])
        self.assertEqual(saved_task["status"], "completed")
        self.assertEqual(
            self.store.analytics_counts(self.user_id, self.goal["id"]),
            {
                "total_goals": 1,
                "total_tasks": 1,
                "completed_tasks": 1,
                "pending_tasks": 0,
            },
        )
        self.assertEqual(len(self.store.get_schedules(self.user_id)), 1)

    def test_notification_and_goal_data_are_removed_by_demo_reset(self) -> None:
        notification = self.store.create_notification(
            self.user_id,
            self.goal["id"],
            "deadline",
            "Deadline approaching",
            "Review your goal.",
        )
        self.assertEqual(notification["goal_id"], self.goal["id"])
        self.assertEqual(
            len(self.store.list_notifications(self.user_id, self.goal["id"])),
            1,
        )

        self.store.clear()

        self.assertEqual(self.store.list_user_goals(self.user_id), [])
        self.assertEqual(
            self.store.list_notifications(self.user_id, self.goal["id"]),
            [],
        )


if __name__ == "__main__":
    unittest.main()
