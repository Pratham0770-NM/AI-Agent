import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


AgentName = Literal["pathfinder", "momentum"]


class StrictResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PathfinderStep(StrictResponse):
    step: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=160)
    detail: str = Field(min_length=1, max_length=2000)


class MomentumStep(PathfinderStep):
    time_box: str = Field(min_length=1, max_length=80)


class PathfinderPlan(StrictResponse):
    goal_title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    success_criteria: list[str] = Field(min_length=1, max_length=12)
    estimated_duration: str = Field(min_length=1, max_length=100)
    task_plan: list[PathfinderStep] = Field(min_length=3, max_length=8)

    @model_validator(mode="after")
    def sequential_steps(self):
        if [item.step for item in self.task_plan] != list(range(1, len(self.task_plan) + 1)):
            raise ValueError("task_plan steps must be sequential starting at 1")
        return self


class MomentumPlan(StrictResponse):
    sprint_goal: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    acceptance_criteria: list[str] = Field(min_length=1, max_length=12)
    estimated_duration: str = Field(min_length=1, max_length=100)
    task_plan: list[MomentumStep] = Field(min_length=3, max_length=6)

    @model_validator(mode="after")
    def sequential_steps(self):
        if [item.step for item in self.task_plan] != list(range(1, len(self.task_plan) + 1)):
            raise ValueError("task_plan steps must be sequential starting at 1")
        return self


class PathfinderCorrect(StrictResponse):
    what_changed: str = Field(min_length=1, max_length=2000)
    revised_plan: "PathfinderCorrectPlan"
    assistant_reply: str = Field(min_length=1, max_length=2000)


class PathfinderCorrectPlan(StrictResponse):
    goal_title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    success_criteria: list[str] = Field(min_length=1, max_length=12)
    task_plan: list[PathfinderStep] = Field(min_length=3, max_length=8)

    @model_validator(mode="after")
    def sequential_steps(self):
        if [item.step for item in self.task_plan] != list(range(1, len(self.task_plan) + 1)):
            raise ValueError("task_plan steps must be sequential starting at 1")
        return self


class MomentumCorrectPlan(StrictResponse):
    sprint_goal: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    acceptance_criteria: list[str] = Field(min_length=1, max_length=12)
    task_plan: list[MomentumStep] = Field(min_length=3, max_length=6)

    @model_validator(mode="after")
    def sequential_steps(self):
        if [item.step for item in self.task_plan] != list(range(1, len(self.task_plan) + 1)):
            raise ValueError("task_plan steps must be sequential starting at 1")
        return self


class MomentumCorrect(StrictResponse):
    what_changed: str = Field(min_length=1, max_length=2000)
    revised_plan: MomentumCorrectPlan
    assistant_reply: str = Field(min_length=1, max_length=2000)


class PathfinderDecomposedTask(StrictResponse):
    step: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=2000)
    acceptance_criteria: str = Field(min_length=1, max_length=1000)


class MomentumDecomposedTask(PathfinderDecomposedTask):
    time_box: str = Field(min_length=1, max_length=80)


class PathfinderDecomposition(StrictResponse):
    tasks: list[PathfinderDecomposedTask] = Field(min_length=1, max_length=8)


class MomentumDecomposition(StrictResponse):
    tasks: list[MomentumDecomposedTask] = Field(min_length=1, max_length=6)


class PathfinderQuestions(StrictResponse):
    questions: list[str] = Field(min_length=3, max_length=3)


class MomentumQuestions(StrictResponse):
    asks: list[str] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def fixed_artifact_prompts(self):
        if self.asks != [
            "Paste an artifact link or describe what you shipped",
            "Write 2 lines: what worked, what didn't",
        ]:
            raise ValueError("Momentum verification asks must match the required prompts.")
        return self


class ExaminationGrade(StrictResponse):
    score: float = Field(ge=0, le=1)
    passed: bool
    feedback: list[str] = Field(min_length=1, max_length=8)
    summary: str = Field(min_length=1, max_length=2000)


class CoachResponse(StrictResponse):
    summary: str = Field(min_length=1, max_length=1000)
    next_step: str = Field(min_length=1, max_length=1000)
    encouragement: str = Field(min_length=1, max_length=1000)


class RescheduledTask(StrictResponse):
    task_id: str = Field(min_length=36, max_length=36)
    due_date: date

    @field_validator("task_id")
    @classmethod
    def valid_task_id(cls, value: str) -> str:
        try:
            return str(uuid.UUID(value))
        except ValueError as exc:
            raise ValueError("task_id must be a valid UUID.") from exc


class ReschedulePlan(StrictResponse):
    task_dates: list[RescheduledTask] = Field(min_length=1, max_length=100)
    what_changed: str = Field(min_length=1, max_length=2000)
    assistant_reply: str = Field(min_length=1, max_length=2000)


class GoalAnalyzeRequest(StrictResponse):
    agent: AgentName
    details: str = Field(min_length=8, max_length=10000)
    constraints: str = Field(default="", max_length=4000)
    target_deadline: date | None = None


class GoalIdRequest(StrictResponse):
    agent: AgentName
    goal_id: str = Field(alias="goalId", min_length=36, max_length=36)

    @field_validator("goal_id")
    @classmethod
    def validate_goal_id(cls, value: str) -> str:
        try:
            return str(uuid.UUID(value))
        except ValueError as exc:
            raise ValueError("goalId must be a valid UUID.") from exc


class GoalChatRequest(GoalIdRequest):
    message: str = Field(min_length=1, max_length=4000)


def _validate_work_days(value: list[int]) -> list[int]:
    if not value or len(set(value)) != len(value) or any(day < 0 or day > 6 for day in value):
        raise ValueError("work_days must contain unique weekday numbers from 0 to 6.")
    return value


class RescheduleRequest(GoalChatRequest):
    hours_per_day: float = Field(default=3.0, ge=0.25, le=24)
    work_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], min_length=1, max_length=7)
    unavailable_dates: list[date] = Field(default_factory=list, max_length=90)

    @field_validator("work_days")
    @classmethod
    def valid_work_days(cls, value: list[int]) -> list[int]:
        return _validate_work_days(value)


class AIRescheduleRequest(GoalIdRequest):
    constraint: str = Field(min_length=1, max_length=4000)
    hours_per_day: float | None = Field(default=None, ge=0.25, le=24)
    work_days: list[int] | None = Field(default=None, min_length=1, max_length=7)
    unavailable_dates: list[date] | None = Field(default=None, max_length=90)

    @field_validator("work_days")
    @classmethod
    def valid_work_days(cls, value: list[int] | None) -> list[int] | None:
        return _validate_work_days(value) if value is not None else None


class SchedulePlanRequest(GoalIdRequest):
    hours_per_day: float = Field(default=3.0, ge=0.25, le=24)
    work_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], min_length=1, max_length=7)
    unavailable_dates: list[date] = Field(default_factory=list, max_length=90)

    @field_validator("work_days")
    @classmethod
    def valid_work_days(cls, value: list[int]) -> list[int]:
        return _validate_work_days(value)


class TaskScheduleRequest(StrictResponse):
    agent: AgentName
    due_date: date
    priority: Literal["low", "medium", "high"] | None = None
    estimated_hours: float | None = Field(default=None, ge=0.25, le=24)


class NotificationRemindRequest(GoalIdRequest):
    minutes: int = Field(default=60, ge=1, le=10080)


class NotificationsReadRequest(GoalIdRequest):
    notification_ids: list[str] | None = Field(
        default=None,
        alias="notificationIds",
        max_length=100,
    )

    @field_validator("notification_ids")
    @classmethod
    def valid_notification_ids(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        try:
            return [str(uuid.UUID(item)) for item in value]
        except ValueError as exc:
            raise ValueError("notificationIds must contain valid UUIDs.") from exc


class TaskAgentRequest(StrictResponse):
    agent: AgentName


class TaskVerifyRequest(TaskAgentRequest):
    answers: list[str] = Field(min_length=1, max_length=8)
    artifact: str | None = Field(default=None, max_length=2000)
    questions: list[str] | None = Field(default=None, max_length=8)


class MoveTaskRequest(TaskAgentRequest):
    column: Literal["todo", "doing", "done"]


class AddTaskRequest(StrictResponse):
    agent: AgentName
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=2000)
    acceptance_criteria: str = Field(min_length=1, max_length=1000)
    time_box: str | None = Field(default=None, max_length=80)
    priority: Literal["low", "medium", "high"] = "medium"
    estimated_hours: float = Field(default=2.0, ge=0.25, le=24)


