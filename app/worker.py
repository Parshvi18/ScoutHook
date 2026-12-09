import asyncio
import logging
from urllib.parse import urlsplit
import httpx
from app import db
from app.config import settings
from app.llm import classify
from app.scraper import scrape

log = logging.getLogger(__name__)
CONSUMER = {'gmail.com','googlemail.com','yahoo.com','yahoo.co.uk','outlook.com','hotmail.com','live.com','icloud.com','me.com','aol.com','proton.me','protonmail.com','mail.com','gmx.com','zoho.com'}

async def alert(url, domain, data):
    if not url or data.icp_fit_score < 8:
        return
    try:
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.hostname != 'hooks.slack.com':
            raise ValueError('Invalid Slack webhook URL')
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            response = await client.post(url, json={'text': f"High-fit signup: {domain}\nScore: {data.icp_fit_score}/10 | Track: {data.recommended_track}\n{data.one_line_summary}"})
            response.raise_for_status()
    except Exception as exc:
        log.warning('slack_failed', extra={'error_type': type(exc).__name__})

async def process(pool, job, config):
    try:
        domain = job['email'].rsplit('@', 1)[1].lower().encode('idna').decode('ascii')
        if domain in CONSUMER:
            await db.complete(pool, job, skipped=True)
            return
        data = await db.cache_get(pool, domain)
        source = 'cache' if data is not None else 'new_analysis'
        if data is None:
            text = await scrape(domain, config.search_api_key)
            if not text:
                raise ValueError('No usable company content')
            data = await classify(text, config.openai_api_key, config.openai_model, provider=getattr(config, 'llm_provider', 'openai'), gemini_api_key=getattr(config, 'gemini_api_key', ''), gemini_model=getattr(config, 'gemini_model', 'gemini-2.5-flash'))
            await db.cache_put(pool, domain, data)
        await db.complete(pool, job, data, source=source)
        await alert(config.slack_webhook_url, domain, data)
    except Exception as exc:
        log.exception('job_failed', extra={'job_id': job['id'], 'error_type': type(exc).__name__})
        await db.fail(pool, job)

async def run_loop(pool, config):
    while True:
        try:
            job = await db.claim(pool)
            if job:
                await process(pool, job, config)
            else:
                await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception('worker_loop_failed')
            await asyncio.sleep(1)

async def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    config = settings()
    pool = await db.create_pool(config.database_url)
    try:
        await asyncio.gather(*(run_loop(pool, config) for _ in range(config.worker_concurrency)))
    finally:
        await pool.close()

if __name__ == '__main__':
    asyncio.run(main())
