"""Optional private operator commands for a host with explicit publication rights."""
import re
import secrets
import time
from app.contests.bridge import read_draft
from app.contests import tickets


class Console:
    def __init__(self,bridge,panel):
        self.b,self.panel=bridge,panel
        self.confirmations={}

    def confirm(self,actor,verb,run,channel=None):
        token=secrets.token_urlsafe(12)
        self.confirmations[actor]=(token,verb,run,time.monotonic()+120,channel)
        return f"\n\nДля подтверждения в течение 2 минут отправь /co_confirm {token}"

    def consume(self, actor, token):
        # Claim before the first await. Replayed tokens must not cancel a newer preview.
        item = self.confirmations.get(actor)
        if not item or item[0] != token:
            return None
        del self.confirmations[actor]
        return item

    async def handle(self,update):
        message=update.get("message") or {}
        actor=message.get("from",{}).get("id")
        chat=message.get("chat",{})
        text=message.get("text","")
        if (type(actor) is not int or actor<=0 or chat.get("id")!=actor or chat.get("type")!="private"
                or message["from"].get("is_bot") or not isinstance(text,str) or not text.startswith("/co_")):
            return None
        confirming = text.startswith("/co_confirm ")
        item = self.consume(actor, text[12:]) if confirming else None
        try:
            await self.b.authorize(actor)
            if text=="/co_help":
                return ("Подготовить подтверждённый черновик — /co_prepare НОМЕР\n"
                        "Предпросмотр поста — /co_post НОМЕР\n"
                        "Подвести итоги после срока — /co_finish НОМЕР\n"
                        "Заявки в обработке — /co_pending НОМЕР\n"
                        "Подтвердить полноту данных после перерыва — /co_review НОМЕР\n"
                        "Предпросмотр итогов — /co_results НОМЕР\n"
                        "Остановить или продолжить — /co_pause НОМЕР или /co_resume НОМЕР\n"
                        "Билеты — /co_tickets НОМЕР СТРАНИЦА\n"
                        "Карточка участника — /co_ticket НОМЕР БИЛЕТ\n"
                        "Решение по билету — /co_approve, /co_reject, /co_exclude или /co_restore, затем номер конкурса и билета.")
            if confirming:
                if not item or item[3]<=time.monotonic():
                    return "Подтверждение недействительно. Запроси новый предпросмотр."
                _,verb,run,_,channel=item
                await self.b.authorize(actor,run)
                if verb=="finish":
                    outcome=await self.b.finish(run,actor)
                    return {"finished":"Итоги сохранены.","busy":"Проверка уже идёт.",
                            "blocked":f"Итоги отложены. Проверь /co_pending {run}. Если есть незавершённые заявки, дождись повторной проверки. Команда /co_review {run} не отменяет заявки. Проверь доступность сервисов и ручные решения. После перерыва в доставке подтверждай полноту данных только после сверки.",
                            "skipped":"Розыгрыш не выполнен. Проверь срок, паузу и сохранённые результаты."}[outcome]
                if not channel or (await self.b.store.load(run)).get("channel_id") != channel:
                    return "Адресат изменился. Проверь канал и подготовь новый конкурс."
                ids=await (self.b.post(run,actor) if verb=="post" else self.b.results(run,actor,publish=True))
                return "Публикация подтверждена." if ids else "Отправка отключена."
            match=re.fullmatch(r"/co_(prepare|post|finish|pending|review|results|pause|resume|tickets?|approve|reject|exclude|restore) ([1-9]\d{0,17})(?: ([1-9]\d{0,7}))?",text)
            if not match:
                return "Проверь команду через /co_help."
            verb,raw,number=match.groups()
            run=int(raw)
            if bool(number)!=(verb in {"ticket","tickets","approve","reject","exclude","restore"}):
                return "Проверь параметры через /co_help."
            if verb=="prepare":
                d=read_draft(self.panel,actor,run)
                await self.b.stage(run,actor,d)
                return f"Конкурс №{run} подготовлен. Расписание и правила зафиксированы. Пост не отправлен.\n/co_post {run}"
            await self.b.authorize(actor,run)
            if verb in ("pending", "review"):
                pending = self.b.intake.count(run)
                if pending or verb == "pending":
                    status = f"Конкурс №{run} · Заявок в обработке {pending}."
                    if pending:
                        status += (" Включены ещё не распознанные приглашения. Дождись повторной проверки."
                                   " Сверка не отменяет заявки.")
                    return status
            if verb=="review":
                cleared=await self.b.review(run,actor)
                return ("Полнота данных подтверждена. Блокировка снята." if cleared
                        else "Статус проверки не изменён.")
            if verb in ("post","results"):
                from app.contests.publication import preview_post
                d=await self.b.store.load(run)
                parts=(preview_post(run,d,self.b.username) if verb=="post" else await self.b.results(run,actor))
                await self.b.authorize(actor,run)
                preview="\n".join(p.get("text") or p.get("caption") or "[Фото]" for p in parts)
                footer=(self.confirm(actor,verb,run,d.get("channel_id")) if self.b.publisher.enabled else "\n\nОтправка отключена.")
                return f"Канал {d['target']} · конкурс №{run}\n\n"+preview+footer
            if verb=="finish":
                return f"Зафиксировать итоги конкурса №{run}?"+self.confirm(actor,verb,run)
            if verb in ("pause","resume"):
                ok=await self.b.store.pause(run,actor,verb=="pause")
                return "Статус изменён." if ok else "Статус не изменён."
            ticket=int(number)
            if verb in ("tickets","ticket"):
                return await tickets.review(self.b,actor,run,ticket,card=verb=="ticket")
            if await self.b.store.result(run) is not None:
                return "Итоги уже сохранены. Изменять билеты нельзя."
            if verb in ("approve","reject"):
                from app.contests.rules import manual
                if not manual(await self.b.store.load(run)):
                    return "В этом конкурсе ручная проверка не предусмотрена."
                await self.b.decide(run,actor,ticket,verb=="approve")
                return "Решение сохранено."
            await self.b.authorize(actor,run)
            ok=await self.b.store.exclude(run,actor,ticket,verb=="exclude")
            return "Билет обновлён." if ok else "Билет не изменён."
        except PermissionError:
            return "Нет доступа к этому конкурсу."
        except ValueError:
            return "Проверь черновик, срок, номер билета и права бота в канале."
        except Exception:
            return "Действие не подтверждено. Перед повтором проверь состояние конкурса и доставку."
