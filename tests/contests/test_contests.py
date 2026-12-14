import unittest
import tempfile
from pathlib import Path
from app.contests.panel import Panel, STALE, ACCESS


class Runs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"local.sqlite"
        self.now = 1800000000
        self.p = Panel(self.path,lambda:self.now,demo=True)
        self.addCleanup(lambda:self.p.close())
        self.v = self.p.dispatch(5,"owner","панель")

    def button(self,name):
        return next(cb for line in self.v["rows"] for label,cb in line if name in label)

    def click(self,name):
        self.v = self.p.dispatch(5,"owner",callback=self.button(name))
        return self.v["text"]

    def join(self,uid="100",player="other",groups=("@demo_group",)):
        return self.p.register(1,uid,player,groups)

    def test_duplicates(self):
        self.assertIn("В списке 12",self.click("Демо"))
        self.assertEqual(self.join(player=""),"unlinked")
        self.assertEqual(self.join(groups=[]),"subscribe")
        self.assertEqual(self.join(),13)
        self.assertEqual(self.join(),13)
        self.assertEqual(self.join(uid="101"),"conflict")
        self.assertEqual(self.join(player="second"),"conflict")
        self.click("Приостановить")
        self.assertEqual(self.join(),"closed")
        self.click("Возобновить")
        self.assertEqual(self.join(),13)
        self.now += 86400
        self.assertIn("Регистрация закрыта",self.click("Обновить"))
        self.assertEqual(self.join(),"closed")

    def test_people(self):
        self.click("Демо")
        self.click("Участники")
        self.click("Дальше")
        self.click("Player_12")
        self.click("Исключить")
        self.assertEqual(self.join("test-12","Player_12"),"excluded")
        self.assertIn("В списке",self.click("Восстановить"))
        self.click("Исключить")
        self.assertIn("Исключено 1",self.click("К конкурсу"))
        self.click("Подвести")
        old = self.button("Подтвердить")
        original = self.click("Подтвердить")
        self.assertNotIn("Билет №12 ",original)
        self.assertEqual(original.count("Билет №"),2)
        self.assertEqual(original.count("Player_"),2)
        post = self.click("Предпросмотр поста")
        for line in original.splitlines():
            if "Билет №" in line:
                self.assertIn(line,post)
        self.assertNotIn("test-",post)
        self.assertEqual(self.click("К конкурсу"),original)
        self.assertEqual(self.p.dispatch(5,"owner",callback=old)["text"],STALE)
        self.p.close()
        self.p = Panel(self.path,lambda:self.now,demo=True)
        self.v = self.p.dispatch(5,"owner","панель")
        self.click("Мои конкурсы")
        self.assertEqual(self.click("Завершён"),original)
        self.assertEqual(self.click("Предпросмотр поста"),post)
        self.click("К конкурсу")
        self.assertEqual(self.join(),"closed")
        self.click("Участники")
        self.click("Player_01")
        self.assertNotIn("Исключить",str(self.v))

    def test_private_ids_not_in_post(self):
        self.click("Демо")
        with self.p.db:
            self.p.db.execute("UPDATE tickets SET excluded=1")
        self.assertEqual(self.join("987654321","private-key"),13)
        self.click("Подвести")
        self.assertIn("private-key",self.click("Подтвердить"))
        post = self.click("Предпросмотр поста")
        self.assertIn("Билет №13",post)
        self.assertNotIn("private-key",post)
        self.assertNotIn("987654321",post)

    def test_empty_post(self):
        self.click("Демо")
        with self.p.db:
            self.p.db.execute("UPDATE tickets SET excluded=1")
        self.click("Подвести")
        self.click("Подтвердить")
        self.assertIn("Призы не разыграны",self.click("Предпросмотр поста"))

    def test_scoped(self):
        self.click("Демо")
        other = self.p.dispatch(7,"staff","панель")
        data = next(cb for row in other["rows"] for label,cb in row if label=="Мои конкурсы")
        self.assertIn("пока нет",self.p.dispatch(7,"staff",callback=data)["text"])
        self.assertEqual(self.p.dispatch(5,"moderator",callback=self.button("Подвести"))["text"],ACCESS)

    def test_check_failures_and_export(self):
        from app.contests.verification import export_results
        import io
        self.click("Демо")
        for i,name in enumerate(["Отписка","Отвязка","Смена аккаунта","Сбой сервиса"],1):
            self.click("Участники")
            self.click(f"Player_0{i}")
            self.click("Изменить тестовые")
            self.click(name)
            self.click("К конкурсу")
        self.assertIn("приостановлен",self.click("Подвести"))
        with self.assertRaises(StopIteration):
            self.button("Подтвердить")
        self.click("Проверить участников")
        self.click("№4")
        self.click("Изменить тестовые")
        self.click("Всё в порядке")
        self.click("К конкурсу")
        self.assertIn("Допущены — 9",self.click("Подвести"))
        result = self.click("Подтвердить")
        for i in [1,2,3]:
            self.assertNotIn(f"Player_0{i}",result)
        self.assertEqual(self.v["export_run"],1)
        f = io.StringIO()
        with self.assertRaises(ValueError):
            export_results(self.p.db,6,1,f)
        export_results(self.p.db,5,1,f)
        self.assertEqual(len(f.getvalue().splitlines()),13)
        self.assertIn("Нет подписки",f.getvalue())
        self.assertNotIn("Player_",f.getvalue())
        self.assertNotIn("test-",f.getvalue())
        self.assertIn("Допущены — 9",self.click("Отчёт"))

    def test_reconfirm_changed_roster(self):
        self.click("Демо")
        self.click("Подвести")
        self.assertEqual(self.join(),13)
        self.assertIn("изменился",self.click("Подтвердить"))
        self.assertIn("Завершён",self.click("Подтвердить"))

    def test_manual_copy(self):
        import json
        from app.contests.panel import FIELDS
        d = {f[0]:"text" for f in FIELDS}
        d.update(start=self.now+10,end=self.now+20,groups=["@demo_group"],prizes=["VIP"])
        with self.p.db:
            self.p.db.execute("INSERT INTO drafts(actor,data,ready) VALUES(5,?,1)",(json.dumps(d),))
        self.click("Мои черновики")
        self.click("№1")
        self.click("Тестовая копия")
        self.assertIn("Нужна ручная проверка — 12",self.click("Подвести"))
        self.click("Проверить участников")
        self.click("№1")
        self.click("Подтвердить условие")
        self.assertIn("Нужна ручная проверка — 11",self.click("Отчёт"))
        self.assertEqual(json.loads(self.p.db.execute("SELECT data FROM drafts").fetchone()[0]),d)

    def test_membership(self):
        from app.contests.verification import verify
        member = {"status":"restricted","user":{"id":42}}
        def lookup(uid):
            return {"telegramId":uid,"verified":True,"playerId":"P"}
        def check():
            return verify({"uid":"42","excluded":0,"player":"P"},{"groups":["A","B"]},
                          lookup,lambda group,uid:member if group=="B" else {"status":"member","user":{"id":42}})
        self.assertEqual(check(),"error")
        member["is_member"] = False
        self.assertEqual(check(),"left")
        member["is_member"] = True
        self.assertEqual(check(),"ok")
        member["user"]["id"] = 43
        self.assertEqual(check(),"error")

    def test_launch(self):
        import json
        from app.contests.panel import FIELDS
        d = {f[0]:"text" for f in FIELDS}
        d.update(start=self.now+10,end=self.now+20,groups=["@demo_group"],prizes=["VIP"])
        with self.p.db:
            self.p.db.execute("INSERT INTO drafts(actor,data,ready) VALUES(5,?,1)",(json.dumps(d),))
        self.click("Мои черновики")
        self.click("№1")
        self.assertIn("Запланирован",self.click("Запланировать"))
        self.assertEqual(self.join(),"closed")
        self.now += 10
        self.assertEqual(self.join(),1)
        self.assertIn("Регистрация открыта",self.click("Обновить"))
        self.click("Главное")
        self.assertIn("пока нет",self.click("Мои черновики"))
