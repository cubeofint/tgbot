import unittest
from app.contests.panel import Panel
from app.contests import rules
from app.contests import verification


class Builder(unittest.TestCase):
    def setUp(self):
        self.p = Panel(":memory:", lambda:1800000000, demo=True)
        self.addCleanup(self.p.close)
        self.send("панель")
        self.click("Конструктор")

    def send(self,text="",cb=""):
        self.view = self.p.dispatch(5,"owner",text=text,callback=cb)
        self.assertTrue(all(len(data.encode())<=64 for line in self.view["rows"] for _,data in line))
        return self.view["text"]

    def click(self,name):
        return self.send(cb=next(data for line in self.view["rows"] for label,data in line if name in label))

    def test_selected_checks(self):
        self.click("Игровое время")
        self.assertIn("Проверь значение",self.send("-5"))
        self.send("5")
        self.click("Комментарий")
        self.click("Готово")
        post = self.click("Предпросмотр")
        self.assertIn("5 ч.",post)
        self.assertIn("комментарий",post)
        self.assertNotIn("Discord",post)
        self.click("Подтвердить")
        self.click("Тестовая копия")
        self.assertIn("5 ч.",self.click("Условия"))
        self.click("К конкурсу")
        self.click("Участники")
        self.click("Player_01")
        self.click("Изменить тестовые")
        self.assertNotIn("Нет Discord",str(self.view))
        self.click("Недостаточно часов")
        self.click("К конкурсу")
        self.assertIn("Недостаточно часов — 1",self.click("Подвести"))
        self.assertNotIn("Player_01",self.click("Подтвердить"))

    def test_dependencies(self):
        self.click("Привязка COINT")
        self.click("Подписка")
        self.assertIn("хотя бы одно",self.click("Готово"))
        self.click("Привязка Discord")
        self.assertIn("☑ Привязка COINT",str(self.view))
        self.assertIn("Сначала отключи",self.click("Привязка COINT"))
        self.click("Готово")
        self.assertNotIn("подпис",self.click("Предпросмотр").lower())

    def test_resume_and_disable(self):
        self.click("Возраст аккаунта")
        self.send("7")
        self.click("Сохранить")
        self.click("Мои черновики")
        self.click("Зимний")
        self.assertIn("7 дн.",self.view["text"])
        self.click("Изменить параметры")
        self.click("Возраст")
        self.send("14")
        self.assertIn("14 дн.",self.view["text"])
        self.click("Возраст")
        self.click("Готово")
        self.assertNotIn("Возраст",self.click("Предпросмотр"))

    def test_manual(self):
        self.click("Репост")
        self.click("Своё условие")
        self.send("Пройти квест")
        self.click("Готово")
        self.click("Подведение итогов")
        self.assertNotIn("Автоматически",str(self.view))
        self.click("Вручную")
        post = self.click("Предпросмотр")
        self.assertIn("Пройти квест",post)
        self.assertIn("подтверждение",post)
        self.click("Подтвердить")
        self.click("Тестовая копия")
        self.assertIn("Нужна ручная проверка — 12",self.click("Подвести"))

    def test_no_account(self):
        self.click("Привязка COINT")
        self.click("Готово")
        self.click("Предпросмотр")
        self.click("Подтвердить")
        self.click("Тестовая копия")
        self.assertEqual(self.p.register(1,"123",None,["@demo_group"]),13)
        self.assertEqual(self.p.register(1,"123",None,["@demo_group"]),13)
        self.assertIn("Допущены — 13",self.click("Проверить участников"))

    def test_thresholds(self):
        for key in rules.FAILURES:
            threshold = 5 if key in rules.NUMBERS else True
            criteria = {key:threshold}
            fail = (6 if key=="recent" else 4) if key in rules.NUMBERS else False
            self.assertEqual(rules.evaluate(criteria,{key:threshold}),"ok")
            self.assertEqual(rules.evaluate(criteria,{key:fail}),key)
            self.assertEqual(rules.evaluate(criteria,{}),"error")

    def test_unselected_services_skipped(self):
        def unexpected(*args):
            self.fail("unselected service called")
        self.assertEqual(verification.verify({"uid":"7","excluded":False},
            {"account":False,"groups":[],"criteria":{"comment":True}},
            unexpected,unexpected,facts={"comment":True}),"ok")
