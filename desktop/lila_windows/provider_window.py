"""Owner-scoped text provider management via Core, no direct provider calls."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from .client import LilaApiError


class ProviderSettingsWindow(tk.Toplevel):
    def __init__(self,parent,scope,current,on_selected):
        super().__init__(parent)
        self.scope,self.current,self.on_selected=scope,current,on_selected
        self.title("Провайдеры текстовых моделей Core")
        self.geometry("760x590");self.transient(parent);self.grab_set()
        self.protocol("WM_DELETE_WINDOW",self._close)
        self.events=queue.Queue();self.busy=False;self.rows={}
        self.status=tk.StringVar(value="Читаю каталог Core…")
        self.list=ttk.Treeview(self,columns=("type","model","enabled"),height=7,selectmode="browse")
        for column,title in (("#0","ID"),("type","Тип"),("model","Модель"),("enabled","Активен")):
            self.list.heading(column,text=title)
        self.list.column("#0",width=140);self.list.column("type",width=90);self.list.column("enabled",width=70)
        self.list.pack(fill="x",padx=12,pady=8)
        self.list.bind("<<TreeviewSelect>>",lambda _event:self._edit_selected())
        form=ttk.Frame(self);form.pack(fill="x",padx=12);form.columnconfigure(1,weight=1)
        self.identifier=tk.StringVar();self.provider_type=tk.StringVar(value="local")
        self.endpoint=tk.StringVar();self.model=tk.StringVar();self.key=tk.StringVar()
        self.timeout=tk.StringVar(value="30");self.enabled=tk.BooleanVar(value=True);self.clear_key=tk.BooleanVar()
        self.create=True
        for row,(label,var) in enumerate((("ID",self.identifier),("Тип",self.provider_type),("Endpoint модели",self.endpoint),("Модель",self.model),("Новый API key",self.key),("Timeout, сек.",self.timeout))):
            ttk.Label(form,text=label).grid(row=row,column=0,sticky="w")
            if row==1:entry=ttk.Combobox(form,textvariable=var,values=("local","cloud"),state="readonly")
            else:entry=ttk.Entry(form,textvariable=var,show="•" if row==4 else "")
            entry.grid(row=row,column=1,sticky="ew",pady=3)
            if row==0:self.id_entry=entry
        ttk.Checkbutton(form,text="Активирован",variable=self.enabled).grid(row=6,column=1,sticky="w")
        ttk.Checkbutton(form,text="Явно удалить сохранённый ключ",variable=self.clear_key).grid(row=7,column=1,sticky="w")
        self.key_hint=ttk.Label(self,text="Адрес модели при редактировании вводится заново. Ключ не возвращается.")
        self.key_hint.pack(fill="x",padx=12)
        buttons=ttk.Frame(self);buttons.pack(fill="x",padx=12,pady=8)
        self.buttons=[]
        for label,callback in (("Добавить",self._new),("Сохранить",self._save),("Проверить список моделей",self._probe),
            ("Выбрать для чата",self._select),("Удалить",self._delete),("Обновить",self._reload)):
            button=ttk.Button(buttons,text=label,command=callback);button.pack(side="left",padx=2);self.buttons.append(button)
        ttk.Label(self,textvariable=self.status,wraplength=730).pack(fill="x",padx=12,pady=8)
        self._reload();self.after(75,self._drain)

    def _active(self):return self.scope.matches(*self.current())

    def _close(self):
        if not self.busy:self.destroy()

    def _start(self,kind,action):
        if self.busy or not self._active():return
        self.busy=True
        for button in self.buttons:button.configure(state="disabled")
        def work():
            try:self.events.put((kind,action(),None))
            except LilaApiError as e:self.events.put((kind,None,e.detail))
            except ValueError as e:self.events.put((kind,None,str(e)))
            except Exception:self.events.put((kind,None,"Запрос к Core не выполнен."))
        threading.Thread(target=work,daemon=True).start()

    def _reload(self):self._start("list",self.scope.client.list_provider_settings)

    def _new(self):
        if self.busy:return
        self.create=True;self.list.selection_remove(*self.list.selection())
        self.id_entry.configure(state="normal");self.identifier.set("");self.provider_type.set("local")
        self.endpoint.set("");self.model.set("");self.key.set("");self.clear_key.set(False)
        self.timeout.set("30");self.enabled.set(True);self.id_entry.focus_set()
        self.status.set("Заполни новый провайдер и сохрани настройки.")

    def _selected(self):
        selected=self.list.selection()
        return self.rows.get(selected[0]) if selected else None

    def _edit_selected(self):
        row=self._selected()
        if not row or self.busy:return
        self.create=False;self.id_entry.configure(state="normal");self.identifier.set(row["provider_id"])
        self.id_entry.configure(state="readonly");self.provider_type.set(row["provider_type"]);self.model.set(row["model_id"])
        self.timeout.set(str(row["timeout_seconds"]));self.enabled.set(row["enabled"]);self.endpoint.set("");self.key.set("");self.clear_key.set(False)
        self.key_hint.configure(text=("Ключ сохранён." if row["has_api_key"] else "Ключ не задан.")+
            " Введи адрес заново. При смене адреса старый ключ не переносится без явного решения.")

    def _save(self):
        if not self._active() or self.busy:return
        try:timeout=float(self.timeout.get())
        except ValueError:self.status.set("Укажи timeout от 1 до 120 секунд.");return
        identifier,kind,endpoint,model=self.identifier.get().strip(),self.provider_type.get(),self.endpoint.get().strip(),self.model.get().strip()
        key=self.key.get().strip() or None
        enabled,clear,create=self.enabled.get(),self.clear_key.get(),self.create
        self.key.set("")
        self.status.set("Сохраняю конфигурацию Core…")
        self._start("save",lambda:self.scope.client.save_text_provider(identifier,kind,endpoint,model,
                    api_key=key,clear_api_key=clear,timeout_seconds=timeout,enabled=enabled,create=create))

    def _probe(self):
        row=self._selected()
        if row:
            self.status.set("Запрашиваю список моделей; тест генерации не запускаю…")
            self._start("probe",lambda:self.scope.client.probe_text_provider(row["provider_id"]))

    def _select(self):
        row=self._selected()
        if not row or not row["enabled"] or not self._active():return
        def choose():
            self.scope.client.select_text_provider_for_chat(self.scope.conversation_id,row["provider_id"],row["model_id"])
            return row
        self._start("select",choose)

    def _delete(self):
        row=self._selected()
        if row and self._active() and messagebox.askyesno("Удалить провайдера?",f"Удалить {row['provider_id']} из каталога Core? История чата остаётся.",parent=self):
            if self._active():self._start("delete",lambda:self.scope.client.delete_text_provider(row["provider_id"]))

    def _drain(self):
        if not self._active():self.destroy();return
        try:kind,value,error=self.events.get_nowait()
        except queue.Empty:self.after(75,self._drain);return
        self.busy=False
        for button in self.buttons:button.configure(state="normal")
        if error:self.status.set(error)
        elif kind=="list":
            self.list.delete(*self.list.get_children());self.rows={row["provider_id"]:row for row in value}
            for identifier,row in self.rows.items():
                self.list.insert("","end",iid=identifier,text=identifier,values=(row["provider_type"],row["model_id"],"да" if row["enabled"] else "нет"))
            self.status.set(f"Провайдеров: {len(self.rows)}")
        elif kind in {"save","delete"}:
            self.status.set("Core подтвердил изменение.");self._reload()
        elif kind=="probe":
            self.status.set(("Связь подтверждена." if value.get("connection_reachable") else "Связь не подтверждена.")+
              " Модели: "+", ".join(value["model_ids"][:12]))
        elif kind=="select":
            self.on_selected(value)
            self.status.set("Core подтвердил модель для текущего чата.")
        self.after(75,self._drain)
