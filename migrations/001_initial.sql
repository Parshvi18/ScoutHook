CREATE TABLE IF NOT EXISTS users (
    user_id text PRIMARY KEY,
    email text NOT NULL,
    onboarding_track text NOT NULL DEFAULT 'self_serve' CHECK (onboarding_track IN ('self_serve','team_collab','enterprise')),
    enrichment_data jsonb,
    enrichment_status text NOT NULL DEFAULT 'pending' CHECK (enrichment_status IN ('pending','complete','skipped','failed')),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS company_enrichments (
    domain text PRIMARY KEY,
    enrichment_data jsonb NOT NULL,
    expires_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS enrichment_jobs (
    id bigserial PRIMARY KEY,
    user_id text NOT NULL REFERENCES users(user_id),
    email text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','processing','completed','failed')),
    attempts integer NOT NULL DEFAULT 0,
    available_at timestamptz NOT NULL DEFAULT now(),
    locked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, email)
);
CREATE INDEX IF NOT EXISTS enrichment_jobs_ready_idx ON enrichment_jobs (available_at, id) WHERE status = 'pending';
