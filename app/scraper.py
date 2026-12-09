import asyncio
import ipaddress
import logging
import socket
from urllib.parse import urljoin, urlsplit
import httpx
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)
MAX_BYTES = 1_000_000

async def public_ip(host: str) -> str:
    # Connect to the validated address directly, preventing DNS rebinding.
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = {item[4][0] for item in infos}
    if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
        raise ValueError('Target has non-public addresses')
    return sorted(addresses)[0]

async def fetch_page(client: httpx.AsyncClient, url: str) -> str:
    try:
        for _ in range(4):
            parsed = urlsplit(url)
            if parsed.scheme != 'https' or not parsed.hostname or parsed.port not in (None, 443) or parsed.username or parsed.password:
                raise ValueError('Only public HTTPS targets on port 443 are allowed')
            host = parsed.hostname.encode('idna').decode('ascii')
            ip = await public_ip(host)
            address = f'[{ip}]' if ':' in ip else ip
            target = url.replace(parsed.netloc, address, 1)
            async with client.stream('GET', target, headers={'Host': host, 'User-Agent': 'ScoutHook/1.0'}, extensions={'sni_hostname': host}) as response:
                if response.is_redirect:
                    location = response.headers.get('location')
                    if not location:
                        raise ValueError('Redirect without location')
                    url = urljoin(url, location)
                    continue
                response.raise_for_status()
                if 'text/html' not in response.headers.get('content-type', '').lower():
                    return ''
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        raise ValueError('Page exceeds size limit')
            soup = BeautifulSoup(bytes(body), 'html.parser')
            for tag in soup(['script', 'style', 'nav', 'footer', 'svg']):
                tag.decompose()
            return ' '.join(soup.stripped_strings)[:4000]
        raise ValueError('Too many redirects')
    except Exception as exc:
        log.warning('scrape_failed', extra={'error_type': type(exc).__name__})
        return ''

async def search_snippets(client: httpx.AsyncClient, domain: str, key: str) -> str:
    if not key:
        return ''
    try:
        response = await client.post('https://api.tavily.com/search', json={'api_key': key, 'query': f'site:{domain}', 'max_results': 5, 'search_depth': 'basic'})
        response.raise_for_status()
        return ' '.join(str(x.get('content', '')) for x in response.json().get('results', []))[:4000]
    except Exception as exc:
        log.warning('search_failed', extra={'error_type': type(exc).__name__})
        return ''

async def scrape(domain: str, search_key: str) -> str:
    async with httpx.AsyncClient(timeout=4.0, trust_env=False, follow_redirects=False) as client:
        async with asyncio.timeout(4):
            home, pricing = await asyncio.gather(fetch_page(client, f'https://{domain}'), fetch_page(client, f'https://{domain}/pricing'))
            text = f'Homepage: {home}\nPricing: {pricing}'
            if len(home) < 200 or len(pricing) < 200:
                text += '\nSearch snippets: ' + await search_snippets(client, domain, search_key)
            return text if home or pricing or len(text) > 50 else ''
