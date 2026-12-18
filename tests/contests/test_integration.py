import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from app.contests.rehearsal import (rehearse, default_config, FixtureSite, FixtureBot, comment, event)
from app.contests.bridge import Bridge
from app.contests.panel import Panel
from app.contests.coint_api import CointClient
from app.contests.operator_console import Console
from app.contests.live_store import LocalStore
from app.contests.pg_store import PgStore
from tests.contests.test_pg_store import PoolDouble


class Flow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)/"local.sqlite"
        self.store=LocalStore(path)
        self.addCleanup(self.store.close)
        self.panel=Panel(path)
        self.addCleanup(self.panel.close)
        self.bot=FixtureBot()
        self.site=FixtureSite()
        self.site.unlinked.clear()
        self.clock=100
        self.config=dict(default_config(),start=95,end=200)
        self.client=CointClient("https://example.invalid/lookup","fixture",self.site.post)
        async def operator(uid):
            return "owner" if uid in (1,2) else None
        self.b=Bridge(path,self.store,self.client,self.bot,"example_contest_bot",
                      "https://example.invalid/profile",operator,now=lambda:self.clock,delivery=True,channels={-100:{1}})
        self.addCleanup(self.b.close)
        self.console=Console(self.b,self.panel)
        with self.panel.write():
            self.panel.db.execute("INSERT INTO drafts(actor,data,ready) VALUES(1,?,1)",(json.dumps(self.config),))

    async def test_console(self):
        async def send(cmd,actor=1):
            return await self.console.handle(event(actor,cmd))
        self.assertIn("Нет доступа",await send("/co_prepare 1",5))
        self.assertIn("подготовлен",await send("/co_prepare 1"))
        self.assertIn("Нет доступа",await send("/co_post 1",2))
        preview=await send("/co_post 1")
        self.assertFalse(self.bot.posts)
        confirm="/co_confirm "+preview.split()[-1]
        self.assertIn("подтверждена",await send(confirm))
        self.assertIn("недействительно",await send(confirm))
        self.assertEqual(len(self.bot.posts),1)
        await self.b.players.handle(event(101,"/start co_1"))
        self.clock=211
        preview=await send("/co_finish 1")
        self.assertIn("сохранены",await send("/co_confirm "+preview.split()[-1]))
        result=await send("/co_results 1")
        self.assertIn("Player_01",result)
        self.assertEqual(len(self.bot.posts),1)
        self.assertIn("подтверждена",await send("/co_confirm "+result.split()[-1]))
        self.assertEqual(len(self.bot.posts),2)

    async def test_default_no_delivery(self):
        self.b.publisher.enabled=False
        await self.b.stage(1,1,self.config)
        self.assertEqual(await self.b.post(1,1),[])
        self.assertFalse(self.bot.posts)
        self.bot.admin=False
        with self.assertRaises(ValueError):
            await self.b.stage(2,1,self.config)
        self.assertIsNone(await self.store.load(2))

    async def test_unsupported_site_conditions_not_staged(self):
        self.b.site_facts = {"age"}
        with self.assertRaisesRegex(ValueError, "hours"):
            await self.b.stage(1,1,self.config)
        self.assertIsNone(await self.store.load(1))

    async def test_concurrent_finish_and_referrals(self):
        await self.b.stage(1,1,self.config)
        ids=await self.b.post(1,1)
        one=await self.b.engine.join(1,"101")
        await self.b.engine.join(1,"102",one["code"])
        await self.b.engine.join(1,"103",one["code"])
        self.bot.left.add(102)
        self.assertTrue(self.b.record(comment(101,ids[0],100)))
        self.clock=211
        results=await asyncio.gather(self.b.finish(1,1),self.b.engine.tick())
        r=await self.store.result(1)
        self.assertEqual(r["details"]["1"]["weight"],4)
        self.assertEqual(r["details"]["2"]["reason"],"left")
        self.assertEqual(set(r["winners"]),{1,3})
        self.assertEqual([results[0],results[1].get(1)].count("finished"),1)
        self.assertEqual(await self.b.finish(1,1),"skipped")

    async def test_incomplete_data(self):
        await self.b.stage(1,1,self.config)
        await self.b.post(1,1)
        await self.b.engine.join(1,"101")
        self.clock=211
        self.site.facts.pop("hours")
        self.assertEqual(await self.b.finish(1,1),"blocked")
        self.assertIsNone(await self.store.result(1))
        self.site.facts["hours"]=1
        self.assertEqual(await self.b.finish(1,1),"finished")
        self.assertEqual((await self.store.result(1))["winners"],[])

    async def test_human_check(self):
        cfg=dict(self.config,mode="Вручную",extra="Квест")
        await self.b.stage(1,1,cfg)
        await self.b.post(1,1)
        await self.b.engine.join(1,"101")
        self.clock=211
        self.assertEqual(await self.b.finish(1,1),"blocked")
        await self.b.decide(1,1,1,False)
        self.assertEqual(await self.b.finish(1,1),"finished")
        self.assertEqual((await self.store.result(1))["winners"],[])

    async def test_pg_double(self):
        pool=PoolDouble()
        self.addCleanup(pool.db.close)
        self.b.store=self.b.engine.store=PgStore(pool)
        await self.b.stage(1,1,self.config)
        await self.b.post(1,1)
        self.assertEqual((await self.b.engine.join(1,"101"))["status"],"registered")
        self.clock=211
        self.assertEqual(await self.b.engine.tick(),{1:"finished"})
        self.assertEqual((await self.b.store.result(1))["winners"],[1])

    async def test_rehearsal(self):
        report=await rehearse()
        self.assertIn("10 из 12",report)
        self.assertIn("Зачтено приглашений — 9",report)
        self.assertNotIn("internal-",report)
        text=await rehearse(dict(self.config,mode="Вручную",extra="Проверка",groups=[],photo="image.png"))
        self.assertIn("11 из 12",text)
