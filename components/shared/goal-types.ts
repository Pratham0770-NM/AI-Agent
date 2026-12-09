export type GoalAgent = "pathfinder" | "momentum";

export interface ExaminationGrade {
  score: number;
  passed: boolean;
  feedback: string[];
  summary: string;
}

export interface CoachResponse {
  summary: string;
  next_step: string;
  encouragement: string;
}

export interface GoalTask {
  id: string;
  goal_id: string;
  agent: GoalAgent;
  step: number;
  title: string;
  description: string;
  acceptance_criteria: string;
  time_box: string | null;
  status: "not_completed" | "completed";
  column: "todo" | "doing" | "done";
  due_date?: string | null;
  priority: "low" | "medium" | "high";
  estimated_hours: number;
  completed_at?: string | null;
}

export interface GoalSchedulePreferences {
  hours_per_day: number;
  work_days: number[];
  unavailable_dates: string[];
}

export interface GoalSchedule {
  goal_id: string;
  target_deadline: string | null;
  schedule_preferences: GoalSchedulePreferences;
  tasks: Array<Pick<
    GoalTask,
    | "id"
    | "step"
    | "title"
    | "description"
    | "acceptance_criteria"
    | "priority"
    | "estimated_hours"
    | "status"
    | "column"
    | "due_date"
  >>;
}

export interface GoalAnalytics {
  goal_id: string;
  goal_title: string;
  total_tasks: number;
  completed_tasks: number;
  pending_tasks: number;
  completion_percent: number;
  streak_days: number;
}

export interface GoalNotification {
  id: string;
  goal_id: string;
  category: "deadline" | "reschedule" | "schedule_conflict";
  title: string;
  message: string;
  created_at: string;
  snoozed_until: string | null;
  dismissed_at: string | null;
}
