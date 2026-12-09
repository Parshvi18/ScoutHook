CREATE TABLE IF NOT EXISTS lead_reviews (
    user_id text PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    review_status text NOT NULL DEFAULT 'new' CHECK (review_status IN ('new', 'reviewed', 'follow_up_planned')),
    updated_at timestamptz NOT NULL DEFAULT now()
);
