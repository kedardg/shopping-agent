# Web Scraping Best Practices (2025-2026): httpx, Playwright, and Resilient Architecture

Research compiled March 2026. Focused on Python async patterns for scraping Amazon, Walmart, Target, Newegg and similar retailer sites.

---

## Table of Contents

1. [Anti-Detection for Playwright](#1-anti-detection-for-playwright)
2. [httpx Async Client Management](#2-httpx-async-client-management)
3. [Rate Limiting Patterns](#3-rate-limiting-patterns)
4. [Resilient Scraping Architecture](#4-resilient-scraping-architecture)
5. [RSS Feed Parsing](#5-rss-feed-parsing)

---

## 1. Anti-Detection for Playwright

### Landscape Overview (2025-2026)

The anti-detection ecosystem has evolved significantly. Here is the current hierarchy of tools from least to most effective:

| Tool | Approach | Effectiveness | Status |
|------|----------|---------------|--------|
| `playwright-stealth` | JS injection patches | Low-Medium | Maintained but limited |
| `patchright` | Patched Playwright (CDP leak fixes) | Medium-High | Active, drop-in replacement |
| `rebrowser-patches` | Patch collection for Playwright/Puppeteer | Medium | Active |
| `CloakBrowser` | Source-level Chromium patches (C++) | High | Active, replaces Camoufox |
| `camoufox` | Firefox-based anti-detect | High | **Unmaintained since March 2025** |

### Tier 1: playwright-stealth (Baseline)

The minimum viable approach. Apply this even if you use other tools.

```python
# pip install playwright-stealth
from playwright.async_api import async_playwright
from playwright_stealth import stealth_async

async def scrape_with_stealth(url: str) -> str:
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-features=IsolateOrigins,site-per-process",
                "--no-sandbox",
            ],
        )
        context = await browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            locale="en-US",
            timezone_id="America/New_York",
        )

        page = await context.new_page()
        await stealth_async(page)

        # Additional manual patches beyond what stealth provides
        await context.add_init_script("""
            // Override webdriver property
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
            // Fix chrome.runtime to look like a real browser
            window.chrome = {
                runtime: {},
                loadTimes: function() {},
                csi: function() {},
                app: {}
            };
            // Override permissions query
            const originalQuery = window.navigator.permissions.query;
            window.navigator.permissions.query = (parameters) =>
                parameters.name === 'notifications'
                    ? Promise.resolve({ state: Notification.permission })
                    : originalQuery(parameters);
        """)

        await page.goto(url, wait_until="domcontentloaded")
        content = await page.content()
        await browser.close()
        return content
```

### Tier 2: Patchright (Recommended for Most Use Cases)

Patchright is a drop-in Playwright replacement that fixes critical CDP leaks. This is currently the best balance of ease-of-use and effectiveness.

```python
# pip install patchright
from patchright.async_api import async_playwright

async def scrape_with_patchright(url: str) -> str:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            locale="en-US",
            timezone_id="America/New_York",
        )
        page = await context.new_page()

        # Patchright already handles:
        #  - navigator.webdriver = False (not undefined, actually False)
        #  - HeadlessChrome UA flag removed
        #  - Runtime.enable CDP leak patched (uses isolated ExecutionContexts)
        #  - Closed Shadow DOM access works with normal locators
        #  - Pop-up blocking deactivated

        await page.goto(url, wait_until="domcontentloaded")
        content = await page.content()
        await browser.close()
        return content
```

### Tier 3: CloakBrowser (Maximum Stealth)

For sites with aggressive anti-bot (Amazon, Walmart with PerimeterX/HUMAN):

```python
# pip install cloakbrowser
from cloakbrowser import launch

# CloakBrowser patches Chromium at the C++ source level:
#  - Canvas fingerprint
#  - WebGL renderer
#  - Audio fingerprint
#  - Font enumeration
#  - Hardware concurrency
#  - Client rects
#  - GPU vendor/renderer
#  - Screen properties
#  - All automation signals
# Scores 0.9 on reCAPTCHA v3, passes Cloudflare Turnstile.

browser = launch(
    proxy={"server": "http://proxy:8080"},
    headed=False,
    extra_args=["--disable-gpu"],
    timezone="America/New_York",
    locale="en-US",
)
page = browser.new_page()
page.goto("https://www.amazon.com/dp/B0EXAMPLE")
# ... extract data ...
browser.close()
```

### User-Agent Rotation Strategy

```python
import random
from dataclasses import dataclass

@dataclass
class BrowserProfile:
    user_agent: str
    viewport_width: int
    viewport_height: int
    platform: str
    timezone: str

# Maintain a pool of realistic, CURRENT browser profiles.
# Update these quarterly -- stale UAs are a detection signal.
BROWSER_PROFILES: list[BrowserProfile] = [
    BrowserProfile(
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        viewport_width=1920,
        viewport_height=1080,
        platform="Win32",
        timezone="America/New_York",
    ),
    BrowserProfile(
        user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        viewport_width=1440,
        viewport_height=900,
        platform="MacIntel",
        timezone="America/Los_Angeles",
    ),
    BrowserProfile(
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:134.0) "
            "Gecko/20100101 Firefox/134.0"
        ),
        viewport_width=1366,
        viewport_height=768,
        platform="Win32",
        timezone="America/Chicago",
    ),
]

def get_random_profile() -> BrowserProfile:
    return random.choice(BROWSER_PROFILES)
```

### Human-Like Behavior Simulation

```python
import asyncio
import random

async def human_like_navigation(page, url: str):
    """Navigate with realistic human timing and behavior."""
    await page.goto(url, wait_until="domcontentloaded")

    # Random initial pause (humans don't act instantly)
    await asyncio.sleep(random.uniform(1.5, 3.5))

    # Simulate scrolling behavior
    scroll_amount = random.randint(300, 700)
    await page.mouse.wheel(0, scroll_amount)
    await asyncio.sleep(random.uniform(0.5, 1.5))

    # Simulate mouse movement (not a straight line)
    for _ in range(random.randint(2, 5)):
        x = random.randint(100, 1200)
        y = random.randint(100, 700)
        await page.mouse.move(x, y)
        await asyncio.sleep(random.uniform(0.1, 0.4))
```

### Site-Specific Notes

- **Amazon**: Uses its own anti-bot (not Cloudflare). Aggressive fingerprinting. Patchright or CloakBrowser recommended. Rotate residential proxies. Respect robots.txt delays.
- **Walmart**: Uses PerimeterX (now HUMAN). Very aggressive. CloakBrowser + residential proxies strongly recommended. JavaScript challenge pages are common.
- **Target**: Uses Akamai Bot Manager. Medium difficulty. Patchright usually sufficient with good proxies.
- **Newegg**: Uses Cloudflare. Patchright handles Turnstile challenges well. Easier than Amazon/Walmart.

---

## 2. httpx Async Client Management

### Connection Pooling

```python
import httpx

# CRITICAL: Reuse a single AsyncClient instance.
# Creating a new client per request wastes connections and is slower.

# Configure pool limits explicitly
limits = httpx.Limits(
    max_connections=100,        # Total connections across all hosts
    max_keepalive_connections=20,  # Idle connections to keep alive
    keepalive_expiry=30.0,      # Seconds before idle connections expire
)

# For scraping, you often want per-host limits too.
# httpx doesn't have per-host limits natively, but you can
# manage this with per-domain semaphores (see Rate Limiting section).

async def create_client() -> httpx.AsyncClient:
    """Create a properly configured async client."""
    return httpx.AsyncClient(
        limits=limits,
        timeout=httpx.Timeout(
            connect=5.0,    # Time to establish connection
            read=15.0,      # Time to receive response
            write=5.0,      # Time to send request
            pool=10.0,      # Time to wait for available connection from pool
        ),
        follow_redirects=True,
        http2=True,  # Enable HTTP/2 for better multiplexing
        headers={
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate, br",
        },
    )
```

### Client Lifecycle Management

```python
from contextlib import asynccontextmanager

class ScraperClient:
    """Manages httpx client lifecycle with proper cleanup."""

    def __init__(self):
        self._client: httpx.AsyncClient | None = None

    async def start(self):
        self._client = await create_client()

    async def stop(self):
        if self._client:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("Client not started. Call start() first.")
        return self._client

    @asynccontextmanager
    async def lifespan(self):
        """Use as: async with scraper_client.lifespan(): ..."""
        await self.start()
        try:
            yield self
        finally:
            await self.stop()
```

### Retry Strategy: tenacity vs stamina vs httpx Built-In

#### Option A: httpx Built-In Retries (Connection Errors Only)

```python
import httpx

# httpx retries are ONLY for connection-level failures.
# They do NOT retry on HTTP 500, 429, etc.
transport = httpx.AsyncHTTPTransport(retries=3)
client = httpx.AsyncClient(transport=transport)
```

#### Option B: tenacity (Full Control, Battle-Tested)

```python
import httpx
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential_jitter,
    retry_if_exception_type,
    retry_if_result,
    before_sleep_log,
)
import logging

logger = logging.getLogger(__name__)

def is_retriable_status(response: httpx.Response) -> bool:
    """Retry on 429 (rate limited), 500, 502, 503, 504."""
    return response.status_code in {429, 500, 502, 503, 504}

@retry(
    stop=stop_after_attempt(4),
    wait=wait_exponential_jitter(initial=1, max=30, jitter=5),
    retry=(
        retry_if_exception_type((httpx.ConnectError, httpx.ReadTimeout, httpx.PoolTimeout))
        | retry_if_result(is_retriable_status)
    ),
    before_sleep=before_sleep_log(logger, logging.WARNING),
)
async def fetch_with_retry(client: httpx.AsyncClient, url: str) -> httpx.Response:
    response = await client.get(url)
    return response
```

#### Option C: stamina (Production-Grade, Best Observability)

```python
import httpx
import stamina

# stamina wraps tenacity but adds:
#  - Automatic Prometheus metrics (stamina_retries_total counter)
#  - Automatic structlog / stdlib logging
#  - Simpler API
#  - Type hints preserved

@stamina.retry(
    on=(httpx.ConnectError, httpx.ReadTimeout, httpx.PoolTimeout),
    attempts=4,
    timeout=60.0,  # Total timeout across all attempts
)
async def fetch_with_stamina(client: httpx.AsyncClient, url: str) -> httpx.Response:
    response = await client.get(url)
    response.raise_for_status()
    return response

# Or use the context manager for inline retries:
async def fetch_inline(client: httpx.AsyncClient, url: str) -> httpx.Response:
    for attempt in stamina.retry_context(
        on=(httpx.HTTPStatusError, httpx.ConnectError),
        attempts=3,
    ):
        with attempt:
            response = await client.get(url)
            response.raise_for_status()
    return response
```

#### Recommendation

| Library | Use When |
|---------|----------|
| httpx built-in | Only need connect-level retries |
| **stamina** | **Production scraper with observability (recommended)** |
| tenacity | Need fine-grained control (custom retry predicates, callbacks) |

### Custom Transport with Retry + Rate Limiting

```python
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential_jitter

class RetryTransport(httpx.AsyncBaseTransport):
    """Custom transport that adds retry logic around the default transport."""

    def __init__(
        self,
        wrapped: httpx.AsyncBaseTransport,
        max_attempts: int = 3,
    ):
        self._wrapped = wrapped
        self._max_attempts = max_attempts

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential_jitter(initial=1, max=15),
    )
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self._wrapped.handle_async_request(request)
        if response.status_code in {429, 500, 502, 503, 504}:
            raise httpx.HTTPStatusError(
                f"Retriable status {response.status_code}",
                request=request,
                response=response,
            )
        return response
```

---

## 3. Rate Limiting Patterns

### Approach 1: Per-Domain Semaphores (Simple, No Dependencies)

```python
import asyncio
from collections import defaultdict
from urllib.parse import urlparse

class PerDomainSemaphore:
    """Limit concurrent requests per domain using asyncio.Semaphore."""

    def __init__(self, default_limit: int = 3, domain_limits: dict[str, int] | None = None):
        self._default_limit = default_limit
        self._domain_limits = domain_limits or {}
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._lock = asyncio.Lock()

    async def _get_semaphore(self, domain: str) -> asyncio.Semaphore:
        async with self._lock:
            if domain not in self._semaphores:
                limit = self._domain_limits.get(domain, self._default_limit)
                self._semaphores[domain] = asyncio.Semaphore(limit)
            return self._semaphores[domain]

    async def acquire(self, url: str):
        domain = urlparse(url).netloc
        sem = await self._get_semaphore(domain)
        await sem.acquire()

    def release(self, url: str):
        domain = urlparse(url).netloc
        if domain in self._semaphores:
            self._semaphores[domain].release()

    async def __call__(self, url: str):
        """Use as: async with rate_limiter(url): ..."""
        return _SemaphoreContext(self, url)


class _SemaphoreContext:
    def __init__(self, limiter: PerDomainSemaphore, url: str):
        self._limiter = limiter
        self._url = url

    async def __aenter__(self):
        await self._limiter.acquire(self._url)
        return self

    async def __aexit__(self, *exc):
        self._limiter.release(self._url)


# Usage
limiter = PerDomainSemaphore(
    default_limit=2,
    domain_limits={
        "www.amazon.com": 1,      # Very conservative
        "www.walmart.com": 1,
        "www.target.com": 2,
        "www.newegg.com": 3,
    },
)

async def fetch_throttled(client: httpx.AsyncClient, url: str) -> httpx.Response:
    ctx = await limiter(url)
    async with ctx:
        await asyncio.sleep(random.uniform(1.0, 3.0))  # Polite delay
        return await client.get(url)
```

**Limitation**: Semaphores limit *concurrency*, not *rate*. You get "at most N concurrent requests" but not "at most N requests per second."

### Approach 2: aiolimiter (True Rate Limiting)

```python
# pip install aiolimiter
from aiolimiter import AsyncLimiter
from collections import defaultdict

class PerDomainRateLimiter:
    """True rate limiting (requests/second) per domain using aiolimiter."""

    def __init__(self, default_rate: float = 2.0, domain_rates: dict[str, float] | None = None):
        """
        Args:
            default_rate: Requests per second (default for unknown domains)
            domain_rates: Per-domain rates, e.g. {"www.amazon.com": 0.5}
        """
        self._default_rate = default_rate
        self._domain_rates = domain_rates or {}
        self._limiters: dict[str, AsyncLimiter] = {}

    def _get_limiter(self, domain: str) -> AsyncLimiter:
        if domain not in self._limiters:
            rate = self._domain_rates.get(domain, self._default_rate)
            # AsyncLimiter(max_rate, time_period)
            # e.g., AsyncLimiter(1, 2) = 1 request every 2 seconds = 0.5 req/s
            if rate < 1:
                self._limiters[domain] = AsyncLimiter(1, 1.0 / rate)
            else:
                self._limiters[domain] = AsyncLimiter(rate, 1.0)
        return self._limiters[domain]

    async def acquire(self, url: str):
        domain = urlparse(url).netloc
        limiter = self._get_limiter(domain)
        await limiter.acquire()


# Usage
rate_limiter = PerDomainRateLimiter(
    default_rate=2.0,          # 2 req/s default
    domain_rates={
        "www.amazon.com": 0.33,   # 1 request every 3 seconds
        "www.walmart.com": 0.5,   # 1 request every 2 seconds
        "www.target.com": 1.0,    # 1 req/s
        "www.newegg.com": 2.0,    # 2 req/s
    },
)

async def fetch_rate_limited(client: httpx.AsyncClient, url: str) -> httpx.Response:
    await rate_limiter.acquire(url)
    return await client.get(url)
```

### Approach 3: httpx-limiter (Transport-Level Integration)

```python
# pip install httpx-limiter
import httpx
from httpx_limiter import (
    AbstractRateLimiterRepository,
    AsyncMultiRateLimitedTransport,
    Rate,
)
from httpx_limiter.aiolimiter import AiolimiterAsyncLimiter

class RetailerRateLimiterRepository(AbstractRateLimiterRepository):
    """Per-domain rate limits integrated directly into httpx transport."""

    DOMAIN_RATES = {
        "www.amazon.com": 0.33,
        "www.walmart.com": 0.5,
        "www.target.com": 1.0,
        "www.newegg.com": 2.0,
    }
    DEFAULT_RATE = 1.0

    def get_identifier(self, request: httpx.Request) -> str:
        return request.url.host

    def create(self, request: httpx.Request) -> AiolimiterAsyncLimiter:
        rate = self.DOMAIN_RATES.get(request.url.host, self.DEFAULT_RATE)
        return AiolimiterAsyncLimiter.create(Rate.create(magnitude=rate))

# Now rate limiting is transparent -- just use the client normally
client = httpx.AsyncClient(
    transport=AsyncMultiRateLimitedTransport.create(
        repository=RetailerRateLimiterRepository(),
    ),
)
# Every request is automatically rate-limited per domain
response = await client.get("https://www.amazon.com/dp/B0EXAMPLE")
```

### Comparison

| Approach | Controls | Dependencies | Complexity |
|----------|----------|--------------|------------|
| `asyncio.Semaphore` | Concurrency only | None | Low |
| `aiolimiter` | True rate (req/s), leaky bucket | `aiolimiter` | Medium |
| **`httpx-limiter`** | **Transport-level, transparent** | **`httpx-limiter`** | **Low (recommended)** |
| `pyrate-limiter` | Multi-algorithm (fixed window, sliding, bucket) | `pyrate-limiter` | Medium |

### Combined Pattern: Rate Limit + Concurrency Limit

In practice you want both: rate limiting AND concurrency limiting.

```python
import asyncio
from aiolimiter import AsyncLimiter

class CombinedLimiter:
    """Both rate limit (req/s) and concurrency limit per domain."""

    def __init__(self, rate: float, max_concurrent: int):
        self.rate_limiter = AsyncLimiter(rate, 1.0)
        self.semaphore = asyncio.Semaphore(max_concurrent)

    async def __aenter__(self):
        await self.semaphore.acquire()
        await self.rate_limiter.acquire()
        return self

    async def __aexit__(self, *exc):
        self.semaphore.release()


# Per-domain combined limiters
domain_limiters: dict[str, CombinedLimiter] = {
    "www.amazon.com": CombinedLimiter(rate=0.33, max_concurrent=1),
    "www.walmart.com": CombinedLimiter(rate=0.5, max_concurrent=2),
}

async def fetch(client: httpx.AsyncClient, url: str):
    domain = urlparse(url).netloc
    limiter = domain_limiters.get(domain, CombinedLimiter(rate=2.0, max_concurrent=5))
    async with limiter:
        return await client.get(url)
```

---

## 4. Resilient Scraping Architecture

### Circuit Breaker Pattern

Use `aiobreaker` for native asyncio support (pybreaker uses Tornado).

```python
# pip install aiobreaker
from aiobreaker import CircuitBreaker, CircuitBreakerError
import httpx

# One breaker per domain / integration point
amazon_breaker = CircuitBreaker(
    fail_max=5,         # Open after 5 consecutive failures
    reset_timeout=60,   # Try again after 60 seconds (half-open state)
    exclude=[           # Don't count these as failures
        httpx.TimeoutException,  # Timeouts are expected, handle separately
    ],
)

walmart_breaker = CircuitBreaker(fail_max=3, reset_timeout=120)

class DomainCircuitBreakers:
    """Manage circuit breakers per domain."""

    def __init__(self):
        self._breakers: dict[str, CircuitBreaker] = {}

    def get(self, domain: str) -> CircuitBreaker:
        if domain not in self._breakers:
            self._breakers[domain] = CircuitBreaker(
                fail_max=5,
                reset_timeout=60,
                name=f"breaker-{domain}",
            )
        return self._breakers[domain]

    def status(self) -> dict[str, str]:
        """Get status of all breakers for health checks."""
        return {
            domain: breaker.current_state
            for domain, breaker in self._breakers.items()
        }


breakers = DomainCircuitBreakers()

async def fetch_with_breaker(client: httpx.AsyncClient, url: str) -> httpx.Response | None:
    domain = urlparse(url).netloc
    breaker = breakers.get(domain)
    try:
        # aiobreaker works as a decorator or context manager
        @breaker
        async def _fetch():
            response = await client.get(url)
            response.raise_for_status()
            return response
        return await _fetch()
    except CircuitBreakerError:
        # Circuit is open -- domain is unhealthy, skip for now
        logger.warning(f"Circuit breaker OPEN for {domain}, skipping request")
        return None
```

### Complete Resilient Scraper Architecture

```python
import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from urllib.parse import urlparse

import httpx
import stamina
from aiobreaker import CircuitBreaker, CircuitBreakerError
from aiolimiter import AsyncLimiter

logger = logging.getLogger(__name__)


class DomainHealth(Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


@dataclass
class DomainMetrics:
    """Track per-domain scraping health metrics."""
    domain: str
    total_requests: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    total_latency_ms: float = 0.0
    last_success: float = 0.0
    last_failure: float = 0.0
    consecutive_failures: int = 0
    status_code_counts: dict[int, int] = field(default_factory=dict)

    @property
    def success_rate(self) -> float:
        if self.total_requests == 0:
            return 1.0
        return self.successful_requests / self.total_requests

    @property
    def avg_latency_ms(self) -> float:
        if self.successful_requests == 0:
            return 0.0
        return self.total_latency_ms / self.successful_requests

    @property
    def health(self) -> DomainHealth:
        if self.consecutive_failures >= 5:
            return DomainHealth.UNHEALTHY
        if self.success_rate < 0.8:
            return DomainHealth.DEGRADED
        return DomainHealth.HEALTHY

    def record_success(self, latency_ms: float, status_code: int):
        self.total_requests += 1
        self.successful_requests += 1
        self.total_latency_ms += latency_ms
        self.last_success = time.time()
        self.consecutive_failures = 0
        self.status_code_counts[status_code] = self.status_code_counts.get(status_code, 0) + 1

    def record_failure(self, status_code: int | None = None):
        self.total_requests += 1
        self.failed_requests += 1
        self.last_failure = time.time()
        self.consecutive_failures += 1
        if status_code:
            self.status_code_counts[status_code] = self.status_code_counts.get(status_code, 0) + 1


class ResilientScraper:
    """Production-grade scraper with rate limiting, circuit breakers, retries, and health monitoring."""

    def __init__(
        self,
        domain_configs: dict[str, dict] | None = None,
    ):
        self._client: httpx.AsyncClient | None = None
        self._domain_configs = domain_configs or {}
        self._rate_limiters: dict[str, AsyncLimiter] = {}
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._breakers: dict[str, CircuitBreaker] = {}
        self._metrics: dict[str, DomainMetrics] = {}

    async def start(self):
        self._client = httpx.AsyncClient(
            limits=httpx.Limits(
                max_connections=50,
                max_keepalive_connections=10,
                keepalive_expiry=30,
            ),
            timeout=httpx.Timeout(connect=5.0, read=15.0, write=5.0, pool=10.0),
            follow_redirects=True,
            http2=True,
        )

    async def stop(self):
        if self._client:
            await self._client.aclose()

    def _get_config(self, domain: str) -> dict:
        return self._domain_configs.get(domain, {
            "rate": 1.0,
            "max_concurrent": 3,
            "breaker_fail_max": 5,
            "breaker_reset_timeout": 60,
        })

    def _get_rate_limiter(self, domain: str) -> AsyncLimiter:
        if domain not in self._rate_limiters:
            config = self._get_config(domain)
            rate = config.get("rate", 1.0)
            self._rate_limiters[domain] = AsyncLimiter(max(rate, 0.1), 1.0)
        return self._rate_limiters[domain]

    def _get_semaphore(self, domain: str) -> asyncio.Semaphore:
        if domain not in self._semaphores:
            config = self._get_config(domain)
            self._semaphores[domain] = asyncio.Semaphore(config.get("max_concurrent", 3))
        return self._semaphores[domain]

    def _get_breaker(self, domain: str) -> CircuitBreaker:
        if domain not in self._breakers:
            config = self._get_config(domain)
            self._breakers[domain] = CircuitBreaker(
                fail_max=config.get("breaker_fail_max", 5),
                reset_timeout=config.get("breaker_reset_timeout", 60),
                name=f"scraper-{domain}",
            )
        return self._breakers[domain]

    def _get_metrics(self, domain: str) -> DomainMetrics:
        if domain not in self._metrics:
            self._metrics[domain] = DomainMetrics(domain=domain)
        return self._metrics[domain]

    async def fetch(self, url: str, headers: dict | None = None) -> httpx.Response | None:
        """Fetch URL with full resilience stack: rate limit -> semaphore -> circuit breaker -> retry."""
        domain = urlparse(url).netloc
        metrics = self._get_metrics(domain)
        breaker = self._get_breaker(domain)

        # 1. Check circuit breaker state first (fail fast)
        if breaker.current_state == "open":
            logger.warning(f"Circuit OPEN for {domain}, skipping {url}")
            return None

        # 2. Rate limit
        rate_limiter = self._get_rate_limiter(domain)
        await rate_limiter.acquire()

        # 3. Concurrency limit
        semaphore = self._get_semaphore(domain)
        async with semaphore:
            # 4. Fetch with retry + circuit breaker
            start_time = time.monotonic()
            try:
                response = await self._fetch_with_retry(url, headers, breaker)
                latency = (time.monotonic() - start_time) * 1000
                metrics.record_success(latency, response.status_code)
                return response
            except CircuitBreakerError:
                logger.warning(f"Circuit breaker tripped for {domain}")
                metrics.record_failure()
                return None
            except Exception as e:
                metrics.record_failure()
                logger.error(f"Fetch failed for {url}: {e}")
                return None

    async def _fetch_with_retry(
        self,
        url: str,
        headers: dict | None,
        breaker: CircuitBreaker,
    ) -> httpx.Response:
        """Inner fetch with retries, wrapped by circuit breaker."""

        @breaker
        @stamina.retry(
            on=(httpx.ConnectError, httpx.ReadTimeout, httpx.PoolTimeout),
            attempts=3,
            timeout=45.0,
        )
        async def _inner():
            response = await self._client.get(url, headers=headers or {})
            if response.status_code in {429, 500, 502, 503, 504}:
                raise httpx.HTTPStatusError(
                    f"Retriable status {response.status_code}",
                    request=response.request,
                    response=response,
                )
            return response

        return await _inner()

    def health_report(self) -> dict:
        """Generate health report for all monitored domains."""
        report = {}
        for domain, metrics in self._metrics.items():
            breaker = self._get_breaker(domain)
            report[domain] = {
                "health": metrics.health.value,
                "circuit_breaker_state": breaker.current_state,
                "success_rate": f"{metrics.success_rate:.1%}",
                "avg_latency_ms": f"{metrics.avg_latency_ms:.0f}",
                "total_requests": metrics.total_requests,
                "consecutive_failures": metrics.consecutive_failures,
                "status_codes": metrics.status_code_counts,
            }
        return report


# Usage
scraper = ResilientScraper(
    domain_configs={
        "www.amazon.com": {
            "rate": 0.33,           # 1 req per 3 seconds
            "max_concurrent": 1,
            "breaker_fail_max": 3,
            "breaker_reset_timeout": 120,
        },
        "www.walmart.com": {
            "rate": 0.5,
            "max_concurrent": 2,
            "breaker_fail_max": 5,
            "breaker_reset_timeout": 60,
        },
        "www.newegg.com": {
            "rate": 2.0,
            "max_concurrent": 5,
            "breaker_fail_max": 10,
            "breaker_reset_timeout": 30,
        },
    },
)
```

### Monitoring with Prometheus Metrics

```python
# pip install prometheus-client
from prometheus_client import Counter, Histogram, Gauge, start_http_server

# Define metrics
SCRAPE_REQUESTS = Counter(
    "scraper_requests_total",
    "Total scrape requests",
    ["domain", "status"],
)
SCRAPE_LATENCY = Histogram(
    "scraper_request_duration_seconds",
    "Scrape request latency",
    ["domain"],
    buckets=[0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0],
)
CIRCUIT_BREAKER_STATE = Gauge(
    "scraper_circuit_breaker_state",
    "Circuit breaker state (0=closed, 1=half-open, 2=open)",
    ["domain"],
)
SCRAPE_QUEUE_SIZE = Gauge(
    "scraper_queue_size",
    "Number of URLs waiting to be scraped",
    ["domain"],
)

# Instrument the scraper
async def instrumented_fetch(scraper: ResilientScraper, url: str) -> httpx.Response | None:
    domain = urlparse(url).netloc
    with SCRAPE_LATENCY.labels(domain=domain).time():
        response = await scraper.fetch(url)
    if response:
        SCRAPE_REQUESTS.labels(domain=domain, status=str(response.status_code)).inc()
    else:
        SCRAPE_REQUESTS.labels(domain=domain, status="failed").inc()

    # Update circuit breaker gauges
    state_map = {"closed": 0, "half-open": 1, "open": 2}
    for d, info in scraper.health_report().items():
        CIRCUIT_BREAKER_STATE.labels(domain=d).set(
            state_map.get(info["circuit_breaker_state"], -1)
        )
    return response

# Start metrics server on port 9090
# start_http_server(9090)
```

### Structured Logging

```python
# pip install structlog
import structlog

structlog.configure(
    processors=[
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.dev.ConsoleRenderer(),  # Use JSONRenderer in production
    ],
)
log = structlog.get_logger()

async def fetch_with_logging(scraper: ResilientScraper, url: str):
    domain = urlparse(url).netloc
    log_ctx = log.bind(url=url, domain=domain)

    log_ctx.info("scrape.start")
    response = await scraper.fetch(url)

    if response is None:
        log_ctx.warning("scrape.failed", reason="circuit_breaker_or_error")
    elif response.status_code == 200:
        log_ctx.info("scrape.success", status=200, size=len(response.content))
    else:
        log_ctx.warning("scrape.unexpected_status", status=response.status_code)

    return response
```

---

## 5. RSS Feed Parsing

### feedparser Gotchas and Best Practices

#### Gotcha 1: The Bozo Bit (Malformed Feeds)

```python
import feedparser

def parse_feed_safely(feed_content: str | bytes, url: str = "") -> feedparser.FeedParserDict | None:
    """Parse a feed with proper bozo handling."""
    d = feedparser.parse(feed_content)

    if d.bozo:
        exception = d.bozo_exception

        # These are safe to ignore -- feed parsed successfully despite issues
        safe_exceptions = (
            feedparser.CharacterEncodingOverride,  # Encoding mismatch (recovered)
            feedparser.NonXMLContentType,           # Wrong Content-Type but valid XML
        )

        if isinstance(exception, safe_exceptions):
            # Feed parsed OK, just had minor issues
            pass
        else:
            # Genuine parse failure
            logger.warning(
                f"Feed parse error for {url}: {type(exception).__name__}: {exception}"
            )
            # Still return the result -- feedparser often recovers partial data
            if not d.entries:
                return None  # Truly broken, no data recovered

    return d
```

#### Gotcha 2: Encoding Issues

```python
import httpx

async def fetch_and_parse_feed(client: httpx.AsyncClient, url: str) -> feedparser.FeedParserDict | None:
    """Fetch feed with proper encoding handling.

    KEY INSIGHT: Let feedparser handle encoding detection.
    Pass raw bytes, NOT decoded text. feedparser's encoding detection
    is more sophisticated than httpx's charset guessing.
    """
    response = await client.get(url)
    response.raise_for_status()

    # Pass raw bytes -- feedparser examines XML declaration,
    # HTTP Content-Type, BOM, and heuristics for encoding.
    return parse_feed_safely(response.content, url)


async def fetch_feed_with_etag(
    client: httpx.AsyncClient,
    url: str,
    etag: str | None = None,
    last_modified: str | None = None,
) -> tuple[feedparser.FeedParserDict | None, str | None, str | None]:
    """Fetch feed with conditional GET (ETag/Last-Modified).

    This is CRITICAL for polling efficiency. If the feed hasn't changed,
    the server returns 304 Not Modified and we skip parsing entirely.
    """
    headers = {}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified

    response = await client.get(url, headers=headers)

    if response.status_code == 304:
        return None, etag, last_modified  # No changes

    response.raise_for_status()

    new_etag = response.headers.get("ETag")
    new_last_modified = response.headers.get("Last-Modified")
    feed = parse_feed_safely(response.content, url)
    return feed, new_etag, new_last_modified
```

#### Gotcha 3: Memory with Large Feeds

```python
import sys

def parse_feed_with_size_guard(
    content: bytes,
    max_size_mb: float = 10.0,
    max_entries: int = 1000,
) -> feedparser.FeedParserDict | None:
    """Guard against memory issues with large feeds.

    feedparser loads the entire feed into memory and creates Python objects
    for every entry. A feed with 50,000 entries can consume hundreds of MB.
    """
    size_mb = len(content) / (1024 * 1024)
    if size_mb > max_size_mb:
        logger.warning(f"Feed too large ({size_mb:.1f}MB), skipping")
        return None

    feed = feedparser.parse(content)

    # Truncate if too many entries (they are sorted newest-first usually)
    if len(feed.entries) > max_entries:
        logger.info(f"Truncating feed from {len(feed.entries)} to {max_entries} entries")
        feed.entries = feed.entries[:max_entries]

    return feed
```

#### Gotcha 4: feedparser.parse() with URLs is Blocking

```python
# BAD: feedparser.parse(url) uses urllib internally -- BLOCKING in async code
# feed = feedparser.parse("https://example.com/feed.xml")

# GOOD: Fetch async with httpx, parse the bytes
async def correct_async_feed_parse(client: httpx.AsyncClient, url: str):
    response = await client.get(url)
    return feedparser.parse(response.content)
```

### fastfeedparser: High-Performance Alternative

```python
# pip install fastfeedparser
# ~25x faster than feedparser, drop-in API compatible
# Powers Kagi Small Web (thousands of feeds at scale)

import fastfeedparser

def parse_fast(content: bytes) -> dict:
    """Use fastfeedparser for high-throughput feed processing.

    Key differences from feedparser:
    - ~25x faster (5x-50x depending on feed)
    - Does NOT attempt character encoding repair by default
      (which is where feedparser spends most of its time)
    - API is similar but not 100% identical
    """
    result = fastfeedparser.parse(content)
    return result
```

### Efficient Feed Polling Architecture

```python
import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime

import httpx

@dataclass
class FeedState:
    url: str
    etag: str | None = None
    last_modified: str | None = None
    last_polled: float = 0.0
    poll_interval: float = 300.0  # 5 minutes default
    consecutive_errors: int = 0
    last_entry_id: str | None = None

    @property
    def next_poll_time(self) -> float:
        # Exponential backoff on errors (cap at 1 hour)
        if self.consecutive_errors > 0:
            backoff = min(self.poll_interval * (2 ** self.consecutive_errors), 3600.0)
            return self.last_polled + backoff
        return self.last_polled + self.poll_interval

    @property
    def is_due(self) -> bool:
        return time.time() >= self.next_poll_time


class FeedPoller:
    """Efficiently poll many RSS feeds with adaptive intervals."""

    def __init__(
        self,
        feeds: list[FeedState],
        max_concurrent: int = 10,
        on_new_entries=None,  # Callback: async def handler(feed_url, entries)
    ):
        self._feeds = {f.url: f for f in feeds}
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._on_new_entries = on_new_entries
        self._client: httpx.AsyncClient | None = None
        self._running = False

    async def start(self):
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=30.0, write=5.0, pool=10.0),
            follow_redirects=True,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        self._running = True
        await self._poll_loop()

    async def stop(self):
        self._running = False
        if self._client:
            await self._client.aclose()

    async def _poll_loop(self):
        while self._running:
            due_feeds = [f for f in self._feeds.values() if f.is_due]

            if due_feeds:
                tasks = [self._poll_feed(feed) for feed in due_feeds]
                await asyncio.gather(*tasks, return_exceptions=True)

            # Sleep until next feed is due, or 10 seconds max
            if self._feeds:
                next_due = min(f.next_poll_time for f in self._feeds.values())
                sleep_time = max(0.1, min(next_due - time.time(), 10.0))
            else:
                sleep_time = 10.0
            await asyncio.sleep(sleep_time)

    async def _poll_feed(self, feed: FeedState):
        async with self._semaphore:
            try:
                result, etag, last_modified = await fetch_feed_with_etag(
                    self._client, feed.url, feed.etag, feed.last_modified
                )
                feed.last_polled = time.time()

                if result is None:
                    # 304 Not Modified -- no new content
                    feed.consecutive_errors = 0
                    return

                feed.etag = etag
                feed.last_modified = last_modified
                feed.consecutive_errors = 0

                # Find new entries since last poll
                new_entries = self._filter_new_entries(feed, result.entries)
                if new_entries and self._on_new_entries:
                    await self._on_new_entries(feed.url, new_entries)

                # Update last seen entry
                if result.entries:
                    feed.last_entry_id = result.entries[0].get("id") or result.entries[0].get("link")

            except Exception as e:
                feed.last_polled = time.time()
                feed.consecutive_errors += 1
                logger.error(f"Feed poll error for {feed.url}: {e} (failures: {feed.consecutive_errors})")

    def _filter_new_entries(self, feed: FeedState, entries: list) -> list:
        """Return only entries we haven't seen before."""
        if feed.last_entry_id is None:
            return entries  # First poll, return all

        new = []
        for entry in entries:
            entry_id = entry.get("id") or entry.get("link")
            if entry_id == feed.last_entry_id:
                break  # Reached entries we've already seen
            new.append(entry)
        return new


# Usage
async def handle_new_entries(feed_url: str, entries: list):
    for entry in entries:
        print(f"NEW: [{feed_url}] {entry.get('title')}")

feeds = [
    FeedState(url="https://example.com/feed.xml", poll_interval=300),
    FeedState(url="https://blog.example.com/rss", poll_interval=600),
    # Add hundreds of feeds...
]

poller = FeedPoller(feeds, max_concurrent=10, on_new_entries=handle_new_entries)
# await poller.start()
```

---

## Summary: Recommended Stack

| Concern | Recommended Tool | Alternative |
|---------|-----------------|-------------|
| Browser automation | **Patchright** (drop-in Playwright) | CloakBrowser (max stealth) |
| Anti-detection | Patchright + residential proxies | playwright-stealth (baseline) |
| HTTP client | **httpx.AsyncClient** (single instance) | |
| Retries | **stamina** (production observability) | tenacity (fine control) |
| Rate limiting | **httpx-limiter** (transport-level) | aiolimiter (manual) |
| Circuit breaker | **aiobreaker** (native asyncio) | pybreaker (Tornado) |
| RSS parsing | **feedparser** (reliability) | fastfeedparser (25x speed) |
| Monitoring | **prometheus-client** + structlog | |

---

## Sources

- [Playwright Stealth - ZenRows](https://www.zenrows.com/blog/playwright-stealth)
- [Avoiding Bot Detection with Playwright Stealth - BrightData](https://brightdata.com/blog/how-tos/avoid-bot-detection-with-playwright-stealth)
- [Patchright - GitHub](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python)
- [Patchright Guide - ZenRows](https://www.zenrows.com/blog/patchright)
- [CloakBrowser - GitHub](https://github.com/CloakHQ/CloakBrowser)
- [rebrowser-patches - GitHub](https://github.com/rebrowser/rebrowser-patches)
- [Camoufox Stealth Overview](https://camoufox.com/stealth/)
- [8 httpx + asyncio Patterns - Medium](https://medium.com/@sparknp1/8-httpx-asyncio-patterns-for-safer-faster-clients-f27bc82e93e6)
- [httpx Async Support](https://www.python-httpx.org/async/)
- [httpx Timeouts](https://www.python-httpx.org/advanced/timeouts/)
- [httpx Resource Limits](https://www.python-httpx.org/advanced/resource-limits/)
- [httpx Transports](https://www.python-httpx.org/advanced/transports/)
- [stamina - GitHub](https://github.com/hynek/stamina)
- [stamina Tutorial](https://stamina.hynek.me/en/stable/tutorial.html)
- [tenacity - GitHub](https://github.com/jd/tenacity)
- [aiolimiter - GitHub](https://github.com/mjpieters/aiolimiter)
- [httpx-limiter - PyPI](https://pypi.org/project/httpx-limiter/)
- [How to Rate Limit Async Requests - Scrapfly](https://scrapfly.io/blog/posts/how-to-rate-limit-asynchronous-python-requests)
- [pybreaker - GitHub](https://github.com/danielfm/pybreaker)
- [aiobreaker - GitHub](https://github.com/arlyon/aiobreaker)
- [Automatic Failover Strategies - Scrapfly](https://scrapfly.io/blog/posts/automatic-failover-strategies-for-reliable-data-extraction)
- [Circuit Breaker Pattern Guide 2025](https://www.shadecoder.com/topics/the-circuit-breaker-pattern-a-comprehensive-guide-for-2025)
- [feedparser Documentation](https://feedparser.readthedocs.io/en/stable/introduction.html)
- [feedparser Bozo Detection](https://feedparser.readthedocs.io/en/stable/bozo.html)
- [feedparser Character Encoding](https://pythonhosted.org/feedparser/character-encoding.html)
- [fastfeedparser - GitHub](https://github.com/kagisearch/fastfeedparser)
- [Python Monitoring with Prometheus - Better Stack](https://betterstack.com/community/guides/monitoring/prometheus-python-metrics/)
