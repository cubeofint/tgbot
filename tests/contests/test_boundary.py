import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
from app.contests.work import Work
from app.contests.bridge import install_players, http_post
from app.contests.rehearsal import event


class Stop(Exception):
    pass


class Boundary(unittest.IsolatedAsyncioTestCase):
    async def test_dispatch(self):
        tg=NS(Update=object,InlineKeyboardMarkup=NS(de_json=lambda raw,bot:raw))
        ext=NS(ApplicationHandlerStop=Stop,TypeHandler=lambda _,handler:handler)
        bot=NS(send_message=AsyncMock())
        app=Mock()
        bridge=NS(work=Work(),now=lambda:100,record=Mock(),players=NS(handle=AsyncMock(return_value=None)))
        with patch.dict(sys.modules,{"telegram":tg,"telegram.ext":ext}):
            install_players(app,bridge)
        handler=app.add_handler.call_args.args[0]
        self.assertEqual(app.add_handler.call_args.kwargs["group"],-3)
        update=NS(effective_chat=NS(type="supergroup",id=-10),callback_query=None,
                  to_dict=lambda:event(5,"/start co_1"))
        await handler(update,NS(bot=bot))
        bridge.record.assert_called_once_with(update)
        bridge.players.handle.assert_not_awaited()
        update.effective_chat=NS(type="private",id=5)
        update.to_dict=lambda:event(5,"/start")
        await handler(update,NS(bot=bot))
        bot.send_message.assert_not_awaited()
        bridge.players.handle.return_value={"chat_id":5,"text":"ok","reply_markup":{"inline_keyboard":[]}}
        update.callback_query=NS(answer=AsyncMock())
        update.to_dict=lambda:{"callback_query":{"data":"co:retry:co_1"}}
        with self.assertRaises(Stop):
            await handler(update,NS(bot=bot))
        import asyncio
        await asyncio.gather(*bridge.work.active.values(),*bridge.work.notices)
        update.callback_query.answer.assert_awaited_once()
        bot.send_message.assert_awaited_once()

    async def test_http_limits(self):
        class Fake:
            status=200
            def post(self,url,**kwargs):
                self.options=kwargs
                self.content=self
                return self
            async def __aenter__(self):
                return self
            async def __aexit__(self,*args):
                pass
            async def iter_chunked(self,n):
                for chunk in self.chunks:
                    yield chunk
        fake=Fake()
        fake.chunks=[b"ab",b"cd"]
        self.assertEqual(await http_post(fake,"https://example.invalid",{},{}),(200,b"abcd"))
        self.assertFalse(fake.options["allow_redirects"])
        fake.chunks=[b"a"*4096]*5
        with self.assertRaises(ValueError):
            await http_post(fake,"https://example.invalid",{}, {})
