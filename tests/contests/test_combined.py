import io
import json
import tempfile
import unittest
from pathlib import Path
from app.contests.panel import Panel
from app.contests import scheduler
from app.contests import verification
from app.contests import settlement


class Combined(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test.sqlite"
        self.now=1800000000
        self.p=Panel(self.path,lambda:self.now,demo=True)
        self.addCleanup(lambda:self.p.close())
        self.send("панель")

    def send(self,text="",cb=""):
        self.view=self.p.dispatch(5,"owner",text=text,callback=cb)
        self.assertTrue(all(len(c.encode())<=64 for line in self.view["rows"] for _,c in line))
        return self.view["text"]

    def click(self,name):
        return self.send(cb=next(c for line in self.view["rows"] for label,c in line if name in label))

    def weights(self):
        d=json.loads(self.p.db.execute("SELECT data FROM runs WHERE id=1").fetchone()[0])
        return settlement.calculate(self.p.db,1,d)[1]

    def test_autodemo(self):
        self.assertIn("Всего шансов — 17",self.click("Автодемо"))
        self.click("Участники")
        self.click("Player_02")
        self.click("Изменить тестовые")
        self.click("Отписка")
        self.assertEqual(self.weights()["1"],{"friends":1,"weight":4,"bonus":{"friends":2,"comment":1}})
        self.click("К конкурсу")
        self.click("Подвести")
        self.now+=120
        self.assertEqual(scheduler.tick(self.p),[(1,"finished")])
        result=self.click("Подтвердить")
        self.assertIn("автоматически",result)
        self.assertNotIn("Player_02",result)
        self.assertEqual(self.p.finish_due(1),"skipped")
        self.p.close()
        self.p=Panel(self.path,lambda:self.now,demo=True)
        self.assertEqual(scheduler.tick(self.p),[])
        self.send("панель")
        self.click("Мои конкурсы")
        self.assertEqual(self.click("Завершён"),result)
        stream=io.StringIO()
        verification.export_results(self.p.db,5,1,stream)
        self.assertTrue(stream.getvalue().splitlines()[1].endswith(";1;3;4"))

    def test_link_and_replay(self):
        self.click("Автодемо")
        self.click("Участники")
        self.click("Player_04")
        link=self.click("Пригласить друга")
        payload=link.split("?start=")[1].split()[0]
        def invite(uid,player):
            return self.p.register_from_start(payload,uid,player,["@demo_group"])
        self.assertEqual(invite("test-4","Player_04"),4)
        self.assertEqual(invite("test-2","Player_02"),2)
        self.assertEqual(self.weights()["4"]["friends"],0)
        self.assertEqual(invite("100","abc"),13)
        self.assertEqual(invite("100","abc"),13)
        self.assertEqual(invite("101","abc"),"conflict")
        self.assertEqual(self.weights()["4"]["friends"],1)
        self.click("Добавить тестового")
        self.assertEqual(self.weights()["4"]["friends"],2)
        self.now+=121
        self.assertEqual(invite("102","def"),"closed")

    def test_bonus_setup_and_recheck(self):
        self.click("Конструктор")
        self.click("Готово")
        self.click("Бонусные билеты")
        self.click("Комментарий")
        self.send("2")
        self.click("Лимит")
        self.send("1")
        self.click("Готово")
        self.assertIn("+2",self.click("Предпросмотр"))
        self.click("Подтвердить")
        self.click("Тестовая копия")
        self.click("Участники")
        self.click("Player_01")
        self.click("Бонусные задания")
        self.assertIn("Шансов в розыгрыше — 2",self.click("Комментарий"))
        self.click("К билету")
        self.click("К конкурсу")
        self.click("Подвести")
        with self.p.write():
            self.p.db.execute("DELETE FROM demo_tasks")
        self.assertIn("изменился",self.click("Подтвердить"))
        self.assertIn("Завершён",self.click("Подтвердить"))

    def test_paused_deadline(self):
        self.click("Автодемо")
        self.click("Приостановить")
        self.now+=121
        self.assertEqual(scheduler.tick(self.p),[])
        self.assertIn("Регистрация закрыта",self.click("Возобновить"))
        self.assertEqual(scheduler.tick(self.p),[(1,"finished")])

    def test_rollback(self):
        self.click("Автодемо")
        self.now+=120
        with self.p.write():
            self.p.db.execute("""CREATE TRIGGER fail_save BEFORE INSERT ON draw_details
                            BEGIN SELECT RAISE(ABORT,'test'); END;""")
        self.assertEqual(scheduler.tick(self.p),[(1,"error")])
        self.assertIsNone(self.p.db.execute("SELECT winners FROM runs").fetchone()[0])
        self.assertFalse(self.p.db.execute("SELECT 1 FROM final_checks").fetchone())
        self.p.db.execute("DROP TRIGGER fail_save")
        self.now+=60
        self.assertEqual(scheduler.tick(self.p),[(1,"finished")])
