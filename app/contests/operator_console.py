"""Optional private operator commands for a host with explicit publication rights."""
import re
import secrets
import time
from app.contests.bridge import read_draft


class Console:
    def __init__(self,bridge,panel):
        self.b,self.panel=bridge,panel
        self.confirmations={}

    def confirm(self,actor,verb,run):
        token=secrets.token_urlsafe(12)
        self.confirmations[actor]=(token,verb,run,time.monotonic()+120)
        return f"\n\nДля подтверждения в течение 2 минут отправь /co_confirm {token}"

    async def handle(self,update):
        message=update.get("message") or {}
        actor=message.get("from",{}).get("id")
        chat=message.get("chat",{})
        text=message.get("text","")
        if (type(actor) is not int or actor<=0 or chat.get("id")!=actor or chat.get("type")!="private"
                or message["from"].get("is_bot") or not isinstance(text,str) or not text.startswith("/co_")):
            return None
        try:
            await self.b.authorize(actor)
            if text=="/co_help":
                return ("Подготовить подтверждённый черновик — /co_prepare НОМЕР\n"
                        "Предпросмотр поста — /co_post НОМЕР\n"
                        "Подвести итоги после срока — /co_finish НОМЕР\n"
                        "Предпросмотр итогов — /co_results НОМЕР\n"
                        "Остановить или продолжить — /co_pause НОМЕР или /co_resume НОМЕР\n"
                        "Билеты — /co_tickets НОМЕР СТРАНИЦА\n"
                        "Решение по билету — /co_approve, /co_reject, /co_exclude или /co_restore, затем номер конкурса и билета.")
            if text.startswith("/co_confirm "):
                item=self.confirmations.pop(actor,None)
                if not item or item[3]<time.monotonic() or text[12:]!=item[0]:
                    return "Подтверждение недействительно. Запроси новый предпросмотр."
                _,verb,run,_=item
                await self.b.authorize(actor,run)
                if verb=="finish":
                    outcome=await self.b.finish(run,actor)
                    return {"finished":"Итоги сохранены.","busy":"Проверка уже идёт.",
                            "blocked":"Ожидается проверка. Проверь доступность сервисов и ручные решения.",
                            "skipped":"Розыгрыш не выполнен. Проверь срок, паузу и сохранённые результаты."}[outcome]
                ids=await (self.b.post(run,actor) if verb=="post" else self.b.results(run,actor,publish=True))
                return "Публикация подтверждена." if ids else "Отправка отключена."
            match=re.fullmatch(r"/co_(prepare|post|finish|results|pause|resume|tickets|approve|reject|exclude|restore) ([1-9]\d{0,17})(?: ([1-9]\d{0,7}))?",text)
            if not match:
                return "Проверь команду через /co_help."
            verb,raw,number=match.groups()
            run=int(raw)
            if bool(number)!=(verb in {"tickets","approve","reject","exclude","restore"}):
                return "Проверь параметры через /co_help."
            if verb=="prepare":
                d=read_draft(self.panel,actor,run)
                await self.b.stage(run,actor,d)
                return f"Конкурс №{run} подготовлен. Расписание и правила зафиксированы. Пост не отправлен.\n/co_post {run}"
            await self.b.authorize(actor,run)
            if verb in ("post","results"):
                from app.contests.publication import preview_post
                d=await self.b.store.load(run)
                parts=(preview_post(run,d,self.b.username) if verb=="post" else await self.b.results(run,actor))
                preview="\n".join(p.get("text") or p.get("caption") or "[Фото]" for p in parts)
                footer=(self.confirm(actor,verb,run) if self.b.publisher.enabled else "\n\nОтправка отключена.")
                return f"Канал {d['target']} · конкурс №{run}\n\n"+preview+footer
            if verb=="finish":
                return f"Зафиксировать итоги конкурса №{run}?"+self.confirm(actor,verb,run)
            if verb in ("pause","resume"):
                ok=await self.b.store.pause(run,actor,verb=="pause")
                return "Статус изменён." if ok else "Статус не изменён."
            ticket=int(number)
            if verb=="tickets":
                rows=await self.b.store.entries(run)
                result=await self.b.store.result(run)
                lines=[]
                for e in rows[(ticket-1)*15:ticket*15]:
                    n=e["ticket"]
                    label="исключён" if e["excluded"] else "в списке"
                    if result:
                        from app.contests.verification import LABELS
                        detail=result["details"][str(n)]
                        label=f"{LABELS[detail['reason']]} · шансов {detail['weight']}"
                    lines.append(f"№{n} · {label}")
                return "\n".join(lines) or "На этой странице нет билетов."
            if verb in ("approve","reject"):
                await self.b.decide(run,actor,ticket,verb=="approve")
                return "Решение сохранено."
            ok=await self.b.store.exclude(run,actor,ticket,verb=="exclude")
            return "Билет обновлён." if ok else "Билет не изменён."
        except PermissionError:
            return "Нет доступа к этому конкурсу."
        except ValueError:
            return "Проверь черновик, срок, номер билета и права бота в канале."
        except Exception:
            return "Действие не подтверждено. Перед повтором проверь состояние конкурса и доставку."
