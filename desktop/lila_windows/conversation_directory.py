"""Read-only recent conversation chooser; scoped to the current authenticated session."""
from __future__ import annotations

from datetime import datetime
import queue
import threading
import tkinter as tk
from tkinter import ttk

from .client import LilaApiError


class ConversationDirectoryWindow(tk.Toplevel):
    def __init__(self,parent,scope,current,main_chat,on_open):
        super().__init__(parent)
        self.scope,self.current,self.main_chat,self.on_open=scope,current,main_chat,on_open
        self.title("Диалоги Lila Core");self.geometry("640x450");self.transient(parent);self.grab_set()
        self.events=queue.Queue();self.rows={};self.offset=0;self.busy=False
        self.image_chats=tk.BooleanVar(value=False)
        self.mode_button=ttk.Checkbutton(self,text="Диалоги с заданиями изображений",variable=self.image_chats,command=self._refresh)
        self.mode_button.pack(padx=12,pady=8,anchor="w")
        self.list=ttk.Treeview(self,columns=("time",),selectmode="browse",height=11)
        self.list.heading("#0",text="Диалог");self.list.heading("time",text="Последняя активность")
        self.list.column("#0",width=270);self.list.column("time",width=270)
        self.list.pack(fill="both",expand=True,padx=12,pady=4)
        self.list.bind("<Double-1>",lambda _:self._open())
        actions=ttk.Frame(self);actions.pack(fill="x",padx=12,pady=8)
        self.open_button=ttk.Button(actions,text="Открыть",command=self._open);self.open_button.pack(side="left")
        self.more_button=ttk.Button(actions,text="Ещё",command=self._more);self.more_button.pack(side="left",padx=4)
        self.refresh_button=ttk.Button(actions,text="Обновить",command=self._refresh);self.refresh_button.pack(side="left")
        self.status=tk.StringVar()
        ttk.Label(self,textvariable=self.status,wraplength=600).pack(fill="x",padx=12,pady=4)
        self._refresh();self.after(75,self._drain)

    def _active(self):return self.scope.matches(*self.current())

    def _refresh(self):
        if self.busy or not self._active():return
        for item in self.list.get_children():self.list.delete(item)
        self.rows={}
        self.offset=0
        self._more()

    def _more(self):
        if self.busy or self.offset is None or not self._active():return
        offset=self.offset
        images=self.image_chats.get()
        self.mode_button.configure(state="disabled")
        self.busy=True;self.more_button.configure(state="disabled");self.refresh_button.configure(state="disabled")
        self.status.set("Читаю список Core…")
        def read():
            try:self.events.put((self.scope.client.list_conversations(offset=offset,image_chats=images),None))
            except LilaApiError as e:self.events.put((None,e.detail))
            except Exception:self.events.put((None,"Не удалось получить список диалогов."))
        threading.Thread(target=read,daemon=True).start()

    def _open(self):
        selected=self.list.selection()
        if not selected or not self._active():return
        identifier=self.rows.get(selected[0])
        if identifier is None:return
        self.destroy()
        self.on_open(identifier)

    def _drain(self):
        if not self._active():self.destroy();return
        try:value,error=self.events.get_nowait()
        except queue.Empty:self.after(75,self._drain);return
        self.busy=False;self.refresh_button.configure(state="normal");self.mode_button.configure(state="normal")
        if error:
            self.status.set(error)
        else:
            for row in value["conversations"]:
                identifier=row["conversation_id"]
                if identifier in self.rows.values():continue
                key=str(len(self.rows));self.rows[key]=identifier
                try:stamp=datetime.fromtimestamp(row["last_activity_epoch_millis"]/1000).strftime("%d.%m.%Y %H:%M")
                except (OverflowError,OSError,ValueError):stamp="—"
                name="Основной чат" if identifier==self.main_chat else "Чат "+identifier[:12]
                self.list.insert("","end",iid=key,text=name,values=(stamp,))
            self.offset=value["next_offset"]
            self.status.set(f"Диалогов: {len(self.rows)}. " + ("Чаты с заданиями изображений." if self.image_chats.get() else "Чаты с сохранённым текстовым ответом."))
        self.more_button.configure(state="normal" if self.offset is not None else "disabled")
        self.after(75,self._drain)
