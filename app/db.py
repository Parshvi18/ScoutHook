import json
import asyncpg
from app.models import Enrichment, LocalEnrichment

async def create_pool(url: str):
    return await asyncpg.create_pool(url, min_size=1, max_size=5, timeout=15, command_timeout=10)

async def enqueue(pool, user_id: str, email: str):
    async with pool.acquire(timeout=10) as conn, conn.transaction():
        await conn.execute('''INSERT INTO users (user_id,email) VALUES ($1,$2)
            ON CONFLICT (user_id) DO UPDATE SET email=EXCLUDED.email,
              onboarding_track=CASE WHEN users.email IS DISTINCT FROM EXCLUDED.email THEN 'self_serve' ELSE users.onboarding_track END,
              enrichment_data=CASE WHEN users.email IS DISTINCT FROM EXCLUDED.email THEN NULL ELSE users.enrichment_data END,
              enrichment_status=CASE WHEN users.email IS DISTINCT FROM EXCLUDED.email THEN 'pending' ELSE users.enrichment_status END,
              updated_at=now()''', user_id, email)
        job = await conn.fetchrow('''INSERT INTO enrichment_jobs (user_id,email) VALUES ($1,$2)
            ON CONFLICT (user_id,email) DO UPDATE SET status='pending', attempts=0, available_at=now(), updated_at=now()
            WHERE enrichment_jobs.status='failed' OR (enrichment_jobs.status='completed' AND EXISTS (SELECT 1 FROM users WHERE users.user_id=$1 AND users.enrichment_status='pending')) RETURNING status ''', user_id, email)
        if job:
            await conn.execute("UPDATE users SET enrichment_status='pending', updated_at=now() WHERE user_id=$1 AND email=$2 AND enrichment_status='failed'", user_id, email)

async def claim(pool):
    async with pool.acquire() as conn:
        return await conn.fetchrow('''WITH candidate AS (
            SELECT id FROM enrichment_jobs WHERE
              (status='pending' AND available_at<=now()) OR
              (status='processing' AND locked_at < now()-interval '2 minutes')
            ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1)
            UPDATE enrichment_jobs j SET status='processing', attempts=j.attempts+1,
              locked_at=now(), updated_at=now() FROM candidate WHERE j.id=candidate.id RETURNING j.*''')

async def cache_get(pool, domain):
    value = await pool.fetchval('SELECT enrichment_data FROM company_enrichments WHERE domain=$1 AND expires_at>now()', domain)
    if not value:
        return None
    data = json.loads(value)
    return (LocalEnrichment if 'evidence_keywords' in data else Enrichment).model_validate(data)

async def cache_put(pool, domain, data):
    await pool.execute('''INSERT INTO company_enrichments(domain,enrichment_data,expires_at)
        VALUES($1,$2::jsonb,now()+interval '30 days') ON CONFLICT(domain) DO UPDATE SET
        enrichment_data=EXCLUDED.enrichment_data,expires_at=EXCLUDED.expires_at,updated_at=now()''', domain, data.model_dump_json())

async def complete(pool, job, data=None, skipped=False, source=None):
    async with pool.acquire() as conn, conn.transaction():
        if data:
            await conn.execute('''UPDATE users SET onboarding_track=$3,enrichment_data=$4::jsonb,
                enrichment_status='complete',updated_at=now() WHERE user_id=$1 AND email=$2''', job['user_id'], job['email'], data.recommended_track, json.dumps({**data.model_dump(), 'enrichment_source': source}))
        elif skipped:
            await conn.execute("UPDATE users SET enrichment_status='skipped',updated_at=now() WHERE user_id=$1 AND email=$2", job['user_id'], job['email'])
        await conn.execute("UPDATE enrichment_jobs SET status='completed',updated_at=now() WHERE id=$1 AND attempts=$2", job['id'], job['attempts'])

async def fail(pool, job):
    async with pool.acquire() as conn, conn.transaction():
        if job['attempts'] >= 3:
            await conn.execute("UPDATE users SET enrichment_status='failed',updated_at=now() WHERE user_id=$1 AND email=$2 AND enrichment_status='pending'", job['user_id'], job['email'])
            await conn.execute("UPDATE enrichment_jobs SET status='failed',updated_at=now() WHERE id=$1 AND attempts=$2", job['id'], job['attempts'])
        else:
            await conn.execute("UPDATE enrichment_jobs SET status='pending',available_at=now()+interval '5 seconds',updated_at=now() WHERE id=$1 AND attempts=$2", job['id'], job['attempts'])
