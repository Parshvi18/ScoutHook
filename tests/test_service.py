from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from httpx import ASGITransport, AsyncClient
from app import worker
from app.main import app, webhook_auth, api_auth
from app.models import Enrichment

@pytest.mark.asyncio
async def test_endpoints():
    pool = SimpleNamespace(fetchrow=AsyncMock(return_value={'onboarding_track': 'self_serve', 'enrichment_status': 'pending'}))
    app.state.pool = pool
    app.dependency_overrides[webhook_auth] = lambda: None
    app.dependency_overrides[api_auth] = lambda: None
    from app import db
    original = db.enqueue
    db.enqueue = AsyncMock()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
            response = await client.post('/webhooks/signup', json={'user_id': 'u1', 'email': 'a@business.com'})
            assert response.status_code == 200
            config = await client.get('/api/user/u1/onboarding-config')
            assert config.json()['recommended_track'] == 'self_serve'
            assert len(config.json()['checklist']) == 3
            assert (await client.post('/webhooks/signup', json={'user_id': 'u1', 'email': 'bad'})).status_code == 422
        db.enqueue.assert_awaited_once()
    finally:
        db.enqueue = original
        app.dependency_overrides.clear()

@pytest.mark.asyncio
async def test_worker_enriches_and_uses_cache(monkeypatch):
    result = Enrichment(category='SaaS', icp_fit_score=8, recommended_track='enterprise', pain_points=['scale', 'security'], one_line_summary='Business software')
    monkeypatch.setattr(worker.db, 'cache_get', AsyncMock(return_value=None))
    monkeypatch.setattr(worker.db, 'cache_put', AsyncMock())
    monkeypatch.setattr(worker.db, 'complete', AsyncMock())
    monkeypatch.setattr(worker, 'scrape', AsyncMock(return_value='company text'))
    monkeypatch.setattr(worker, 'classify', AsyncMock(return_value=result))
    monkeypatch.setattr(worker, 'alert', AsyncMock())
    config = SimpleNamespace(search_api_key='', openai_api_key='key', openai_model='model', slack_webhook_url='')
    job = {'id': 1, 'user_id': 'u', 'email': 'a@business.com', 'attempts': 1}
    await worker.process(None, job, config)
    worker.db.complete.assert_awaited_once_with(None, job, result, source="new_analysis")
    worker.scrape.assert_awaited_once()
    worker.db.cache_get.return_value = result
    await worker.process(None, job, config)
    assert worker.scrape.await_count == 1
    worker.db.complete.assert_awaited_with(None, job, result, source="cache")

@pytest.mark.asyncio
async def test_consumer_skipped(monkeypatch):
    monkeypatch.setattr(worker.db, 'complete', AsyncMock())
    monkeypatch.setattr(worker, 'scrape', AsyncMock())
    job = {'id': 1, 'email': 'a@gmail.com', 'attempts': 1}
    await worker.process(None, job, SimpleNamespace())
    worker.db.complete.assert_awaited_once_with(None, job, skipped=True)
    worker.scrape.assert_not_awaited()

@pytest.mark.asyncio
async def test_local_classifier_without_api_key():
    from app.llm import classify
    result = await classify('A payments platform for enterprise teams', '', '', provider='local')
    assert result.category == 'Financial technology'
    assert result.recommended_track == 'enterprise'
    assert len(result.pain_points) == 2
    assert 'Demo estimate' in result.one_line_summary

@pytest.mark.asyncio
async def test_local_classifier_defaults():
    from app.llm import classify
    result = await classify('An unfamiliar business', '', '', provider='local')
    assert result.recommended_track == 'self_serve'
    assert result.icp_fit_score == 5

@pytest.mark.asyncio
async def test_local_demo_requires_explicit_opt_in_and_local_host(monkeypatch):
    from app.main import local_demo_only
    from app import main
    from starlette.requests import Request
    from fastapi import HTTPException
    monkeypatch.setattr(main, 'settings', lambda: SimpleNamespace(demo_dashboard=True))
    def request(client, host, method='GET', origin=None):
        headers = [(b'host', host.encode())]
        if origin:
            headers.append((b'origin', origin.encode()))
        return Request({'type':'http', 'method':method, 'scheme':'http', 'path':'/demo', 'query_string':b'', 'headers':headers, 'client':(client, 1234), 'server':('127.0.0.1',8002)})
    await local_demo_only(request('127.0.0.1', '127.0.0.1:8002'))
    with pytest.raises(HTTPException):
        await local_demo_only(request('192.0.2.1', '127.0.0.1:8002'))
    with pytest.raises(HTTPException):
        await local_demo_only(request('127.0.0.1', 'evil.example'))
    with pytest.raises(HTTPException):
        await local_demo_only(request('127.0.0.1', '127.0.0.1:8002', 'POST', 'https://evil.example'))

@pytest.mark.asyncio
async def test_local_explanation_tracks_actual_matches():
    from app.llm import classify
    result = await classify('Software for enterprise teams', '', '', provider='local')
    assert result.evidence_keywords == ['enterprise']
    fallback = await classify('A small shop', '', '', provider='local')
    assert fallback.evidence_keywords == []

@pytest.mark.asyncio
async def test_recent_signups_reports_saved_source():
    from datetime import datetime, timezone
    from app.main import demo_recent
    import json
    row = {'user_id': 'u1', 'email': 'user@company.com', 'onboarding_track': 'enterprise',
           'enrichment_status': 'complete', 'enrichment_data': json.dumps({'category': 'Software', 'enrichment_source': 'cache'}),
           'updated_at': datetime(2026, 1, 1, tzinfo=timezone.utc), 'review_status': 'new'}
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(pool=SimpleNamespace(fetch=AsyncMock(return_value=[row])))))
    result = await demo_recent(request)
    assert result['signups'][0]['enrichment_source'] == 'cache'
    assert result['signups'][0]['category'] == 'Software'

@pytest.mark.asyncio
async def test_review_status_update_and_missing_user():
    from app.main import update_demo_review, ReviewUpdate
    from fastapi import HTTPException
    pool = SimpleNamespace(fetchrow=AsyncMock(return_value={'review_status': 'reviewed'}))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(pool=pool)))
    assert await update_demo_review('u1', ReviewUpdate(review_status='reviewed'), request) == {'review_status': 'reviewed'}
    pool.fetchrow.assert_awaited_once()
    pool.fetchrow.return_value = None
    with pytest.raises(HTTPException) as exc:
        await update_demo_review('missing', ReviewUpdate(review_status='new'), request)
    assert exc.value.status_code == 404

@pytest.mark.asyncio
async def test_notes_save_and_missing_user():
    from app.main import update_demo_notes, LeadNotesUpdate
    from fastapi import HTTPException
    pool = SimpleNamespace(fetchrow=AsyncMock(return_value={'notes': 'Ask about rollout'}))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(pool=pool)))
    assert await update_demo_notes('u1', LeadNotesUpdate(notes='Ask about rollout'), request) == {'notes': 'Ask about rollout'}
    pool.fetchrow.return_value = None
    with pytest.raises(HTTPException) as exc:
        await update_demo_notes('missing', LeadNotesUpdate(notes='note'), request)
    assert exc.value.status_code == 404
