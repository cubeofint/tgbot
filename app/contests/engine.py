"""Provider-backed contest checks. No demo fixtures or I/O on import."""
import asyncio
import time
from collections import Counter

from app.contests.work import received
from app.contests import bonuses
from app.contests import rules
from app.contests.coint_api import CointTemporaryError
from app.contests.settlement import enabled, invites


class Pending(Exception):
    """A missing verification must never silently remove a player."""


def validate(d):
    if not d.get("account", True):
        raise ValueError("Для интеграции COINT нужна привязка аккаунта.")
    if not d["start"] < d["end"] or not 1 <= len(d["prizes"]) <= 10:
        raise ValueError("Проверь даты и призы.")
    if rules.manual(d) and d["mode"] == "Автоматически":
        raise ValueError("Нужна ручная проверка.")
    if set(d.get("criteria", {})) - (set(rules.FAILURES) | {"repost"}):
        raise ValueError("Неизвестное условие.")


class Engine:
    def __init__(self, store, coint, telegram, *, now=time.time, comment=None,
                 approval=None, timeout=30, concurrency=4):
        self.store, self.coint, self.telegram = store, coint, telegram
        self.now, self.comment, self.approval = now, comment, approval
        self.timeout = timeout
        self.limit = asyncio.Semaphore(concurrency)
        self._running = set()
        self.ready = None
        self.changed = set()
        self.sealed = set()
        self.on_seal = None
        self.on_uncertain_commit = None
        self.joining = Counter()
        self.intake = None

    async def resolve(self, code):
        return await self.store.resolve(code)

    async def identity(self, uid):
        try:
            data = await self.coint.lookup(uid)
        except CointTemporaryError:
            await asyncio.sleep(.1)
            data = await self.coint.lookup(uid)
        if data.get("telegramId") != uid:
            raise Pending("identity")
        if data.get("verified") is False and data.get("playerId") is None:
            return None
        if data.get("verified") is not True or not data.get("playerId"):
            raise Pending("identity")
        return data

    async def linked(self, uid):
        return await self.identity(uid) is not None

    async def missing(self, d, uid):
        missing = []
        for group in d["groups"]:
            value = await self.telegram.membership(group, uid)
            if type(value) is not bool:
                raise Pending("membership")
            if not value:
                missing.append(group)
        return missing

    async def ticket(self, run, uid):
        d = await self.store.load(run)
        if not d:
            return {"status":"unknown"}
        entry = next((e for e in await self.store.entries(run) if e["uid"] == uid), None)
        if not entry:
            return {"status":"missing"}
        if entry["excluded"]:
            return {"status":"excluded"}
        code = entry["code"] if invites(d) and self.now() < d["end"] else None
        return {"status":"registered", "ticket":entry["ticket"], "code":code}

    async def join(self, run, uid, code=None):
        at = received.get()
        if at is None:
            at = self.now()
        intent = None
        if self.intake is not None:
            payload = "co_ref_" + code if code else f"co_{run}"
            intent = self.intake.accept(uid, payload, run, at)
            at = intent.at
        self.joining[run] += 1
        try:
            try:
                result = await self._join(run, uid, code, at, recovering=bool(intent and intent.attempts))
            except BaseException:
                if intent:
                    self.intake.defer(intent)
                raise
            if intent:
                if result["status"] == "retry":
                    self.intake.defer(intent)
                else:
                    self.intake.done(intent)
            return result
        finally:
            self.joining[run] -= 1
            if not self.joining[run]:
                del self.joining[run]

    async def _join(self, run, uid, code, at, *, recovering=False):
        d = await self.store.load(run)
        if not d:
            return {"status":"unknown"}
        if not d["start"] <= at < d["end"]:
            return {"status":"closed"}
        if self.intake is not None and await self.store.paused(run):
            return {"status": "retry" if recovering else "closed"}
        try:
            async with self.limit, asyncio.timeout(self.timeout):
                account = await self.identity(uid)
                if account is None:
                    return {"status":"unlinked"}
                missing = await self.missing(d, uid)
                if missing:
                    return {"status":"subscribe","groups":missing}
        except Exception:
            return {"status":"retry"}
        number = await self.store.register(run,uid,account["playerId"],int(at),
                                           code if invites(d) else None)
        if type(number) is not int:
            if number == "closed" and self.intake is not None and await self.store.paused(run):
                return {"status": "retry"}
            return {"status":number}
        return await self.ticket(run,uid)

    async def _check(self,run,d,entry):
        if entry["excluded"]:
            return "excluded", {}, None
        uid = entry["uid"]
        async with self.limit, asyncio.timeout(self.timeout):
            account = await self.identity(uid)
            if account is None:
                return "unlinked", {}, None
            if account["playerId"] != entry["player"]:
                return "changed", {}, None
            if await self.missing(d,uid):
                return "left", {}, None
            criteria = {k:v for k,v in d.get("criteria",{}).items() if k != "friends"}
            facts = dict(account.get("facts",{}))
            if criteria.get("comment") or enabled(d,"comment"):
                if self.comment is None:
                    raise Pending("comment")
                facts["comment"] = await self.comment(run,uid)
                if type(facts["comment"]) is not bool:
                    raise Pending("comment")
            reason = rules.evaluate(criteria,facts)
            if reason == "error":
                raise Pending("facts")
            if reason != "ok":
                return reason, {}, None
            if rules.manual(d):
                if self.approval is None:
                    raise Pending("approval")
                decision = await self.approval(run,entry["ticket"])
                if type(decision) is not bool:
                    raise Pending("approval")
                if not decision:
                    return "excluded", {}, None
            for key,kind in (("hours",int),("discord",bool)):
                if enabled(d,key) and type(facts.get(key)) is not kind:
                    raise Pending(key)
            return "ok", facts, account.get("nickname")

    async def finish(self,run,actor):
        if run in self._running:
            return "busy"
        self._running.add(run)
        self.changed.discard(run)
        try:
            d = await self.store.load(run)
            if not d or self.now() < d["end"] or await self.store.result(run) is not None:
                return "skipped"
            validate(d)
            if self.joining[run] or (self.ready and not self.ready(run, d)):
                return "blocked"
            rows = await self.store.entries(run)
            # Do not hold database locks while contacting providers.
            checked = {}
            for offset in range(0,len(rows),20):
                chunk = rows[offset:offset+20]
                results = await asyncio.gather(*(self._check(run,d,e) for e in chunk),
                                               return_exceptions=True)
                for e, item in zip(chunk,results):
                    if isinstance(item,BaseException):
                        if isinstance(item,asyncio.CancelledError):
                            raise item
                        return "blocked"
                    checked[e["ticket"]] = item
            base = {n for n,(reason,_,_) in checked.items() if reason=="ok"}
            counts = Counter(e["inviter"] for e in rows if e["ticket"] in base and
                             e["inviter"] in base and e["inviter"] < e["ticket"])
            weights, details, names = {}, {}, {}
            for n,(reason,facts,nickname) in checked.items():
                facts["friends"] = counts[n]
                if reason=="ok" and counts[n] < d.get("criteria",{}).get("friends",0):
                    reason = "friends"
                award = bonuses.breakdown(d,facts) if reason=="ok" else {}
                if reason=="ok":
                    weights[n] = 1+sum(award.values())
                    if nickname:
                        names[str(n)] = nickname
                details[str(n)] = dict(reason=reason,weight=weights.get(n,0),bonus=award,friends=counts[n])
            winners = bonuses.draw(weights,len(d["prizes"]))
            now = int(self.now())
            result = dict(winners=winners,details=details,closed_at=now,
                          nicknames={str(n):names[str(n)] for n in winners if str(n) in names})

            def complete():
                return (run not in self.changed and not self.joining[run]
                        and (not self.ready or self.ready(run, d)))

            if not complete():
                return "blocked"
            def seal(connection=None):
                # No await between the last guard and stopping evidence intake.
                if self.on_seal:
                    if connection is None:
                        self.on_seal(run)
                    else:
                        self.on_seal(run, connection)
                self.sealed.add(run)

            if self.ready:
                try:
                    saved = await self.store.save(
                        run, actor, now, rows, result, guard=complete,
                        seal=seal)
                except BaseException:
                    if run in self.sealed:
                        self.sealed.discard(run)
                        if self.on_uncertain_commit:
                            self.on_uncertain_commit(run)
                    raise
                if not saved and not complete():
                    return "blocked"
            else:
                saved = await self.store.save(run, actor, now, rows, result)
            return "finished" if saved else "skipped"
        finally:
            self._running.discard(run)
            self.changed.discard(run)

    async def tick(self):
        events = {}
        for run,actor in await self.store.due(int(self.now())):
            try:
                events[run] = await self.finish(run,actor)
            except Exception:
                events[run] = "error"
        return events
