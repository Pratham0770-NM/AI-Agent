import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.dependencies import require_current_user
from app.config import ConfigurationError, get_goal_storage_mode
from app.goal_schemas import (
    AddTaskRequest,
    AIRescheduleRequest,
    AgentName,
    GoalAnalyzeRequest,
    GoalChatRequest,
    GoalIdRequest,
    MoveTaskRequest,
    NotificationRemindRequest,
    NotificationsReadRequest,
    RescheduleRequest,
    SchedulePlanRequest,
    TaskAgentRequest,
    TaskScheduleRequest,
    TaskVerifyRequest,
)
from app.services.goal_agent import GoalAgentError, GoalMode, run_goal_agent
from app.services.local_demo_goal_store import LocalDemoGoalStore
from app.services.supabase_goal_store import (
    SupabaseGoalStore,
    estimate_task_hours,
)


router = APIRouter(prefix="/api")
store = (
    LocalDemoGoalStore()
    if get_goal_storage_mode() == "local_demo"
    else SupabaseGoalStore()
)


def require_dashboard_user(
    user: dict = Depends(require_current_user),
) -> dict:
    ensure_user = getattr(store, "ensure_user", None)
    if ensure_user is not None:
        ensure_user(user)
    return user


def _goal_for_user(
    goal_id: str,
    user_id: str,
    agent: AgentName | None = None,
) -> dict[str, Any] | None:
    return store.get_goal(user_id, goal_id, agent)


def _task_with_goal(
    task_id: str,
    user_id: str,
    agent: AgentName,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    return store.get_task(user_id, task_id, agent)


def _goal_payload(goal: dict[str, Any]) -> dict[str, Any]:
    result = dict(goal["plan_json"])
    result.update(
        {
            "goalId": goal["id"],
            "goal_id": goal["id"],
            "agent": goal["agent"],
            "status": goal["status"],
            "details": goal["details"],
            "target_deadline": goal.get("target_deadline"),
            "schedule_preferences": goal.get("schedule_preferences"),
            "created_at": goal["created_at"],
        }
    )
    return result


def _task_payload(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": task["id"],
        "goal_id": task["goal_id"],
        "agent": task["agent"],
        "step": task["step"],
        "title": task["title"],
        "description": task["description"],
        "acceptance_criteria": task["acceptance_criteria"],
        "time_box": task.get("time_box"),
        "status": task["status"],
        "column": task["column"],
        "due_date": task.get("due_date"),
        "priority": task.get("priority", "medium"),
        "estimated_hours": task.get("estimated_hours", 2.0),
        "completed_at": task.get("completed_at"),
        "created_at": task["created_at"],
    }


def _schedule_payload(goal: dict[str, Any], tasks: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "goal_id": goal["id"],
        "target_deadline": goal.get("target_deadline"),
        "schedule_preferences": goal.get("schedule_preferences"),
        "tasks": [
            {
                "id": task["id"],
                "step": task["step"],
                "title": task["title"],
                "description": task["description"],
                "acceptance_criteria": task["acceptance_criteria"],
                "priority": task.get("priority", "medium"),
                "estimated_hours": task.get("estimated_hours", 2.0),
                "status": task["status"],
                "column": task["column"],
                "due_date": task.get("due_date"),
            }
            for task in sorted(
                tasks,
                key=lambda item: (
                    item.get("due_date") is None,
                    item.get("due_date") or "",
                    item["step"],
                ),
            )
        ],
    }


def _agent_error(error: Exception) -> HTTPException:
    if isinstance(error, ConfigurationError):
        detail = str(error)
    elif isinstance(error, GoalAgentError):
        detail = str(error)
    else:
        detail = "BearX could not complete this goal request."
    return HTTPException(
        status_code=(
            status.HTTP_503_SERVICE_UNAVAILABLE
            if isinstance(error, ConfigurationError)
            else status.HTTP_502_BAD_GATEWAY
        ),
        detail=detail,
    )


def _schedule_preferences(request: SchedulePlanRequest | RescheduleRequest) -> dict[str, Any]:
    return {
        "hours_per_day": request.hours_per_day,
        "work_days": request.work_days,
        "unavailable_dates": [item.isoformat() for item in request.unavailable_dates],
    }


def _next_workday(
    candidate: date,
    work_days: set[int],
    unavailable_dates: set[date],
) -> date:
    for _ in range(370):
        if candidate.weekday() in work_days and candidate not in unavailable_dates:
            return candidate
        candidate += timedelta(days=1)
    raise HTTPException(
        status_code=422,
        detail="No available workday was found in the next year. Adjust your schedule preferences.",
    )


def _schedule_task_dates(
    tasks: list[dict[str, Any]],
    preferences: dict[str, Any],
    start_date: date | None = None,
) -> list[str]:
    if not tasks:
        return []
    capacity = float(preferences["hours_per_day"])
    work_days = set(preferences["work_days"])
    unavailable_dates = {
        date.fromisoformat(item) for item in preferences["unavailable_dates"]
    }
    candidate = _next_workday(start_date or date.today(), work_days, unavailable_dates)
    hours_used = 0.0
    result: list[str] = []
    for task in sorted(tasks, key=lambda item: item["step"]):
        effort_remaining = estimate_task_hours(task)
        while effort_remaining > 0:
            available = capacity - hours_used
            if available <= 1e-9:
                candidate = _next_workday(
                    candidate + timedelta(days=1),
                    work_days,
                    unavailable_dates,
                )
                hours_used = 0.0
                available = capacity
            effort = min(effort_remaining, available)
            effort_remaining -= effort
            hours_used += effort
            if effort_remaining <= 1e-9:
                effort_remaining = 0.0
        result.append(candidate.isoformat())
    return result


def _initial_task_dates(
    tasks: list[dict[str, Any]],
    preferences: dict[str, Any],
    target_deadline: str | None,
) -> list[str]:
    ordered = sorted(tasks, key=lambda item: item["step"])
    if not ordered:
        return []

    unavailable_dates = {
        date.fromisoformat(item) for item in preferences["unavailable_dates"]
    }
    work_days = set(preferences["work_days"])
    first_day = _next_workday(date.today(), work_days, unavailable_dates)
    if target_deadline is None:
        dates = []
        candidate = first_day
        for _ in ordered:
            dates.append(candidate.isoformat())
            candidate = _next_workday(
                candidate + timedelta(days=1),
                work_days,
                unavailable_dates,
            )
        return dates

    deadline = date.fromisoformat(target_deadline)
    available_days: list[date] = []
    candidate = first_day
    while candidate <= deadline:
        available_days.append(candidate)
        candidate = _next_workday(
            candidate + timedelta(days=1),
            work_days,
            unavailable_dates,
        )
    if not available_days:
        return _initial_task_dates(ordered, preferences, None)

    final_index = len(available_days) - 1
    task_count = len(ordered)
    if task_count == 1:
        return [available_days[final_index].isoformat()]
    return [
        available_days[round(index * final_index / (task_count - 1))].isoformat()
        for index in range(task_count)
    ]


def _schedule_conflict(
    due_dates: list[str],
    target_deadline: str | None,
) -> bool:
    return bool(
        due_dates
        and target_deadline
        and max(due_dates) > target_deadline
    )


def _maybe_create_deadline_notification(
    user_id: str,
    goal: dict[str, Any],
) -> dict[str, Any] | None:
    target = goal.get("target_deadline")
    if not target:
        return None
    days_until = (date.fromisoformat(target) - date.today()).days
    if days_until > 3:
        return None
    if days_until < 0:
        message = f"The target deadline passed {-days_until} day(s) ago. Review your remaining tasks."
    elif days_until == 0:
        message = "Your goal deadline is today. Review the tasks still in progress."
    else:
        message = f"Your goal deadline is in {days_until} day(s). Review the schedule and remaining tasks."
    return store.create_notification(
        user_id,
        goal["id"],
        "deadline",
        "Goal deadline approaching",
        message,
        dedupe_key=f"deadline:{goal['id']}:{target}",
    )


def _create_task_due_notifications(
    user_id: str,
    goal: dict[str, Any],
    tasks: list[dict[str, Any]],
) -> None:
    today = date.today()
    for task in tasks:
        if task["status"] == "completed" or not task.get("due_date"):
            continue
        due_date = date.fromisoformat(task["due_date"])
        days_until = (due_date - today).days
        if days_until < 0:
            store.create_notification(
                user_id,
                goal["id"],
                "task_overdue",
                "Task is overdue",
                f"You missed {task['title']}, which was due {due_date.isoformat()}.",
                dedupe_key=f"task-overdue:{task['id']}:{due_date.isoformat()}",
            )
        elif days_until == 0:
            store.create_notification(
                user_id,
                goal["id"],
                "task_due",
                "Task is due today",
                f"{task['title']} is due today.",
                dedupe_key=f"task-due:{task['id']}:{due_date.isoformat()}",
            )
        elif days_until == 1:
            store.create_notification(
                user_id,
                goal["id"],
                "task_due",
                "Task is due tomorrow",
                f"{task['title']} is due tomorrow.",
                dedupe_key=f"task-due:{task['id']}:{due_date.isoformat()}",
            )


@router.post("/goal/analyze")
def analyze_goal(
    request: GoalAnalyzeRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    details = request.details.strip()
    constraints = request.constraints.strip()
    try:
        plan = run_goal_agent(
            request.agent,
            GoalMode.ANALYZE,
            {"details": details, "constraints": constraints},
        )
    except (GoalAgentError, ConfigurationError) as exc:
        raise _agent_error(exc) from exc

    saved_details = f"{details}\nConstraints: {constraints}" if constraints else details
    goal = store.create_goal(
        str(user["id"]),
        request.agent,
        saved_details,
        plan,
        request.target_deadline.isoformat() if request.target_deadline else None,
    )
    return _goal_payload(goal)


@router.post("/goal/approve")
def approve_goal(
    request: GoalIdRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    user_id = str(user["id"])
    goal = _goal_for_user(request.goal_id, user_id, request.agent)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    if goal["status"] == "approved":
        return {
            "goal": _goal_payload(goal),
            "tasks": [_task_payload(task) for task in store.list_tasks(request.goal_id)],
        }

    try:
        decomposition = run_goal_agent(
            request.agent,
            GoalMode.DECOMPOSE,
            {"details": goal["details"], "plan": goal["plan_json"]},
        )
    except (GoalAgentError, ConfigurationError) as exc:
        raise _agent_error(exc) from exc

    items = decomposition["tasks"]
    dates = _initial_task_dates(
        items,
        goal["schedule_preferences"],
        goal.get("target_deadline"),
    )
    try:
        saved_goal, tasks = store.approve_goal(request.goal_id, items, dates)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Goal not found.") from exc
    _maybe_create_deadline_notification(user_id, saved_goal)
    deadline_conflict = _schedule_conflict(dates, saved_goal.get("target_deadline"))
    if deadline_conflict:
        store.create_notification(
            user_id,
            saved_goal["id"],
            "schedule_conflict",
            "Schedule exceeds the deadline",
            "Some tasks are scheduled after the target deadline. Adjust the deadline or schedule.",
        )
    return {
        "goal": _goal_payload(saved_goal),
        "tasks": [_task_payload(task) for task in tasks],
        "deadline_conflict": deadline_conflict,
    }


@router.post("/goal/not-approve")
def not_approve_goal(
    request: GoalIdRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    goal = _goal_for_user(request.goal_id, str(user["id"]), request.agent)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    if goal["status"] == "approved":
        raise HTTPException(status_code=409, detail="An approved goal cannot be rescaled.")
    updated = store.set_goal_status(request.goal_id, "needs_correction")
    if updated is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    entry = store.append_chat(
        request.goal_id,
        "assistant",
        "What would you like to change about this plan?",
    )
    updated_goal = _goal_for_user(request.goal_id, str(user["id"]), request.agent)
    return {
        "goal": _goal_payload(updated_goal),
        "chat": {"id": entry["id"], "role": entry["role"], "message": entry["message"]},
        "chat_thread_id": request.goal_id,
    }


@router.post("/goal/chat")
def chat_about_goal(
    request: GoalChatRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    user_id = str(user["id"])
    goal = _goal_for_user(request.goal_id, user_id, request.agent)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    if goal["status"] == "approved":
        raise HTTPException(status_code=409, detail="An approved goal cannot be rescaled.")
    history = store.chat_history(request.goal_id)
    try:
        result = run_goal_agent(
            request.agent,
            GoalMode.CORRECT,
            {
                "details": goal["details"],
                "current_plan": goal["plan_json"],
                "feedback": request.message,
                "chat_history": [
                    {"role": message["role"], "message": message["message"]}
                    for message in history
                ],
            },
        )
    except (GoalAgentError, ConfigurationError) as exc:
        raise _agent_error(exc) from exc

    revised = result["revised_plan"]
    revised.setdefault("estimated_duration", goal["estimated_duration"])
    title = revised.get("goal_title") or revised.get("sprint_goal")
    criteria = revised.get("success_criteria") or revised.get("acceptance_criteria")
    updated_goal = store.update_plan(
        request.goal_id,
        revised,
        title,
        criteria,
        revised["estimated_duration"],
    )
    if updated_goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    store.append_chat(request.goal_id, "user", request.message)
    store.append_chat(request.goal_id, "assistant", result["assistant_reply"])
    return {
        "goal": _goal_payload(updated_goal),
        "goal_id": updated_goal["id"],
        "what_changed": result["what_changed"],
        "assistant_reply": result["assistant_reply"],
    }


@router.post("/tasks/{task_id}/complete")
def complete_task(
    task_id: uuid.UUID,
    request: TaskAgentRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    row = _task_with_goal(str(task_id), str(user["id"]), request.agent)
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    task, goal = row
    if task["status"] == "completed":
        raise HTTPException(status_code=400, detail="This task is already completed.")
    try:
        questions = run_goal_agent(
            request.agent,
            GoalMode.EXAMINE,
            {"task": _task_payload(task), "goal": _goal_payload(goal)},
            operation="questions",
        )
    except (GoalAgentError, ConfigurationError) as exc:
        raise _agent_error(exc) from exc
    question_list = questions.get("questions") or questions.get("asks")
    verification = store.create_verification(str(task_id), question_list)
    return {
        "task_id": str(task_id),
        "verification_id": verification["id"],
        **questions,
    }


@router.post("/tasks/{task_id}/verify")
def verify_task(
    task_id: uuid.UUID,
    request: TaskVerifyRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    row = _task_with_goal(str(task_id), str(user["id"]), request.agent)
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    task, goal = row
    if task["status"] == "completed":
        raise HTTPException(status_code=400, detail="This task is already completed.")

    expected_answers = 2 if request.agent == "momentum" else 3
    if len(request.answers) != expected_answers:
        raise HTTPException(
            status_code=422,
            detail=f"{request.agent.title()} verification requires {expected_answers} answers.",
        )
    verification = store.latest_verification(str(task_id))
    if verification is None:
        raise HTTPException(
            status_code=400,
            detail="Generate verification questions before submitting answers.",
        )
    questions = verification["questions"]
    if request.questions is not None and request.questions != questions:
        raise HTTPException(
            status_code=422,
            detail="Submitted questions do not match the saved verification.",
        )
    if len(questions) != expected_answers:
        raise HTTPException(status_code=422, detail="The supplied questions do not match this agent.")
    if any(not answer.strip() for answer in request.answers):
        raise HTTPException(status_code=422, detail="Every verification answer must contain text.")

    try:
        grade = run_goal_agent(
            request.agent,
            GoalMode.EXAMINE,
            {
                "task": _task_payload(task),
                "questions": questions,
                "answers": request.answers,
                "artifact": request.artifact,
                "operation": "grade",
            },
            operation="grade",
        )
    except (GoalAgentError, ConfigurationError) as exc:
        raise _agent_error(exc) from exc

    verification_result = store.save_verification_result(
        str(task_id),
        verification["id"],
        request.answers,
        request.artifact,
        grade,
    )
    if verification_result is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    _saved_verification, task_result = verification_result
    return {
        **grade,
        "task_status": task_result["status"],
        "task": _task_payload(task_result),
    }


@router.get("/tasks")
def list_goal_tasks(
    goal_id: uuid.UUID = Query(..., alias="goalId"),
    user: dict = Depends(require_dashboard_user),
) -> dict:
    goal = _goal_for_user(str(goal_id), str(user["id"]))
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    return {"tasks": [_task_payload(task) for task in store.list_tasks(str(goal_id))]}


@router.get("/goals/current")
def current_goal(
    agent: AgentName = Query(...),
    user: dict = Depends(require_dashboard_user),
) -> dict:
    goal = store.current_goal(str(user["id"]), agent)
    if goal is None:
        return {"goal": None, "tasks": [], "chat": []}
    return {
        "goal": _goal_payload(goal),
        "tasks": [_task_payload(task) for task in store.list_tasks(goal["id"])],
        "chat": store.chat_history(goal["id"], limit=100),
    }


@router.delete("/goals/{goal_id}")
def delete_goal(
    goal_id: uuid.UUID,
    request: TaskAgentRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    if not store.delete_goal(str(user["id"]), str(goal_id), request.agent):
        raise HTTPException(status_code=404, detail="Goal not found.")
    return {"deleted": True, "goal_id": str(goal_id)}


@router.post("/goals/{goal_id}/tasks", status_code=status.HTTP_201_CREATED)
def add_goal_task(
    goal_id: uuid.UUID,
    request: AddTaskRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    if request.agent == "momentum" and not request.time_box:
        raise HTTPException(status_code=422, detail="Momentum tasks require a time box.")
    goal = _goal_for_user(str(goal_id), str(user["id"]), request.agent)
    if goal is None or goal["status"] != "approved":
        raise HTTPException(status_code=404, detail="Approved goal not found.")
    tasks = store.list_tasks(str(goal_id))
    next_step = max((task["step"] for task in tasks), default=0) + 1
    last_due = max(
        (
            date.fromisoformat(task["due_date"])
            for task in tasks
            if task.get("due_date") and task["status"] != "completed"
        ),
        default=date.today() - timedelta(days=1),
    )
    preferences = goal["schedule_preferences"]
    unavailable_dates = {
        date.fromisoformat(item) for item in preferences["unavailable_dates"]
    }
    due_date = _next_workday(
        max(last_due + timedelta(days=1), date.today()),
        set(preferences["work_days"]),
        unavailable_dates,
    )
    task = store.create_task(
        str(goal_id),
        {
            "step": next_step,
            "title": request.title.strip(),
            "description": request.description.strip(),
            "acceptance_criteria": request.acceptance_criteria.strip(),
            "time_box": request.time_box.strip() if request.time_box else None,
            "priority": request.priority,
            "estimated_hours": request.estimated_hours,
        },
        due_date.isoformat(),
    )
    if goal.get("target_deadline") and due_date.isoformat() > goal["target_deadline"]:
        store.create_notification(
            str(user["id"]),
            goal["id"],
            "schedule_conflict",
            "Task is after the deadline",
            f"{task['title']} is scheduled after the goal deadline.",
        )
    return _task_payload(task)


@router.delete("/tasks/{task_id}")
def delete_goal_task(
    task_id: uuid.UUID,
    request: TaskAgentRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    row = _task_with_goal(str(task_id), str(user["id"]), request.agent)
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    if not store.delete_task(str(user["id"]), str(task_id), request.agent):
        raise HTTPException(status_code=404, detail="Task not found.")
    return {"deleted": True, "task_id": str(task_id), "goal_id": row[1]["id"]}


@router.patch("/tasks/{task_id}/move")
def move_goal_task(
    task_id: uuid.UUID,
    request: MoveTaskRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    row = _task_with_goal(str(task_id), str(user["id"]), request.agent)
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    task, _goal = row
    if request.column == "done" and task["status"] != "completed":
        raise HTTPException(status_code=409, detail="Verify the task before moving it to Done.")
    if task["status"] == "completed" and request.column != "done":
        raise HTTPException(status_code=409, detail="A verified task must remain in Done.")
    saved_task = store.move_task(str(task_id), request.column)
    if saved_task is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    return _task_payload(saved_task)


@router.delete("/goals/{goal_id}/schedule")
def delete_goal_schedule(
    goal_id: uuid.UUID,
    request: TaskAgentRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    if not store.clear_schedule(str(user["id"]), str(goal_id), request.agent):
        raise HTTPException(status_code=404, detail="Goal not found.")
    goal = _goal_for_user(str(goal_id), str(user["id"]), request.agent)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    tasks = store.list_tasks(str(goal_id))
    return {
        "schedule": _schedule_payload(goal, tasks),
        "tasks": [_task_payload(task) for task in tasks],
    }


@router.post("/schedule/reschedule")
def reschedule_goal(
    request: RescheduleRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    user_id = str(user["id"])
    goal = _goal_for_user(request.goal_id, user_id, request.agent)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    if goal["status"] != "approved":
        raise HTTPException(status_code=409, detail="Approve this goal before rescheduling it.")
    tasks = store.list_tasks(request.goal_id)
    remaining = [task for task in tasks if task["status"] != "completed"]
    if not remaining:
        raise HTTPException(status_code=409, detail="There are no remaining tasks to reschedule.")
    history = store.chat_history(request.goal_id)
    try:
        result = run_goal_agent(
            request.agent,
            GoalMode.CORRECT,
            {
                "details": goal["details"],
                "current_plan": goal["plan_json"],
                "feedback": request.message,
                "chat_history": [
                    {"role": message["role"], "message": message["message"]}
                    for message in history
                ],
                "schedule": {
                    "target_deadline": goal.get("target_deadline"),
                    "preferences": {
                        "hours_per_day": request.hours_per_day,
                        "work_days": request.work_days,
                        "unavailable_dates": [
                            item.isoformat() for item in request.unavailable_dates
                        ],
                    },
                    "completed_tasks": [
                        _task_payload(task)
                        for task in tasks
                        if task["status"] == "completed"
                    ],
                    "remaining_tasks": [_task_payload(task) for task in remaining],
                },
            },
        )
    except (GoalAgentError, ConfigurationError) as exc:
        raise _agent_error(exc) from exc

    preferences = _schedule_preferences(request)
    dates = _schedule_task_dates(remaining, preferences, start_date=date.today())
    due_dates = {
        task["id"]: due_date for task, due_date in zip(
            sorted(remaining, key=lambda item: item["step"]), dates
        )
    }
    updated_goal, updated_tasks = store.save_schedule(
        request.goal_id,
        preferences,
        due_dates,
    )
    store.record_reschedule_decisions(
        user_id,
        request.goal_id,
        remaining,
        due_dates,
        request.message,
        {
            "what_changed": result["what_changed"],
            "assistant_reply": result["assistant_reply"],
        },
    )
    conflict = _schedule_conflict(dates, goal.get("target_deadline"))
    if conflict:
        store.create_notification(
            user_id,
            request.goal_id,
            "schedule_conflict",
            "Schedule exceeds the deadline",
            "The remaining work no longer fits before the target deadline. Adjust your daily capacity or deadline.",
        )
    store.create_notification(
        user_id,
        request.goal_id,
        "reschedule",
        "Schedule updated",
        result["assistant_reply"],
    )
    return {
        "goal": _goal_payload(updated_goal),
        "tasks": [_task_payload(task) for task in updated_tasks],
        "schedule": _schedule_payload(updated_goal, updated_tasks),
        "what_changed": result["what_changed"],
        "assistant_reply": result["assistant_reply"],
        "deadline_conflict": conflict,
    }


@router.post("/reschedule")
def ai_reschedule_goal(
    request: AIRescheduleRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    user_id = str(user["id"])
    goal = _goal_for_user(request.goal_id, user_id, request.agent)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    if goal["status"] != "approved":
        raise HTTPException(status_code=409, detail="Approve this goal before rescheduling it.")

    tasks = store.list_tasks(request.goal_id)
    pending = [task for task in tasks if task["status"] != "completed"]
    if not pending:
        raise HTTPException(status_code=409, detail="There are no remaining tasks to reschedule.")

    preferences = dict(goal["schedule_preferences"])
    if request.hours_per_day is not None:
        preferences["hours_per_day"] = request.hours_per_day
    if request.work_days is not None:
        preferences["work_days"] = request.work_days
    if request.unavailable_dates is not None:
        preferences["unavailable_dates"] = [
            item.isoformat() for item in request.unavailable_dates
        ]
    try:
        result = run_goal_agent(
            request.agent,
            GoalMode.RESCHEDULE,
            {
                "constraint": request.constraint.strip(),
                "today": date.today().isoformat(),
                "target_deadline": goal.get("target_deadline"),
                "schedule_preferences": preferences,
                "completed_tasks": [
                    _task_payload(task)
                    for task in tasks
                    if task["status"] == "completed"
                ],
                "pending_tasks": [_task_payload(task) for task in pending],
            },
        )
    except (GoalAgentError, ConfigurationError) as exc:
        raise _agent_error(exc) from exc

    returned_dates = result["task_dates"]
    expected_ids = {task["id"] for task in pending}
    actual_ids = [item["task_id"] for item in returned_dates]
    if len(actual_ids) != len(set(actual_ids)) or set(actual_ids) != expected_ids:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="BearX returned an incomplete or duplicate task schedule. No dates were changed.",
        )

    unavailable_dates = {
        date.fromisoformat(item) for item in preferences["unavailable_dates"]
    }
    work_days = set(preferences["work_days"])
    due_dates: dict[str, str] = {}
    for item in returned_dates:
        due_date = date.fromisoformat(item["due_date"])
        if due_date < date.today():
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="BearX returned a past due date. No dates were changed.",
            )
        if due_date.weekday() not in work_days or due_date in unavailable_dates:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="BearX scheduled a task on an unavailable day. No dates were changed.",
            )
        due_dates[item["task_id"]] = due_date.isoformat()

    updated_goal, updated_tasks = store.save_schedule(
        request.goal_id,
        preferences,
        due_dates,
    )
    store.record_reschedule_decisions(
        user_id,
        request.goal_id,
        pending,
        due_dates,
        request.constraint,
        {
            "what_changed": result["what_changed"],
            "assistant_reply": result["assistant_reply"],
        },
    )
    conflict = _schedule_conflict(
        [due_dates[task["id"]] for task in pending],
        goal.get("target_deadline"),
    )
    if conflict:
        store.create_notification(
            user_id,
            request.goal_id,
            "schedule_conflict",
            "Schedule exceeds the deadline",
            "BearX's updated schedule places remaining tasks after the target deadline.",
        )
    store.create_notification(
        user_id,
        request.goal_id,
        "reschedule",
        "Schedule updated",
        result["assistant_reply"],
    )
    _create_task_due_notifications(user_id, updated_goal, updated_tasks)
    return {
        "goal": _goal_payload(updated_goal),
        "tasks": [_task_payload(task) for task in updated_tasks],
        "schedule": _schedule_payload(updated_goal, updated_tasks),
        "what_changed": result["what_changed"],
        "assistant_reply": result["assistant_reply"],
        "deadline_conflict": conflict,
    }


@router.post("/schedule/plan")
def plan_goal_schedule(
    request: SchedulePlanRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    user_id = str(user["id"])
    goal = _goal_for_user(request.goal_id, user_id, request.agent)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    if goal["status"] != "approved":
        raise HTTPException(status_code=409, detail="Approve this goal before scheduling tasks.")
    tasks = store.list_tasks(request.goal_id)
    remaining = [task for task in tasks if task["status"] != "completed"]
    preferences = _schedule_preferences(request)
    dates = _schedule_task_dates(remaining, preferences)
    due_dates = {
        task["id"]: due_date for task, due_date in zip(
            sorted(remaining, key=lambda item: item["step"]), dates
        )
    }
    updated_goal, updated_tasks = store.save_schedule(
        request.goal_id,
        preferences,
        due_dates,
    )
    conflict = _schedule_conflict(dates, goal.get("target_deadline"))
    if conflict:
        store.create_notification(
            user_id,
            request.goal_id,
            "schedule_conflict",
            "Schedule exceeds the deadline",
            "The current capacity and working days place some tasks after the target deadline.",
        )
    return {
        "goal": _goal_payload(updated_goal),
        "tasks": [_task_payload(task) for task in updated_tasks],
        "schedule": _schedule_payload(updated_goal, updated_tasks),
        "deadline_conflict": conflict,
    }


@router.patch("/tasks/{task_id}/schedule")
def schedule_task(
    task_id: uuid.UUID,
    request: TaskScheduleRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    row = _task_with_goal(str(task_id), str(user["id"]), request.agent)
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    task, goal = row
    if task["status"] == "completed":
        raise HTTPException(status_code=409, detail="A completed task cannot be rescheduled.")
    updated = store.update_task_schedule(
        str(task_id),
        request.due_date.isoformat(),
        request.priority,
        request.estimated_hours,
    )
    if updated is None:
        raise HTTPException(status_code=409, detail="A completed task cannot be rescheduled.")
    if goal.get("target_deadline") and request.due_date.isoformat() > goal["target_deadline"]:
        store.create_notification(
            str(user["id"]),
            goal["id"],
            "schedule_conflict",
            "Task is after the deadline",
            f"{task['title']} is scheduled after the goal deadline.",
        )
    return {"task": _task_payload(updated)}


@router.get("/schedule")
def get_goal_schedule(
    goal_id: uuid.UUID | None = Query(default=None, alias="goalId"),
    user: dict = Depends(require_dashboard_user),
) -> dict:
    user_id = str(user["id"])
    if goal_id is not None:
        goal = _goal_for_user(str(goal_id), user_id)
        if goal is None:
            raise HTTPException(status_code=404, detail="Goal not found.")
        tasks = store.list_tasks(str(goal_id))
        _maybe_create_deadline_notification(user_id, goal)
        _create_task_due_notifications(user_id, goal, tasks)
        return _schedule_payload(goal, tasks)

    goals = store.list_user_goals(user_id)
    for goal in goals:
        _maybe_create_deadline_notification(user_id, goal)
        _create_task_due_notifications(
            user_id,
            goal,
            store.list_tasks(goal["id"]),
        )
    return {"tasks": store.list_user_tasks(user_id)}


@router.get("/schedules")
def get_schedules(
    goal_id: uuid.UUID | None = Query(default=None, alias="goalId"),
    user: dict = Depends(require_dashboard_user),
) -> dict:
    selected_goal_id = str(goal_id) if goal_id is not None else None
    if selected_goal_id is not None and _goal_for_user(
        selected_goal_id,
        str(user["id"]),
    ) is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    return {
        "schedules": store.get_schedules(str(user["id"]), selected_goal_id)
    }


@router.get("/analytics")
def get_goal_analytics(
    goal_id: uuid.UUID | None = Query(default=None, alias="goalId"),
    user: dict = Depends(require_dashboard_user),
) -> dict:
    user_id = str(user["id"])
    goal = None
    selected_goal_id = str(goal_id) if goal_id is not None else None
    if selected_goal_id is not None:
        goal = _goal_for_user(selected_goal_id, user_id)
        if goal is None:
            raise HTTPException(status_code=404, detail="Goal not found.")
    metrics = store.analytics_counts(user_id, selected_goal_id)
    tasks = store.list_user_tasks(user_id, selected_goal_id)
    completed = [task for task in tasks if task["status"] == "completed"]
    completed_days = {
        datetime.fromisoformat(task["completed_at"]).date()
        for task in completed
        if task.get("completed_at")
    }
    cursor = date.today() if date.today() in completed_days else date.today() - timedelta(days=1)
    streak = 0
    while cursor in completed_days:
        streak += 1
        cursor -= timedelta(days=1)
    total = metrics["total_tasks"]
    completed_count = metrics["completed_tasks"]
    result = {
        "goal_id": selected_goal_id,
        "goal_title": goal["goal_title"] if goal else None,
        "total_goals": metrics["total_goals"],
        "total_tasks": total,
        "completed_tasks": completed_count,
        "pending_tasks": metrics["pending_tasks"],
        "completion_percent": round(completed_count * 100 / total) if total else 0,
        "streak_days": streak,
    }
    store.record_analytics_report(user_id, selected_goal_id, result)
    reports, activity = store.analytics_history(user_id, selected_goal_id)
    result["history"] = [
        {
            "date": report.get("generated_at"),
            "report_type": report.get("report_type"),
            "data": report.get("data") or {},
        }
        for report in reports
    ]
    result["recent_activity"] = activity
    return result


@router.get("/notifications")
def get_goal_notifications(
    goal_id: uuid.UUID | None = Query(default=None, alias="goalId"),
    user: dict = Depends(require_dashboard_user),
) -> dict:
    user_id = str(user["id"])
    selected_goal_id = str(goal_id) if goal_id is not None else None
    goals = store.list_user_goals(user_id, selected_goal_id)
    if selected_goal_id is not None and not goals:
        raise HTTPException(status_code=404, detail="Goal not found.")
    notifications = []
    for goal in goals:
        _maybe_create_deadline_notification(user_id, goal)
        store.sync_reschedule_notifications(user_id, goal["id"])
        _create_task_due_notifications(
            user_id,
            goal,
            store.list_tasks(goal["id"]),
        )
        notifications.extend(store.list_notifications(user_id, goal["id"]))
    notifications.sort(
        key=lambda item: (item["created_at"] or "", item["id"]),
        reverse=True,
    )
    return {"notifications": notifications}


@router.post("/notifications/read")
def mark_notifications_read(
    request: NotificationsReadRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    goal = _goal_for_user(request.goal_id, str(user["id"]), request.agent)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    updated = store.mark_notifications_read(
        str(user["id"]),
        request.goal_id,
        request.notification_ids,
    )
    return {"updated": len(updated), "notifications": updated}


@router.post("/notifications/{notification_id}/remind-later")
def remind_later(
    notification_id: uuid.UUID,
    request: NotificationRemindRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    goal = _goal_for_user(request.goal_id, str(user["id"]), request.agent)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    notification = next(
        (
            item
            for item in store.list_notifications(str(user["id"]), request.goal_id)
            if item["id"] == str(notification_id)
        ),
        None,
    )
    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found.")
    snoozed_until = (datetime.now(timezone.utc) + timedelta(minutes=request.minutes)).isoformat()
    saved = store.snooze_notification(str(user["id"]), str(notification_id), snoozed_until)
    return {"notification": saved}


@router.post("/notifications/{notification_id}/dismiss")
def dismiss_notification(
    notification_id: uuid.UUID,
    request: GoalIdRequest,
    user: dict = Depends(require_dashboard_user),
) -> dict:
    goal = _goal_for_user(request.goal_id, str(user["id"]), request.agent)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found.")
    notification = next(
        (
            item
            for item in store.list_notifications(str(user["id"]), request.goal_id)
            if item["id"] == str(notification_id)
        ),
        None,
    )
    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found.")
    dismissed = store.dismiss_notification(str(user["id"]), str(notification_id))
    if dismissed is None:
        raise HTTPException(status_code=404, detail="Notification not found.")
    return {"notification": dismissed}
