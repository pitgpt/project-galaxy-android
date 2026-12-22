"""Owner-scoped Tk proposal directory and explicit review; no automatic decisions."""
import queue
import threading
import tkinter as tk
from tkinter import ttk,messagebox
from tkinter.scrolledtext import ScrolledText
from .client import LilaApiError
from .review_decision import inspect_for_review,send_decision
from .review_view import review_view,_safe
from .owner_proposal_draft import open_draft,save_draft
from .proposal_preview import read_proposal_directory

class IdentityReviewWindow(tk.Toplevel):
    def __init__(self,parent,owner_client):
        super().__init__(parent)
        self.title("Предложения об идентичности")
        self.geometry("650x490")
        self.client_getter=owner_client
        self.client=owner_client()
        self.session=self.client.session if self.client else None
        self.ticket=None
        self.view=None
        self.draft=None
        self.creating=False
        self.creation_unconfirmed=False
        self.completions=queue.Queue()
        self.job=None
        self.busy=False
        self.closed=False
        self.proposal_rows=[]
        self.next_after=None
        self.protocol("WM_DELETE_WINDOW",self.destroy)
        self.status=tk.StringVar(value="Загрузи список или укажи известный ID предложения.")
        ttk.Label(self,textvariable=self.status,wraplength=600).pack(fill="x",padx=14,pady=8)
        line=ttk.Frame(self);line.pack(fill="x",padx=14)
        self.key=ttk.Entry(line);self.key.pack(side="left",fill="x",expand=True)
        self.load=ttk.Button(line,text="Открыть",command=self._open);self.load.pack(side="left",padx=6)
        directory=ttk.Frame(self);directory.pack(fill="x",padx=14,pady=(8,0))
        self.list_button=ttk.Button(directory,text="Список",command=lambda:self._list(False))
        self.list_button.pack(side="left")
        self.proposal_picker=ttk.Combobox(directory,state="readonly",values=())
        self.proposal_picker.pack(side="left",fill="x",expand=True,padx=6)
        self.proposal_picker.bind("<<ComboboxSelected>>",self._select_proposal)
        self.next_button=ttk.Button(directory,text="Ещё",command=lambda:self._list(True))
        self.next_button.pack(side="left")
        draft_line=ttk.Frame(self);draft_line.pack(fill="x",padx=14,pady=(8,0))
        self.start_draft=ttk.Button(draft_line,text="Новый черновик",command=self._start_draft)
        self.start_draft.pack(side="left")
        self.draft_text=ttk.Entry(draft_line);self.draft_text.pack(side="left",fill="x",expand=True,padx=6)
        self.save_draft=ttk.Button(draft_line,text="Создать предложение",command=self._save_draft)
        self.save_draft.pack(side="left")
        self.body=ScrolledText(self,wrap="word",state="disabled");self.body.pack(fill="both",expand=True,padx=14,pady=9)
        actions=ttk.Frame(self);actions.pack(fill="x",padx=14,pady=(0,12))
        self.accept=ttk.Button(actions,text="Принять",command=lambda:self._decide(True))
        self.reject=ttk.Button(actions,text="Отклонить",command=lambda:self._decide(False))
        self.accept.pack(side="left");self.reject.pack(side="left",padx=8)
        ttk.Button(actions,text="Закрыть",command=self.destroy).pack(side="right")
        self.key.bind("<KeyRelease>",self._invalidate_edit)
        self._controls()
    def _active(self):
        return not self.closed and self.session is not None and self.client_getter() is self.client and self.client.session is self.session
    def _text(self,text):
        self.body.configure(state="normal");self.body.delete("1.0","end");self.body.insert("1.0",text)
        self.body.configure(state="disabled")
    def _invalidate_edit(self,_event=None):
        if self.ticket and self.key.get().strip()!=self.ticket.record_id:
            self.ticket=self.view=None
            self._text("")
        self._controls()
    def _controls(self):
        available=self._active() and not self.busy
        for button,ready in ((self.load,available),(self.accept,available and self.view and self.view.accept),
                             (self.reject,available and self.view and self.view.reject)):
            button.configure(state="normal" if ready else "disabled")
        self.key.configure(state="normal" if available else "disabled")
        self.list_button.configure(state="normal" if available else "disabled")
        self.next_button.configure(state="normal" if available and self.next_after else "disabled")
        self.proposal_picker.configure(state="readonly" if available and self.proposal_rows else "disabled")
        self.start_draft.configure(state="normal" if available and not self.creation_unconfirmed else "disabled")
        editing=available and self.draft is not None and not self.creation_unconfirmed
        self.draft_text.configure(state="normal" if editing else "disabled")
        self.save_draft.configure(state="normal" if editing else "disabled")
    def _run(self,work,done):
        self.busy=True;self._controls()
        def run():
            try:
                if not self._active():
                    raise LilaApiError(409,"Подключение изменилось.")
                self.completions.put((done,work(),None))
            except Exception as error:self.completions.put((done,None,error))
        threading.Thread(target=run,daemon=True).start()
        self.job=self.after(30,self._poll)
    def _poll(self):
        self.job=None
        if not self._active():
            self.ticket=self.view=None;self._text("");self.proposal_rows=[];self.next_after=None;self.proposal_picker.configure(values=());self.proposal_picker.set("");self._controls()
            self.status.set("Подключение изменилось. Закрой это окно и открой заново.")
            return
        try:done,value,error=self.completions.get_nowait()
        except queue.Empty:
            self.job=self.after(30,self._poll);return
        self.busy=False
        creating=self.creating
        self.creating=False
        if error is None:
            try:done(value)
            except (KeyError,ValueError,TypeError):
                self.ticket=self.view=None;self._text("");self.status.set("Core не подтвердил структуру ответа.")
        elif creating:
            if isinstance(error,ValueError):
                self.status.set(str(error))
            elif isinstance(error,LilaApiError) and error.status==409:
                self.draft=None
                self.status.set("Редакция или подключение изменились. Старый черновик не отправляю повторно.")
            else:
                self.creation_unconfirmed=True
                self.draft=None
                self.status.set("Core мог сохранить предложение, но не вернул ID. Повтор не отправляю.")
        else:
            self.ticket=self.view=None;self._text("")
            if isinstance(error,LilaApiError) and error.status==409:
                self.status.set("Состояние изменилось. Открой предложение заново.")
            elif isinstance(error,LilaApiError) and error.status==404:
                self.status.set("Предложение не найдено для этого владельца.")
            else:self.status.set("Итог не подтверждён. Открой предложение заново; ничего не повторяю.")
        self._controls()
    def _start_draft(self):
        if self.busy or not self._active() or self.creation_unconfirmed:return
        self.draft=None;self.ticket=self.view=None
        self._text("")
        self.status.set("Читаю текущую редакцию…")
        self._run(lambda:open_draft(self.client),self._draft_ready)
    def _draft_ready(self,draft):
        self.draft=draft
        self.status.set(f"Редакция {draft.revision}. Добавь одну строку о стиле общения.")
        existing=dict(draft.attributes).get("communication_style",())
        self._text("Сейчас в стиле общения:\n"+"\n".join(_safe(item) for item in (existing or ("—",))))
    def _save_draft(self):
        if self.busy or not self._active() or self.draft is None or self.creation_unconfirmed:return
        draft=self.draft;text=self.draft_text.get()
        if not messagebox.askyesno("Создать предложение","Сохранить эту строку как предложение? Идентичность пока не изменится.",parent=self):
            return
        if not self._active() or self.draft is not draft or self.busy or self.draft_text.get()!=text:return
        self.creating=True
        self.status.set("Сохраняю одно предложение…")
        self._run(lambda:save_draft(self.client,draft,text,confirmed=True),self._created)
    def _created(self,record_id):
        self.draft=None
        self.draft_text.configure(state="normal");self.draft_text.delete(0,"end")
        self.key.configure(state="normal");self.key.delete(0,"end");self.key.insert(0,record_id)
        self._open()
    def _list(self,more):
        if self.busy or not self._active() or (more and not self.next_after):return
        cursor=self.next_after if more else None
        self.ticket=self.view=None
        self._text("")
        self.status.set("Читаю список предложений Core…")
        self._run(lambda:read_proposal_directory(self.client,after=cursor),self._list_ready)
    def _list_ready(self,page):
        self.proposal_rows=page["proposals"]
        self.next_after=page["next_after"]
        labels={"pending":"Ожидает","accepted":"Принято","rejected":"Отклонено"}
        self.proposal_picker.configure(state="readonly",values=[
            f"{labels[row['status']]} · {_safe(row['rationale'])[:80]} · {row['id'][-8:]}"
            for row in self.proposal_rows])
        self.proposal_picker.set("")
        self.status.set("Выбери предложение. Решение не отправлено." if self.proposal_rows
                        else ("На странице нет предложений; есть следующая." if self.next_after else "На странице нет предложений."))
    def _select_proposal(self,_event=None):
        if self.busy or not self._active():return
        index=self.proposal_picker.current()
        if not 0<=index<len(self.proposal_rows):return
        self.key.configure(state="normal")
        self.key.delete(0,"end");self.key.insert(0,self.proposal_rows[index]["id"])
        self._open()
    def _open(self):
        if self.busy or not self._active():return
        rid=self.key.get().strip()
        self.ticket=self.view=None;self._text("");self.status.set("Читаю предложение…")
        self._run(lambda:inspect_for_review(self.client,rid),self._show)
    def _show(self,ticket):
        if self.key.get().strip()!=ticket.record_id:return
        view=review_view(ticket)
        self.ticket=ticket;self.view=view;self._text(view.details)
        self.status.set("Предложение открыто. Решение не отправлено.")
    def _decide(self,accept):
        if self.busy or not self._active() or not self.ticket or not self.view:return
        if self.key.get().strip()!=self.ticket.record_id or not (self.view.accept if accept else self.view.reject):return
        ticket=self.ticket
        verb="Принять" if accept else "Отклонить"
        if not messagebox.askyesno("Решение владельца",f"{verb} это предложение?\n{ticket.record_id}",parent=self):
            return
        if not self._active() or self.ticket is not ticket or self.busy or self.key.get().strip()!=ticket.record_id:
            return
        self.ticket=self.view=None;self.status.set("Передаю одно решение в Core…")
        self._run(lambda:send_decision(self.client,ticket,accept=accept),self._shown_outcome)
    def _shown_outcome(self,result):
        self._text("")
        state=result["value"]["status"]
        self.status.set("Core подтвердил: предложение принято." if state=="accepted" else "Core подтвердил: предложение отклонено.")
    def destroy(self):
        self.closed=True;self.ticket=self.view=None
        if self.job is not None:self.after_cancel(self.job)
        super().destroy()
