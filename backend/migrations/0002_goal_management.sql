CREATE TABLE IF NOT EXISTS goals (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    agent TEXT NOT NULL CHECK (agent IN ('pathfinder', 'momentum')),
    details TEXT NOT NULL,
    goal_title TEXT NOT NULL,
    description TEXT NOT NULL,
    success_criteria JSON NOT NULL,
    estimated_duration TEXT NOT NULL,
    plan_json JSON NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'approved', 'needs_correction')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_goals_user_id ON goals(user_id);

CREATE TABLE IF NOT EXISTS tasks (
    id UUID PRIMARY KEY,
    goal_id UUID NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    agent TEXT NOT NULL CHECK (agent IN ('pathfinder', 'momentum')),
    step_no INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    acceptance_criteria TEXT NOT NULL,
    time_box TEXT,
    status TEXT NOT NULL CHECK (status IN ('not_completed', 'completed')),
    board_column TEXT NOT NULL CHECK (board_column IN ('todo', 'doing', 'done')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_tasks_goal_id ON tasks(goal_id);

CREATE TABLE IF NOT EXISTS goal_chat (
    id UUID PRIMARY KEY,
    goal_id UUID NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    message TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_goal_chat_goal_id ON goal_chat(goal_id);

CREATE TABLE IF NOT EXISTS task_verifications (
    id UUID PRIMARY KEY,
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    questions JSON NOT NULL,
    answers JSON NOT NULL,
    artifact TEXT,
    score DOUBLE PRECISION NOT NULL CHECK (score >= 0 AND score <= 1),
    passed BOOLEAN NOT NULL,
    feedback JSON NOT NULL,
    summary TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_task_verifications_task_id ON task_verifications(task_id);
