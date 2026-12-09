ALTER TABLE goals
    ADD COLUMN IF NOT EXISTS agent TEXT NOT NULL DEFAULT 'pathfinder',
    ADD COLUMN IF NOT EXISTS details TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS success_criteria JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS estimated_duration TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS plan_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS schedule_preferences JSONB NOT NULL
        DEFAULT '{"hours_per_day":3,"work_days":[0,1,2,3,4],"unavailable_dates":[]}'::jsonb;

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS agent TEXT NOT NULL DEFAULT 'pathfinder',
    ADD COLUMN IF NOT EXISTS acceptance_criteria TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS time_box TEXT,
    ADD COLUMN IF NOT EXISTS priority TEXT NOT NULL DEFAULT 'medium',
    ADD COLUMN IF NOT EXISTS estimated_hours DOUBLE PRECISION NOT NULL DEFAULT 2.0,
    ADD COLUMN IF NOT EXISTS board_column TEXT NOT NULL DEFAULT 'todo',
    ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ;

ALTER TABLE task_verifications
    ADD COLUMN IF NOT EXISTS artifact TEXT,
    ADD COLUMN IF NOT EXISTS feedback JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS summary TEXT NOT NULL DEFAULT '';

ALTER TABLE goal_milestones
    ADD COLUMN IF NOT EXISTS step_no INTEGER,
    ADD COLUMN IF NOT EXISTS detail TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS time_box TEXT,
    ADD COLUMN IF NOT EXISTS acceptance_criteria TEXT NOT NULL DEFAULT '';

ALTER TABLE schedules
    ADD COLUMN IF NOT EXISTS preferences JSONB NOT NULL
        DEFAULT '{"hours_per_day":3,"work_days":[0,1,2,3,4],"unavailable_dates":[]}'::jsonb;

ALTER TABLE reschedule_decisions
    ADD COLUMN IF NOT EXISTS goal_id UUID REFERENCES goals(id) ON DELETE CASCADE,
    ADD COLUMN IF NOT EXISTS task_id UUID REFERENCES tasks(id) ON DELETE CASCADE;

ALTER TABLE reports
    ADD COLUMN IF NOT EXISTS goal_id UUID REFERENCES goals(id) ON DELETE CASCADE;

CREATE TABLE IF NOT EXISTS notifications (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    goal_id UUID NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    snoozed_until TIMESTAMPTZ,
    dismissed_at TIMESTAMPTZ,
    dedupe_key TEXT
);

CREATE INDEX IF NOT EXISTS ix_goals_user_agent_created
    ON goals(user_id, agent, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_tasks_goal_order
    ON tasks(goal_id, order_index);
CREATE INDEX IF NOT EXISTS ix_schedules_user_goal
    ON schedules(user_id, goal_id);
CREATE INDEX IF NOT EXISTS ix_schedule_items_schedule_date
    ON schedule_items(schedule_id, scheduled_date);
CREATE INDEX IF NOT EXISTS ix_reschedule_decisions_user_created
    ON reschedule_decisions(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_reports_user_generated
    ON reports(user_id, generated_at DESC);
CREATE INDEX IF NOT EXISTS ix_notifications_user_goal
    ON notifications(user_id, goal_id, created_at DESC);

NOTIFY pgrst, 'reload schema';
