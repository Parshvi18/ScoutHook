import secrets
import logging
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from app import db
from app.config import settings
from app.models import Signup

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await db.create_pool(settings().database_url)
    yield
    await app.state.pool.close()

app = FastAPI(title='ScoutHook', lifespan=lifespan)
log = logging.getLogger('uvicorn.error')

def authorize(value, expected):
    if not value or not secrets.compare_digest(value, expected):
        raise HTTPException(status_code=401, detail='Unauthorized')

async def webhook_auth(x_webhook_secret: str = Header(default='')):
    authorize(x_webhook_secret, settings().webhook_secret)

async def api_auth(x_api_key: str = Header(default='')):
    authorize(x_api_key, settings().api_key)

@app.post('/webhooks/signup', dependencies=[Depends(webhook_auth)])
async def signup(body: Signup, request: Request):
    try:
        await db.enqueue(request.app.state.pool, body.user_id, str(body.email).lower())
    except Exception as exc:
        log.error('signup_queue_failed error_type=%s', type(exc).__name__)
        raise HTTPException(status_code=503, detail='Queue unavailable; retry delivery') from None
    return {'status': 'queued'}

CHECKLISTS = {
    'self_serve': ['Create your workspace', 'Connect your first data source', 'Complete your first workflow'],
    'team_collab': ['Create your team workspace', 'Invite your teammates', 'Build your first shared workflow'],
    'enterprise': ['Set up your organization', 'Configure security and access', 'Plan your rollout with your account team'],
}

@app.get('/api/user/{user_id}/onboarding-config', dependencies=[Depends(api_auth)])
async def onboarding_config(user_id: str, request: Request):
    row = await request.app.state.pool.fetchrow('SELECT onboarding_track,enrichment_status FROM users WHERE user_id=$1', user_id)
    if row is None:
        raise HTTPException(status_code=404, detail='User not found')
    track = row['onboarding_track'] if row['onboarding_track'] in CHECKLISTS else 'self_serve'
    return {'recommended_track': track, 'checklist': CHECKLISTS[track], 'enrichment_status': row['enrichment_status']}

# This is a local-only convenience interface, not an authentication mechanism.
# Never enable it on a publicly accessible service or behind a public proxy.
async def local_demo_only(request: Request):
    from urllib.parse import urlsplit
    if not settings().demo_dashboard:
        raise HTTPException(status_code=404, detail='Not found')
    client = request.client.host if request.client else ''
    host = request.url.hostname
    if client not in ('127.0.0.1', '::1') or host not in ('127.0.0.1', 'localhost', '::1'):
        raise HTTPException(status_code=403, detail='Local demo only')
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        origin = request.headers.get('origin', '')
        expected = f'{request.url.scheme}://{request.headers.get("host", "")}'
        if origin != expected:
            raise HTTPException(status_code=403, detail='Invalid origin')

@app.get('/demo', dependencies=[Depends(local_demo_only)])
async def demo_page():
    from pathlib import Path
    from fastapi.responses import FileResponse
    return FileResponse(Path(__file__).parent / 'static' / 'dashboard.html', headers={'Cache-Control': 'no-store', 'Content-Security-Policy': "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"})

@app.post('/demo/signup', dependencies=[Depends(local_demo_only)])
async def demo_signup(body: Signup, request: Request):
    return await signup(body, request)

@app.get('/demo/user/{user_id}', dependencies=[Depends(local_demo_only)])
async def demo_user(user_id: str, request: Request):
    import json
    row = await request.app.state.pool.fetchrow("SELECT u.user_id,u.email,u.onboarding_track,u.enrichment_status,u.enrichment_data,COALESCE(r.review_status, 'new') AS review_status, COALESCE(r.notes, '') AS notes FROM users u LEFT JOIN lead_reviews r ON r.user_id=u.user_id WHERE u.user_id=$1", user_id)
    if row is None:
        raise HTTPException(status_code=404, detail='User not found')
    track = row['onboarding_track'] if row['onboarding_track'] in CHECKLISTS else 'self_serve'
    return {'user_id': row['user_id'], 'email': row['email'], 'review_status': row['review_status'], 'notes': row['notes'], 'recommended_track': track, 'checklist': CHECKLISTS[track], 'enrichment_status': row['enrichment_status'], 'enrichment_data': json.loads(row['enrichment_data']) if row['enrichment_data'] else None}

@app.get('/demo/recent', dependencies=[Depends(local_demo_only)])
async def demo_recent(request: Request):
    import json
    rows = await request.app.state.pool.fetch('''SELECT u.user_id, u.email, u.onboarding_track, u.enrichment_status,
        u.enrichment_data, u.updated_at, COALESCE(r.review_status, 'new') AS review_status
        FROM users u LEFT JOIN lead_reviews r ON r.user_id=u.user_id ORDER BY u.updated_at DESC, u.user_id LIMIT 20''')
    results = []
    for row in rows:
        data = json.loads(row['enrichment_data']) if row['enrichment_data'] else {}
        results.append({'user_id': row['user_id'], 'email': row['email'],
                        'recommended_track': row['onboarding_track'], 'enrichment_status': row['enrichment_status'],
                        'category': data.get('category'), 'review_status': row['review_status'], 'enrichment_source': data.get('enrichment_source'),
                        'updated_at': row['updated_at'].isoformat()})
    return {'signups': results}

from typing import Literal
from pydantic import BaseModel, Field

class ReviewUpdate(BaseModel):
    review_status: Literal['new', 'reviewed', 'follow_up_planned']

@app.put('/demo/user/{user_id}/review', dependencies=[Depends(local_demo_only)])
async def update_demo_review(user_id: str, body: ReviewUpdate, request: Request):
    result = await request.app.state.pool.fetchrow(
        """INSERT INTO lead_reviews(user_id, review_status)
           SELECT user_id, $2 FROM users WHERE user_id=$1
           ON CONFLICT(user_id) DO UPDATE SET review_status=EXCLUDED.review_status, updated_at=now()
           RETURNING review_status""", user_id, body.review_status)
    if result is None:
        raise HTTPException(status_code=404, detail='User not found')
    return {'review_status': result['review_status']}

class LeadNotesUpdate(BaseModel):
    notes: str = Field(max_length=2000)

@app.put('/demo/user/{user_id}/notes', dependencies=[Depends(local_demo_only)])
async def update_demo_notes(user_id: str, body: LeadNotesUpdate, request: Request):
    result = await request.app.state.pool.fetchrow(
        """INSERT INTO lead_reviews(user_id, notes)
           SELECT user_id, $2 FROM users WHERE user_id=$1
           ON CONFLICT(user_id) DO UPDATE SET notes=EXCLUDED.notes, updated_at=now()
           RETURNING notes""", user_id, body.notes)
    if result is None:
        raise HTTPException(status_code=404, detail='User not found')
    return {'notes': result['notes']}
