import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,Mock,patch
import sys
from app.contests import bootstrap,host
from tempfile import TemporaryDirectory


class Startup(unittest.IsolatedAsyncioTestCase):
    async def test_disabled(self):
        app=NS(bot_data={})
        await bootstrap.start(app,None,NS(CONTESTS_ENABLED=False),None)
        await bootstrap.stop(app)
        self.assertEqual(app.bot_data,{})

    async def test_resources(self):
        for auto in (False,True):
            with TemporaryDirectory() as tmp:
                options=NS(CONTESTS_ENABLED=True,CONTESTS_AUTO_DRAW=auto,
                           CONTESTS_ENDPOINT="https://example.invalid/internal/v1/telegram/lookup",
                           CONTESTS_ACCOUNT_URL="https://example.invalid/profile",
                           CONTESTS_ORGANIZERS="1,2",CONTESTS_SITE_FACTS="age",CONTESTS_STATE_PATH=tmp+"/state.db",
                           CONTESTS_TOKEN=NS(get_secret_value=lambda:"a"*32),
                           CONTESTS_PUBLICATION_ENABLED=False)
                session=NS(close=AsyncMock())
                fake=NS(ClientSession=Mock(return_value=session),ClientTimeout=Mock())
                app=NS(bot_data={})
                db=NS(pool=NS(fetchval=AsyncMock()))
                with patch.dict(sys.modules,{"aiohttp":fake}),patch.object(host,"Runtime") as runtime:
                    runtime.return_value.close=AsyncMock()
                    await bootstrap.start(app,db,options,"example_bot")
                    await bootstrap.start(app,db,options,"example_bot")
                    runtime.assert_called_once()
                    self.assertFalse(runtime.call_args.kwargs["allow_delivery"])
                    self.assertEqual(runtime.return_value.start.call_count,int(auto))
                    await bootstrap.stop(app)
                    await bootstrap.stop(app)
                    runtime.return_value.close.assert_awaited_once()
                    session.close.assert_awaited_once()
