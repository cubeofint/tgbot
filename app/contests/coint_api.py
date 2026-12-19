"""Private COINT lookup contract. HTTP I/O is supplied by the caller."""
import asyncio
import json
import math
import re
import ssl
from typing import Awaitable, Callable
from urllib.parse import urlsplit


Transport = Callable[[str, dict, dict], Awaitable[tuple[int, bytes]]]


class CointError(ConnectionError):
    """No authoritative account decision can be made."""


class CointTemporaryError(CointError):
    """Retry later."""


class CointProtocolError(CointError):
    """Check configuration or response schema before retrying."""


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise CointProtocolError("Duplicate JSON field")
    return obj


def _reject_constant(_):
    raise CointProtocolError("Non-standard JSON number")


def _valid_text(value):
    return (isinstance(value, str) and 0 < len(value) <= 128
            and value == value.strip() and value.isprintable())


def _identity(uid, body):
    if not isinstance(body, bytes) or len(body) > 16384:
        raise CointProtocolError("Invalid response body")
    try:
        data = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise CointProtocolError("Invalid JSON") from None
    if (not isinstance(data, dict) or "error" in data
            or data.get("telegramId") != uid or "playerId" not in data):
        raise CointProtocolError("Missing or mismatched identity")
    player = data["playerId"]
    verified = data.get("verified")
    if verified is False and player is None and set(data) == {"telegramId", "playerId", "verified"}:
        return data
    if verified is not True or not _valid_text(player):
        raise CointProtocolError("Inconsistent account binding")
    nickname = data.get("nickname")
    if nickname is not None and not _valid_text(nickname):
        raise CointProtocolError("Invalid nickname")
    facts = data.get("facts", {})
    if not isinstance(facts, dict):
        raise CointProtocolError("Invalid facts")
    for key, value in facts.items():
        if key in ("hours", "age", "recent") and type(value) is int and value >= 0:
            continue
        if key in ("clean", "discord") and type(value) is bool:
            continue
        raise CointProtocolError("Unknown or invalid fact")
    return dict(telegramId=uid, playerId=player, verified=True, nickname=nickname, facts=facts)


class CointClient:
    def __init__(self, endpoint: str, token: str, transport: Transport, *, timeout=5.0):
        url = urlsplit(endpoint)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.query or url.fragment or "\\" in endpoint or any(c.isspace() for c in endpoint)):
            raise ValueError("Expected a private HTTPS endpoint")
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]+", token):
            raise ValueError("Invalid COINT token")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Invalid timeout")
        self._endpoint, self._token = endpoint, token
        self._transport, self._timeout = transport, timeout

    async def lookup(self, uid: str) -> dict:
        if not isinstance(uid, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", uid):
            raise ValueError("Invalid Telegram user ID")
        headers = {"Authorization": "Bearer " + self._token,
                   "Accept": "application/json", "Content-Type": "application/json"}
        try:
            response = await asyncio.wait_for(
                self._transport(self._endpoint, headers, {"telegramId": uid}), self._timeout)
        except CointError:
            raise
        except (ssl.SSLError, ValueError):
            raise CointProtocolError("Invalid COINT connection or response") from None
        except OSError:
            raise CointTemporaryError("COINT unavailable") from None
        if not isinstance(response, tuple) or len(response) != 2 or type(response[0]) is not int:
            raise CointProtocolError("Invalid transport response")
        status, body = response
        if status in (408, 425, 429) or 500 <= status < 600:
            raise CointTemporaryError(f"COINT HTTP {status}")
        if status != 200:
            raise CointProtocolError(f"Unexpected COINT HTTP {status}")
        return _identity(uid, body)
