import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from app.contests.panel import Panel, ACCESS, STALE
from app.contests.telegram_panel import route


class TestPanel(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"test.sqlite"
        self.now = 1800000000
        self.p = Panel(self.path,lambda:self.now)
        self.addCleanup(lambda:self.p.close())
        self.send("панель")

    def send(self,text="",cb="",photo=None):
        self.v = self.p.dispatch(5,"owner",text,cb,photo)
        return self.v["text"]

    def key(self,name):
        return next(v for row in self.v["rows"] for label,v in row if name in label)

    def click(self,name):
        return self.send(cb=self.key(name))

    def fill(self):
        self.click("Создать")
        self.send("Зима")
        self.send("Всем привет")
        self.send(photo="file-1")
        self.send("@test_group")
        self.click("Изменить параметры")
        self.click("Подписка")
        self.send("@test_group @TEST_GROUP")
        self.click("Готово")
        self.send("Месяц VIP\nНеделя VIP")
        self.send("01.01.2030 00:00")
        self.send("02.01.2030 18:30")
        self.click("Вручную")

    def test_preview_edit_and_confirm(self):
        self.fill()
        post = self.click("Предпросмотр")
        self.assertIn("2. Неделя VIP",post)
        self.assertEqual(post.count("@test_group"),1)
        self.assertEqual(self.v["photo"],"file-1")
        self.assertIn("Готов к публикации",self.click("Подтвердить"))
        self.click("Название")
        self.assertIn("Черновик",self.send("Весна"))
        self.assertIn("Весна",self.click("Предпросмотр"))
        self.now = 2000000000
        self.assertIn("будущем",self.click("Подтвердить"))

    def test_private_and_role_checks(self):
        for role in ["staff","organizer","owner"]:
            self.assertTrue(self.p.dispatch(10,role,"панель")["rows"])
        self.assertIsNone(self.p.dispatch(10,"owner","панель",private=False))
        self.assertEqual(self.p.dispatch(5,"moderator",callback=self.key("Создать"))["text"],ACCESS)
        self.assertFalse(self.p.active(5))

    def test_replay_and_cross_user(self):
        data = self.key("Создать")
        self.send(cb=data)
        self.assertEqual(self.p.dispatch(5,"owner",callback=data)["text"],STALE)
        self.assertEqual(self.p.dispatch(7,"staff",callback=data)["text"],STALE)
        self.assertIn("· 0",self.p.dispatch(7,"staff","панель")["rows"][1][0][0])

    def test_resume_and_input(self):
        self.click("Создать")
        self.assertIn("длину",self.send("x"*71))
        self.send("Весна")
        self.click("Сохранить")
        self.p.close()
        self.p = Panel(self.path)
        self.send("панель")
        self.click("Мои")
        self.assertIn("Описание",self.click("Весна"))
        self.send("Тест")
        self.click("Без изображения")
        self.assertIn("формат",self.send("https://example.test"))
        self.assertIn("Шаг 5",self.send("@test_group"))
        self.assertIn("Шаг 4",self.click("Назад"))

    def test_end_and_prizes(self):
        self.fill()
        self.click("Призовые")
        self.assertIn("10 призов",self.send("VIP\n"*11))
        self.click("Не менять")
        self.click("Начало")
        self.assertIn("будущем",self.send("01.01.2000 12:00"))
        self.assertIn("Окончание",self.send("03.01.2030 18:30"))
        self.assertIn("позже",self.send("03.01.2030 18:30"))
        self.assertIn("Черновик",self.send("04.01.2030 18:30"))

    def test_pages(self):
        for i in range(8):
            self.click("Создать")
            self.send(f"Тест {i}")
            self.click("Сохранить")
        self.click("Мои")
        self.click("Дальше")
        self.assertIn("Описание",self.click("Тест 0"))


class TestRouting(unittest.IsolatedAsyncioTestCase):
    async def test_isolation(self):
        p = Panel(":memory:")
        self.addCleanup(p.close)
        msg = NS(text="панель",photo=[],reply_text=AsyncMock(),edit_text=AsyncMock())
        u = NS(effective_user=NS(id=1,is_bot=False),effective_chat=NS(id=1,type="group"),
               callback_query=None,message=msg)
        role = AsyncMock(return_value="staff")
        async def run():
            return await route(p,u,role,lambda r:r)
        self.assertFalse(await run())
        u.effective_chat.type = "private"
        self.assertTrue(await run())
        data = msg.reply_text.call_args.kwargs["reply_markup"][0][0][1]
        for other in ("mystats","cap:12","co:j:summer"):
            u.callback_query = NS(message=msg,data=other)
            self.assertFalse(await run())
        role.return_value = None
        u.callback_query = NS(message=msg,data=data,answer=AsyncMock())
        self.assertTrue(await run())
        self.assertEqual(msg.edit_text.call_args.args[0],ACCESS)
        u.callback_query.answer.assert_awaited_once()
