import type { ExaminationGrade } from "../shared/goal-types";

export interface PathfinderStep {
  step: number;
  title: string;
  detail: string;
}

export interface PathfinderAnalyzeResponse {
  goal_title: string;
  description: string;
  success_criteria: string[];
  estimated_duration: string;
  task_plan: PathfinderStep[];
}

export type PathfinderCorrectionPlan = Omit<PathfinderAnalyzeResponse, "estimated_duration">;

export interface PathfinderCorrectResponse {
  what_changed: string;
  revised_plan: PathfinderCorrectionPlan;
  assistant_reply: string;
}

export interface PathfinderDecomposedTask {
  step: number;
  title: string;
  description: string;
  acceptance_criteria: string;
}

export interface PathfinderDecomposeResponse {
  tasks: PathfinderDecomposedTask[];
}

export interface PathfinderExamineQuestionsResponse {
  questions: [string, string, string];
}

export type PathfinderExamineGradeResponse = ExaminationGrade;
