"""Read-only image history for the selected authenticated Core chat."""
from __future__ import annotations

import base64
from dataclasses import dataclass
import queue
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from uuid import uuid4
from typing import Callable

from .client import AuthSession, LilaApiError, LilaClient
from .image_provider_window import ImageProviderSettingsWindow


@dataclass(frozen=True)
class ImageHistoryScope:
    client: LilaClient
    session: AuthSession
    conversation_id: str
    generation: int

    def matches(self, client, conversation_id, generation) -> bool:
        return (client is self.client and client.session is self.session
                and conversation_id == self.conversation_id and generation == self.generation)


@dataclass(frozen=True)
class ImageDraft:
    conversation_id: str
    prompt: str
    key: str


class ImageHistoryWindow(tk.Toplevel):
    def __init__(self, parent, scope: ImageHistoryScope, current: Callable[[], tuple], drafts: dict):
        super().__init__(parent)
        self.scope = scope
        self.current = current
        self.drafts = drafts
        self.draft_scope = (id(scope.client), id(scope.session), scope.conversation_id)
        self.title("Изображения текущего чата")
        self.geometry("680x620")
        self.transient(parent)
        self._events = queue.Queue()
        self._jobs = {}
        self._next_cursor = None
        self._busy = False
        self._photo = None
        self._provider_window = None
        self._status = tk.StringVar(value="Загружаю историю Core…")
        toolbar = ttk.Frame(self)
        toolbar.pack(fill="x", padx=12, pady=8)
        self._refresh = ttk.Button(toolbar, text="Обновить", command=lambda: self._load_page(None))
        self._refresh.pack(side="left")
        self._older = ttk.Button(toolbar, text="Более ранние", command=self._load_older, state="disabled")
        self._older.pack(side="left", padx=8)
        self._submit = ttk.Button(toolbar, text="Создать изображение", command=self._submit_image)
        self._submit.pack(side="left", padx=8)
        self._discard = ttk.Button(toolbar, text="Забыть повтор", command=self._discard_draft, state="disabled")
        self._discard.pack(side="left")
        ttk.Button(toolbar,text="ComfyUI",command=self._open_provider).pack(side="right")
        self._list = ttk.Treeview(self, columns=("state",), height=7, selectmode="browse")
        self._list.heading("#0", text="Запрос")
        self._list.heading("state", text="Состояние")
        self._list.column("state", width=140, stretch=False)
        self._list.pack(fill="x", padx=12)
        self._list.bind("<<TreeviewSelect>>", lambda _event: self._selection_changed())
        self._view = ttk.Button(self, text="Показать изображение", command=self._load_selected, state="disabled")
        self._view.pack(pady=8)
        self._poll = ttk.Button(self, text="Сверить состояние задания", command=self._poll_selected, state="disabled")
        self._poll.pack(pady=4)
        ttk.Label(self, textvariable=self._status, wraplength=640).pack(fill="x", padx=12)
        self._preview = ttk.Label(self, anchor="center")
        self._preview.pack(fill="both", expand=True, padx=12, pady=8)
        self._load_page(None)
        self.after(75, self._drain)

    def _open_provider(self):
        if not self._active(): return
        if self._provider_window is not None and self._provider_window.winfo_exists():
            self._provider_window.lift();return
        self._provider_window=ImageProviderSettingsWindow(self,self.scope,self.current)

    def _active(self):
        return self.scope.matches(*self.current())

    def _clear_preview(self):
        self._preview.configure(image="")
        self._photo = None

    def _start(self, kind, action):
        if self._busy or not self._active():
            return
        self._busy = True
        for button in (self._refresh, self._older, self._view, self._poll, self._submit, self._discard):
            button.configure(state="disabled")

        def work():
            try:
                self._events.put((kind, action(), None))
            except LilaApiError as error:
                message = ("Изображения не включены в этом Core." if error.status == 404
                           and kind == "page" else "Запрос пока не найден; повторно не отправляю."
                           if error.status == 404 and kind == "receipt" else error.detail)
                self._events.put((kind, None, message))
            except Exception:
                self._events.put((kind, None, "Не удалось получить данные изображения из Core."))
        threading.Thread(target=work, daemon=True).start()

    def _load_page(self, cursor):
        self._clear_preview()
        self._status.set("Загружаю историю Core…")
        self._start("page", lambda: self.scope.client.get_image_history(self.scope.conversation_id, cursor=cursor))

    def _load_older(self):
        if self._next_cursor is not None:
            self._load_page(self._next_cursor)

    def _draft_controls(self):
        pending = self.drafts.get(self.draft_scope)
        self._submit.configure(text="Сверить запрос" if pending else "Создать изображение",
                               state="disabled" if self._busy else "normal")
        self._discard.configure(state="normal" if pending and not self._busy else "disabled")

    def _submit_image(self):
        if self._busy or not self._active():
            return
        draft = self.drafts.get(self.draft_scope)
        if draft is None:
            if len(self.drafts) >= 10:
                self._status.set("Сначала сверь или закрой прежние неподтверждённые запросы.")
                return
            prompt = simpledialog.askstring("Изображение в этом чате", "Опиши изображение (1024 × 1024):", parent=self)
            if not self._active() or not prompt or not prompt.strip() or len(prompt) > 12000:
                return
            draft = ImageDraft(self.scope.conversation_id, prompt, str(uuid4()))
            self.drafts[self.draft_scope] = draft
            self._status.set("Отправляю запрос в Core…")
            self._start("submit", lambda: self.scope.client.submit_image(draft.conversation_id, draft.prompt, draft.key))
        else:
            self._status.set("Сверяю сохранённый ключ без повторной генерации…")
            self._start("receipt", lambda: self.scope.client.lookup_image_request(draft.conversation_id, draft.key))

    def _discard_draft(self):
        if self._busy or not self._active():
            return
        if messagebox.askyesno("Забыть повтор?", "Это не отменяет задание на Core. Сначала сверь историю. Новый запуск может создать ещё одно изображение. Забыть сохранённый ключ?", parent=self):
            self.drafts.pop(self.draft_scope, None)
            self._draft_controls()

    def _poll_selected(self):
        selected = self._list.selection()
        job = self._jobs.get(selected[0]) if selected else None
        if not job or not self._active():
            return
        if job.get("state") == "prepared" and not messagebox.askyesno(
                "Продолжить сохранённое задание?", "Core может отправить уже сохранённое задание провайдеру. Продолжить?", parent=self):
            return
        self._status.set("Сверяю состояние в Core…")
        self._start("poll", lambda: self.scope.client.get_image_job(self.scope.conversation_id, job["job_id"]))

    def _selection_changed(self):
        selected = self._list.selection()
        job = self._jobs.get(selected[0]) if selected else None
        self._view.configure(state="normal" if not self._busy and job and job.get("state") == "completed" else "disabled")
        self._poll.configure(state="normal" if not self._busy and job and job.get("state") not in {"completed", "failed", "cancelled"} else "disabled")
        self._clear_preview()

    def _load_selected(self):
        selected = self._list.selection()
        job = self._jobs.get(selected[0]) if selected else None
        if not job or job.get("state") != "completed":
            return
        metadata = job.get("asset") or {}
        width, height = metadata.get("width"), metadata.get("height")
        if type(width) is not int or type(height) is not int or width * height > 16_777_216:
            self._status.set("Изображение слишком велико для предпросмотра.")
            return
        self._status.set("Загружаю изображение…")
        self._start("asset", lambda: (job["job_id"], self.scope.client.get_image_asset(job)))

    def _drain(self):
        if not self._active():
            self.destroy()
            return
        try:
            kind, value, error = self._events.get_nowait()
        except queue.Empty:
            self.after(75, self._drain)
            return
        self._busy = False
        self._refresh.configure(state="normal")
        if error:
            self._status.set(error + (" Ключ того же запроса сохранён до смены подключения." if kind in {"submit", "receipt"} else ""))
        elif kind == "page":
            self._list.delete(*self._list.get_children())
            self._jobs = {job["job_id"]: job for job in value["jobs"]}
            self._next_cursor = value["next_cursor"]
            for job_id, job in self._jobs.items():
                self._list.insert("", "end", iid=job_id, text=str(job.get("prompt", ""))[:180],
                                  values=(str(job.get("state", "")),))
            self._status.set("Выбери готовое изображение." if self._jobs else "В этом чате пока нет изображений.")
        elif kind in {"submit", "receipt"}:
            self.drafts.pop(self.draft_scope, None)
            self._status.set("Core принял задание. Сверяю историю.")
            self._load_page(None)
            self.after(75, self._drain)
            return
        elif kind == "poll":
            job_id = value["job_id"]
            self._jobs[job_id] = value
            self._list.item(job_id, values=(str(value["state"]),))
            self._status.set("Состояние задания: " + str(value["state"]))
        elif kind == "asset":
            selected = self._list.selection()
            if selected and selected[0] == value[0]:
                try:
                    photo = tk.PhotoImage(master=self, data=base64.b64encode(value[1]), format="png")
                    factor = max(1, (max(photo.width(), photo.height()) + 479) // 480)
                    self._photo = photo.subsample(factor)
                    self._preview.configure(image=self._photo)
                    self._status.set("Изображение проверено и загружено из Core.")
                except tk.TclError:
                    self._status.set("Не удалось отобразить PNG.")
        self._older.configure(state="normal" if self._next_cursor else "disabled")
        self._draft_controls()
        if kind != "asset":
            self._selection_changed()
        else:
            selected = self._list.selection()
            job = self._jobs.get(selected[0]) if selected else None
            self._view.configure(state="normal" if job and job.get("state") == "completed" else "disabled")
            self._poll.configure(state="normal" if job and job.get("state") not in {"completed", "failed", "cancelled"} else "disabled")
        self.after(75, self._drain)
