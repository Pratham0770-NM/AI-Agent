import type { ExaminationGrade } from "../shared/goal-types";

export interface MomentumStep {
  step: number;
  title: string;
  detail: string;
  time_box: string;
}

export interface MomentumAnalyzeResponse {
  sprint_goal: string;
  description: string;
  acceptance_criteria: string[];
  estimated_duration: string;
  task_plan: MomentumStep[];
}

export type MomentumCorrectionPlan = Omit<MomentumAnalyzeResponse, "estimated_duration">;

export interface MomentumCorrectResponse {
  what_changed: string;
  revised_plan: MomentumCorrectionPlan;
  assistant_reply: string;
}

export interface MomentumDecomposedTask {
  step: number;
  title: string;
  description: string;
  acceptance_criteria: string;
  time_box: string;
}

export interface MomentumDecomposeResponse {
  tasks: MomentumDecomposedTask[];
}

export interface MomentumExamineQuestionsResponse {
  asks: [
    "Paste an artifact link or describe what you shipped",
    "Write 2 lines: what worked, what didn't",
  ];
}

export type MomentumExamineGradeResponse = ExaminationGrade;
