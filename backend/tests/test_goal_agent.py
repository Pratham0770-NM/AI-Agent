import json
import os
import unittest
import uuid
from datetime import date, timedelta
from unittest.mock import Mock, patch

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

from langchain_core.messages import AIMessage

from app.services.goal_agent import GoalAgentError, GoalMode, run_goal_agent


class StubGemini:
    def __init__(self, content: str) -> None:
        self.content = content
        self.update = None

    def model_copy(self, *, update):
        self.update = update
        return self

    def invoke(self, _messages):
        return AIMessage(content=self.content)


class GoalAgentSchemaTests(unittest.TestCase):
    def test_requests_json_and_validates_plan_before_returning(self) -> None:
        model = StubGemini(
            "```json\n"
            + json.dumps(
                {
                    "goal_title": "Learn Python",
                    "description": "Build a small program.",
                    "success_criteria": ["Run a small program."],
                    "estimated_duration": "2 weeks",
                    "task_plan": [
                        {"step": number, "title": f"Step {number}", "detail": f"Learn {number}"}
                        for number in range(1, 4)
                    ],
                }
            )
            + "\n```"
        )
        with patch("app.services.goal_agent.create_gemini_model", return_value=model):
            result = run_goal_agent("pathfinder", GoalMode.ANALYZE, {"details": "Learn Python"})

        self.assertEqual(model.update["response_mime_type"], "application/json")
        self.assertEqual(result["task_plan"][2]["step"], 3)

    def test_rejects_malformed_or_schema_invalid_json(self) -> None:
        model = StubGemini('{"goal_title": "incomplete"}')
        with patch("app.services.goal_agent.create_gemini_model", return_value=model):
            with self.assertRaises(GoalAgentError):
                run_goal_agent("pathfinder", GoalMode.ANALYZE, {"details": "Learn Python"})

    def test_rejects_nonsequential_steps(self) -> None:
        model = StubGemini(
            json.dumps(
                {
                    "goal_title": "Learn Python",
                    "description": "Build a small program.",
                    "success_criteria": ["Run a small program."],
                    "estimated_duration": "2 weeks",
                    "task_plan": [
                        {"step": number, "title": f"Step {number}", "detail": f"Learn {number}"}
                        for number in (1, 3, 4)
                    ],
                }
            )
        )
        with patch("app.services.goal_agent.create_gemini_model", return_value=model):
            with self.assertRaises(GoalAgentError):
                run_goal_agent("pathfinder", GoalMode.ANALYZE, {"details": "Learn Python"})

    def test_reschedule_mode_requires_exactly_one_date_per_pending_task(self) -> None:
        task_id = str(uuid.uuid4())
        content = json.dumps(
            {
                "task_dates": [
                    {
                        "task_id": task_id,
                        "due_date": (date.today() + timedelta(days=1)).isoformat(),
                    }
                ],
                "what_changed": "Moved one task.",
                "assistant_reply": "The schedule is updated.",
            }
        )
        model = StubGemini(content)
        with patch("app.services.goal_agent.create_gemini_model", return_value=model):
            result = run_goal_agent(
                "pathfinder",
                GoalMode.RESCHEDULE,
                {"pending_tasks": [{"id": task_id}]},
            )
        self.assertEqual(result["task_dates"][0]["task_id"], task_id)
        self.assertEqual(model.update["response_mime_type"], "application/json")

        model = StubGemini(content.replace(task_id, str(uuid.uuid4())))
        with patch("app.services.goal_agent.create_gemini_model", return_value=model):
            with self.assertRaises(GoalAgentError):
                run_goal_agent(
                    "pathfinder",
                    GoalMode.RESCHEDULE,
                    {"pending_tasks": [{"id": task_id}]},
                )

    def test_wraps_unexpected_gemini_failures_as_agent_errors(self) -> None:
        model = StubGemini("")
        model.invoke = Mock(side_effect=RuntimeError("provider internals"))
        with patch("app.services.goal_agent.create_gemini_model", return_value=model):
            with self.assertRaisesRegex(GoalAgentError, "failed unexpectedly"):
                run_goal_agent("pathfinder", GoalMode.RESCHEDULE, {"pending_tasks": []})

