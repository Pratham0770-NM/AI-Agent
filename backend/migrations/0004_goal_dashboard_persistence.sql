ALTER TABLE bearx_goal_studio_goals
    ADD COLUMN IF NOT EXISTS target_deadline DATE;
ALTER TABLE bearx_goal_studio_goals
    ADD COLUMN IF NOT EXISTS schedule_preferences JSON NOT NULL
    DEFAULT '{"hours_per_day":3,"work_days":[0,1,2,3,4],"unavailable_dates":[]}';

ALTER TABLE bearx_goal_studio_tasks
    ADD COLUMN IF NOT EXISTS due_date DATE;
ALTER TABLE bearx_goal_studio_tasks
    ADD COLUMN IF NOT EXISTS priority TEXT NOT NULL DEFAULT 'medium';
ALTER TABLE bearx_goal_studio_tasks
    ADD COLUMN IF NOT EXISTS estimated_hours DOUBLE PRECISION NOT NULL DEFAULT 2.0;
ALTER TABLE bearx_goal_studio_tasks
    ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS bearx_goal_studio_notifications (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    goal_id UUID NOT NULL REFERENCES bearx_goal_studio_goals(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    snoozed_until TIMESTAMPTZ,
    dismissed_at TIMESTAMPTZ,
    dedupe_key TEXT
);
CREATE INDEX IF NOT EXISTS ix_bearx_goal_studio_notifications_user_goal
    ON bearx_goal_studio_notifications(user_id, goal_id);
