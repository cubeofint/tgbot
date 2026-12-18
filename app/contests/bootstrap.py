"""Opt-in contest lifecycle. Default startup must have no contest side effects."""
import logging
from pathlib import Path
from urllib.parse import urlsplit


log = logging.getLogger(__name__)
KEY = "coint_contests_runtime"


def channel_access(settings):
    # Both the channel allowlist and explicit channel:user pairs are required.
    channels = {int(x): set() for x in getattr(settings, "CONTESTS_ALLOWED_CHANNEL_IDS", "").split(",") if x.strip()}
    if any(not -(2**63) < n < 0 for n in channels):
        raise ValueError("Invalid channel")
    for pair in getattr(settings, "CONTESTS_CHANNEL_ORGANIZERS", "").split(","):
        if pair.strip():
            channel, actor = map(int, pair.split(":"))
            if channel not in channels or not 0 < actor < 2**63:
                raise ValueError("Invalid channel assignment")
            channels[channel].add(actor)
    return channels


def _https(url):
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username is not None or p.fragment or p.query:
        raise ValueError("Invalid contest service URL")


async def start(application, db, settings, username):
    if not settings.CONTESTS_ENABLED or KEY in application.bot_data:
        return
    session = None
    try:
        if db.pool is None or not username:
            raise RuntimeError("Missing bot identity or database")
        _https(settings.CONTESTS_ENDPOINT)
        _https(settings.CONTESTS_ACCOUNT_URL)
        token = settings.CONTESTS_TOKEN.get_secret_value()
        if len(token)<32:
            raise ValueError("Missing service credential")
        organizers = [int(x) for x in settings.CONTESTS_ORGANIZERS.split(",") if x.strip()]
        if any(x <= 0 for x in organizers):
            raise ValueError("Invalid organizer")
        await db.pool.fetchval("SELECT 1 FROM coint_v3.entries e JOIN coint_v3.runs r ON r.id=e.run LIMIT 1")
        from aiohttp import ClientSession, ClientTimeout
        from .host import Runtime
        path = Path(settings.CONTESTS_STATE_PATH)
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        session = ClientSession(timeout=ClientTimeout(total=7),trust_env=False)
        runtime = Runtime(application,db.pool,session,str(path),username,
                          settings.CONTESTS_ACCOUNT_URL,settings.CONTESTS_ENDPOINT,
                          token,organizers,allow_delivery=settings.CONTESTS_PUBLICATION_ENABLED,
                          auto_draw=settings.CONTESTS_AUTO_DRAW,channels=channel_access(settings))
        runtime.bridge.site_facts = frozenset(x.strip() for x in settings.CONTESTS_SITE_FACTS.split(",") if x.strip())
        application.bot_data[KEY] = runtime,session
        if settings.CONTESTS_AUTO_DRAW:
            runtime.start()
    except Exception as exc:
        if session is not None:
            await session.close()
        log.error("Contest startup failed (%s). Check settings and schema.",type(exc).__name__)


async def stop(application):
    pair = application.bot_data.pop(KEY,None)
    if pair:
        runtime,session=pair
        try:
            await runtime.close()
        finally:
            await session.close()
