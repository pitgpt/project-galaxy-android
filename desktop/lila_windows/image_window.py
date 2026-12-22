"""Owner-scoped image history and explicit job controls for the selected Core chat."""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from dataclasses import dataclass
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from uuid import UUID,uuid4
from typing import Callable

from .client import AuthSession, LilaApiError, LilaClient
from .image_provider_window import ImageProviderSettingsWindow


def export_verified_png(target: Path,data: bytes,digest: str) -> None:
    """Save only the exact PNG to a user-selected new file, never overwrite."""
    if (target.suffix.lower()!=".png" or not data.startswith(b"\x89PNG\r\n\x1a\n")
            or hashlib.sha256(data).hexdigest()!=digest):
        raise ValueError("Изображение и его контрольная сумма не совпадают.")
    with target.open("xb") as file:
        file.write(data)


def preview_subsample(width: int,height: int) -> int:
    if type(width) is not int or type(height) is not int or not (1<=width<=8192 and 1<=height<=8192) or width*height>16_777_216:
        raise ValueError("Изображение слишком велико для предпросмотра.")
    return max(1,(max(width,height)+479)//480)


def focused_image_job(conversation_id:str,snapshot:dict,known:dict)->dict:
    try:
        job_id=snapshot["job_id"]
        if str(UUID(job_id))!=job_id or snapshot.get("conversation_id")!=conversation_id:
            raise ValueError()
        job=known.get(job_id,snapshot)
        if job.get("conversation_id")!=conversation_id or job.get("job_id")!=job_id:
            raise ValueError()
        return job
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ValueError("Это не изображение текущего чата.") from None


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
    negative_prompt:str=""
    width:int=1024
    height:int=1024
    seed:int|None=None

    def matches(self,job):
        return all(job.get(name)==getattr(self,name) for name in
                   ("conversation_id","prompt","negative_prompt","width","height","seed"))

def make_image_draft(conversation_id,prompt,negative,width,height,seed,key):
    from uuid import UUID
    try:
        w,h=int(width),int(height)
        canonical=str(UUID(key))
        s=int(seed) if seed.strip() else int.from_bytes(hashlib.sha256(canonical.encode()).digest()[:4],"big")
    except (ValueError,TypeError,AttributeError):
        raise ValueError("Проверь размеры и seed.") from None
    if not prompt.strip() or len(prompt)>12000 or len(negative)>4000 or not 64<=w<=2048 or not 64<=h<=2048 or not 0<=s<=4_294_967_295:
        raise ValueError("Проверь описание, размеры (64–2048) и seed (0–4294967295).")
    return ImageDraft(conversation_id,prompt.strip(),canonical,negative,w,h,s)


class ImageParametersDialog(simpledialog.Dialog):
    def __init__(self,parent,conversation_id):
        self.conversation_id=conversation_id
        self.result=None
        super().__init__(parent,title="Параметры изображения Core")

    def body(self,master):
        ttk.Label(master,text="Описание изображения").grid(row=0,column=0,sticky="w")
        self.prompt=tk.Text(master,width=52,height=5,wrap="word");self.prompt.grid(row=1,column=0,columnspan=2)
        ttk.Label(master,text="Негативный промпт").grid(row=2,column=0,sticky="w")
        self.negative=tk.Text(master,width=52,height=2,wrap="word");self.negative.grid(row=3,column=0,columnspan=2)
        self.width=tk.StringVar(value="1024");self.height=tk.StringVar(value="1024");self.seed=tk.StringVar(value="")
        for row,(label,value) in enumerate((("Ширина",self.width),("Высота",self.height),("Seed (пусто — автоматически)",self.seed)),4):
            ttk.Label(master,text=label).grid(row=row,column=0,sticky="w")
            ttk.Entry(master,textvariable=value,width=16).grid(row=row,column=1,sticky="w")
        ttk.Label(master,text="64–2048 по каждой стороне, seed 0–4294967295.").grid(row=7,column=0,columnspan=2,sticky="w")
        return self.prompt

    def validate(self):
        try:
            self.result=make_image_draft(self.conversation_id,self.prompt.get("1.0","end-1c"),self.negative.get("1.0","end-1c"),
                                         self.width.get(),self.height.get(),self.seed.get(),str(uuid4()))
            return True
        except ValueError as error:
            messagebox.showwarning("Параметры",str(error),parent=self)
            return False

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
        self._focus_pending=None
        self._cancel_unknown = set()
        self._next_cursor = None
        self._busy = False
        self._photo = None
        self._original_photo = None
        self._asset_job = None
        self._full_window = None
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
        self._original = ttk.Button(self,text="Оригинальный размер 1:1",command=self._open_original,state="disabled")
        self._original.pack(pady=4)
        self._export = ttk.Button(self,text="Сохранить PNG…",command=self._export_selected,state="disabled")
        self._export.pack(pady=4)
        self._poll = ttk.Button(self, text="Сверить состояние задания", command=self._poll_selected, state="disabled")
        self._poll.pack(pady=4)
        self._cancel = ttk.Button(self,text="Отменить задание в очереди",command=self._cancel_selected,state="disabled")
        self._cancel.pack(pady=4)
        ttk.Label(self, textvariable=self._status, wraplength=640).pack(fill="x", padx=12)
        self._preview = ttk.Label(self, anchor="center")
        self._preview.pack(fill="both", expand=True, padx=12, pady=8)
        self._load_page(None)
        self.after(75, self._drain)

    def focus_job(self,snapshot:dict):
        """Select exactly a job from an owner-scoped timeline snapshot.
        Do not GET prepared jobs automatically (Core may dispatch them)."""
        if not self._active():return
        try:job=focused_image_job(self.scope.conversation_id,snapshot,self._jobs)
        except ValueError:return
        if self._busy:
            self._focus_pending=snapshot
            return
        self._focus_pending=None
        job_id=job["job_id"]
        if job_id not in self._jobs:
            self._jobs[job_id]=job
            self._list.insert("", "0", iid=job_id, text=str(job.get("prompt",""))[:180],values=(str(job.get("state","")),))
            self._status.set("Открыта запись из ленты; сверь актуальное состояние.")
        self._list.selection_set(job_id);self._list.focus(job_id);self._list.see(job_id)
        self._selection_changed()
        if job.get("state")=="completed":self._load_selected()

    def _open_provider(self):
        if not self._active(): return
        if self._provider_window is not None and self._provider_window.winfo_exists():
            self._provider_window.lift();return
        self._provider_window=ImageProviderSettingsWindow(self,self.scope,self.current)

    def _active(self):
        return self.scope.matches(*self.current())

    def _clear_preview(self):
        if self._full_window is not None and self._full_window.winfo_exists():
            self._full_window.destroy()
        self._full_window=None
        self._preview.configure(image="")
        self._photo=None
        self._original_photo=None
        self._asset_job=None
        self._original.configure(state="disabled")

    def _start(self, kind, action):
        if self._busy or not self._active():
            return
        self._busy = True
        for button in (self._refresh, self._older, self._view, self._poll, self._submit, self._discard, self._cancel, self._export, self._original):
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
            draft=ImageParametersDialog(self,self.scope.conversation_id).result
            if not self._active() or not isinstance(draft,ImageDraft):
                return
            self.drafts[self.draft_scope]=draft
            self._status.set("Отправляю запрос в Core…")
            self._start("submit",lambda:self.scope.client.submit_image(draft.conversation_id,draft.prompt,draft.key,
                negative_prompt=draft.negative_prompt,width=draft.width,height=draft.height,seed=draft.seed))
        else:
            self._status.set("Сверяю сохранённый ключ без повторной генерации…")
            def lookup():
                job=self.scope.client.lookup_image_request(draft.conversation_id,draft.key)
                if not draft.matches(job):
                    raise LilaApiError(None,"Core не подтвердил сохранённые параметры запроса. Ключ оставлен.")
                return job
            self._start("receipt",lookup)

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

    def _cancel_selected(self):
        selected=self._list.selection()
        job=self._jobs.get(selected[0]) if selected else None
        if self._busy or not self._active() or not job or job.get("state")!="queued" or job["job_id"] in self._cancel_unknown:
            return
        if not messagebox.askyesno("Отменить задание?", "Core отменит только это ещё ожидающее в очереди задание. Если оно уже выполняется, Core откажет. Продолжить?",parent=self):
            return
        if self._busy or not self._active() or self._jobs.get(job["job_id"])!=job:
            return
        self._cancel_unknown.add(job["job_id"])
        self._status.set("Запрашиваю отмену выбранного задания…")
        self._start("cancel",lambda:self.scope.client.cancel_queued_image(self.scope.conversation_id,job,confirmed=True))

    def _open_original(self):
        selected=self._list.selection()
        if self._busy or not self._active() or not selected or selected[0]!=self._asset_job or self._original_photo is None:
            return
        if self._full_window is not None and self._full_window.winfo_exists():
            self._full_window.lift();return
        window=tk.Toplevel(self)
        self._full_window=window
        window.title("Оригинал изображения Core · 1:1")
        window.geometry("760x620")
        window.transient(self)
        ttk.Label(window,text=f"Оригинал: {self._original_photo.width()} × {self._original_photo.height()} · перетаскивай или прокручивай").pack(fill="x",padx=8,pady=6)
        frame=ttk.Frame(window);frame.pack(fill="both",expand=True)
        frame.rowconfigure(0,weight=1);frame.columnconfigure(0,weight=1)
        canvas=tk.Canvas(frame,highlightthickness=0)
        xbar=ttk.Scrollbar(frame,orient="horizontal",command=canvas.xview)
        ybar=ttk.Scrollbar(frame,orient="vertical",command=canvas.yview)
        canvas.configure(xscrollcommand=xbar.set,yscrollcommand=ybar.set)
        canvas.grid(row=0,column=0,sticky="nsew");xbar.grid(row=1,column=0,sticky="ew");ybar.grid(row=0,column=1,sticky="ns")
        canvas.create_image(0,0,anchor="nw",image=self._original_photo)
        canvas.configure(scrollregion=(0,0,self._original_photo.width(),self._original_photo.height()))
        canvas.bind("<ButtonPress-1>",lambda event:canvas.scan_mark(event.x,event.y))
        canvas.bind("<B1-Motion>",lambda event:canvas.scan_dragto(event.x,event.y,gain=1))

    def _export_selected(self):
        selected=self._list.selection()
        job=self._jobs.get(selected[0]) if selected else None
        if self._busy or not self._active() or not job or job.get("state")!="completed":
            return
        if not messagebox.askyesno("Сохранить изображение?","PNG будет отдельным незашифрованным файлом вне памяти Core. Сохранить только выбранное изображение?",parent=self):
            return
        name=filedialog.asksaveasfilename(parent=self,title="Сохранить PNG в новый файл",
                                         defaultextension=".png",filetypes=[("PNG","*.png")])
        if not name or not self._active() or self._busy or self._jobs.get(job["job_id"])!=job:
            return
        destination=Path(name)
        self._status.set("Загружаю и сверяю PNG из Core…")
        self._start("export",lambda:(job["job_id"],destination,self.scope.client.get_image_asset(job),job["asset"]["sha256"]))

    def _selection_changed(self):
        selected = self._list.selection()
        job = self._jobs.get(selected[0]) if selected else None
        self._view.configure(state="normal" if not self._busy and job and job.get("state") == "completed" else "disabled")
        self._export.configure(state="normal" if not self._busy and job and job.get("state") == "completed" else "disabled")
        self._poll.configure(state="normal" if not self._busy and job and job.get("state") not in {"completed", "failed", "cancelled"} else "disabled")
        self._cancel.configure(state="normal" if not self._busy and job and job.get("state")=="queued" and job["job_id"] not in self._cancel_unknown else "disabled")
        self._clear_preview()

    def _load_selected(self):
        selected = self._list.selection()
        job = self._jobs.get(selected[0]) if selected else None
        if not job or job.get("state") != "completed":
            return
        metadata = job.get("asset") or {}
        width, height = metadata.get("width"), metadata.get("height")
        try:preview_subsample(width,height)
        except ValueError:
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
            self._status.set(error + (" Ключ того же запроса сохранён до смены подключения." if kind in {"submit", "receipt"} else
                                    " Исход отмены не подтверждён. Сначала сверить состояние." if kind=="cancel" else ""))
        elif kind == "page":
            self._list.delete(*self._list.get_children())
            self._jobs = {job["job_id"]: job for job in value["jobs"]}
            self._cancel_unknown.difference_update(self._jobs)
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
        elif kind in {"poll","cancel"}:
            job_id = value["job_id"]
            self._cancel_unknown.discard(job_id)
            self._jobs[job_id] = value
            self._list.item(job_id, values=(str(value["state"]),))
            self._status.set("Core подтвердил отмену задания." if kind=="cancel" else "Состояние задания: " + str(value["state"]))
        elif kind == "export":
            job_id,destination,data,digest=value
            selected=self._list.selection()
            if selected and selected[0]==job_id and self._active():
                try:
                    export_verified_png(destination,data,digest)
                    self._status.set("Проверенное изображение сохранено в новый PNG.")
                except FileExistsError:
                    self._status.set("Файл уже существует. Выбери другое имя; ничего не перезаписано.")
                except (OSError,ValueError):
                    self._status.set("Не удалось сохранить PNG. Проверь выбранный путь.")
            else:self._status.set("Выбор изменился. Файл не сохранён.")
        elif kind == "asset":
            selected = self._list.selection()
            if selected and selected[0] == value[0]:
                try:
                    photo = tk.PhotoImage(master=self, data=base64.b64encode(value[1]), format="png")
                    factor=preview_subsample(photo.width(),photo.height())
                    self._original_photo=photo
                    self._asset_job=value[0]
                    self._photo=photo.subsample(factor)
                    self._preview.configure(image=self._photo)
                    self._status.set("Изображение проверено и загружено из Core.")
                except (tk.TclError,ValueError):
                    self._clear_preview()
                    self._status.set("Не удалось отобразить PNG.")
        self._older.configure(state="normal" if self._next_cursor else "disabled")
        self._draft_controls()
        if kind not in {"asset","export"}:
            self._selection_changed()
        else:
            selected = self._list.selection()
            job = self._jobs.get(selected[0]) if selected else None
            self._view.configure(state="normal" if job and job.get("state") == "completed" else "disabled")
            self._original.configure(state="normal" if selected and selected[0]==self._asset_job and self._original_photo is not None else "disabled")
            self._export.configure(state="normal" if job and job.get("state") == "completed" else "disabled")
            self._poll.configure(state="normal" if job and job.get("state") not in {"completed", "failed", "cancelled"} else "disabled")
            self._cancel.configure(state="normal" if job and job.get("state")=="queued" and job["job_id"] not in self._cancel_unknown else "disabled")
        if self._focus_pending is not None and not self._busy:
            pending=self._focus_pending;self._focus_pending=None
            self.focus_job(pending)
        self.after(75, self._drain)
