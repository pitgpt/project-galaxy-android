"""Owner-scoped ComfyUI configuration via Core, not direct engine access."""
from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
from tkinter import ttk, simpledialog
from tkinter.scrolledtext import ScrolledText

from .client import LilaApiError


def sdxl_config(checkpoint: str) -> dict:
    checkpoint=checkpoint.strip()
    if (not checkpoint or len(checkpoint)>255 or "\\" in checkpoint or ":" in checkpoint or
            any(not part.strip() or part in {".", ".."} for part in checkpoint.split("/")) or
            any(ord(c)<32 or ord(c)==127 for c in checkpoint)):
        raise ValueError("Укажи название checkpoint из ComfyUI.")
    graph = {
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": checkpoint}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["4", 1]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["4", 1]}},
        "7": {"class_type": "EmptyLatentImage", "inputs": {"width": 1024, "height": 1024, "batch_size": 1}},
        "3": {"class_type": "KSampler", "inputs": {
            "seed": 0, "steps": 30, "cfg": 5.5, "sampler_name": "dpmpp_2m",
            "scheduler": "karras", "denoise": 1.0, "model": ["4", 0],
            "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0]}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": "lila"}},
    }
    def mapping(node, name): return {"node_id": node, "input_name": name}
    return {"workflow_id":"lila.sdxl.v1","workflow_json":json.dumps(graph,separators=(",",":")),
            "positive_prompt":mapping("5","text"),"negative_prompt":mapping("6","text"),
            "width":mapping("7","width"),"height":mapping("7","height"),"seed":mapping("3","seed")}


class ImageProviderSettingsWindow(tk.Toplevel):
    def __init__(self,parent,scope,current):
        super().__init__(parent)
        self.scope,self.current=scope,current
        self.title("Настройки ComfyUI в Core")
        self.geometry("680x620")
        self.transient(parent)
        self.events=queue.Queue()
        self.busy=False
        self.endpoint=tk.StringVar(value="http://127.0.0.1:8188")
        self.token=tk.StringVar()
        self.clear_token=tk.BooleanVar(value=False)
        self.timeout=tk.StringVar(value="30")
        self.status=tk.StringVar(value="Читаю настройки Core…")
        self.has_token=tk.StringVar(value="")
        form=ttk.Frame(self)
        form.pack(fill="x",padx=12,pady=8)
        form.columnconfigure(1,weight=1)
        for row,(label,var) in enumerate((("Адрес ComfyUI в сети Core",self.endpoint),("Новый ключ (необязательно)",self.token),("Timeout, секунд",self.timeout))):
            ttk.Label(form,text=label).grid(row=row,column=0,sticky="w")
            ttk.Entry(form,textvariable=var,show="•" if row==1 else "").grid(row=row,column=1,sticky="ew",pady=4)
        ttk.Label(form,textvariable=self.has_token).grid(row=3,column=1,sticky="w")
        ttk.Checkbutton(form,text="Удалить сохранённый ключ",variable=self.clear_token).grid(row=4,column=1,sticky="w")
        ttk.Label(self,text="Workflow JSON с mapping параметров Core").pack(anchor="w",padx=12)
        self.workflow=ScrolledText(self,height=14,wrap="word")
        self.workflow.pack(fill="both",expand=True,padx=12,pady=8)
        buttons=ttk.Frame(self);buttons.pack(fill="x",padx=12)
        self.reload=ttk.Button(buttons,text="Загрузить",command=self._load);self.reload.pack(side="left")
        self.template=ttk.Button(buttons,text="Шаблон SDXL",command=self._template);self.template.pack(side="left",padx=6)
        self.save=ttk.Button(buttons,text="Сохранить в Core",command=self._save);self.save.pack(side="left",padx=6)
        self.probe=ttk.Button(buttons,text="Проверить связь",command=self._probe);self.probe.pack(side="left")
        ttk.Label(self,textvariable=self.status,wraplength=640).pack(fill="x",padx=12,pady=8)
        self._load()
        self.after(75,self._drain)

    def _active(self):return self.scope.matches(*self.current())

    def _start(self,kind,operation):
        if self.busy or not self._active():return
        self.busy=True
        for button in (self.reload,self.template,self.save,self.probe):button.configure(state="disabled")
        def work():
            try:self.events.put((kind,operation(),None))
            except LilaApiError as e:self.events.put((kind,None,e.detail))
            except Exception:self.events.put((kind,None,"Не удалось выполнить запрос Core."))
        threading.Thread(target=work,daemon=True).start()

    def _load(self):
        self.status.set("Читаю настройки Core…")
        self._start("load",self.scope.client.get_image_provider_config)

    def _template(self):
        checkpoint=simpledialog.askstring("Шаблон SDXL","Название файла модели ComfyUI:",parent=self)
        if checkpoint is None or not self._active():return
        try:value=sdxl_config(checkpoint)
        except ValueError as exc:self.status.set(str(exc));return
        self.workflow.delete("1.0","end")
        self.workflow.insert("1.0",json.dumps(value,ensure_ascii=False,indent=2))
        self.status.set("Шаблон подготовлен. Сохранение не выполнялось.")

    def _save(self):
        if not self._active():return
        try:
            raw=self.workflow.get("1.0","end-1c")
            if len(raw.encode("utf-8"))>1024*1024:raise ValueError("Workflow слишком велик.")
            workflow=json.loads(raw)
            if not isinstance(workflow,dict):raise ValueError("Нужен JSON-объект workflow.")
            timeout=float(self.timeout.get())
        except (ValueError,json.JSONDecodeError):
            self.status.set("Проверь JSON workflow и timeout.");return
        endpoint=self.endpoint.get().strip()
        token=self.token.get().strip() or None
        clear=self.clear_token.get()
        if token and clear:
            self.status.set("Выбери замену или удаление ключа, не оба действия.");return
        self.token.set("")
        self.status.set("Сохраняю конфигурацию в Core…")
        self._start("save",lambda:self.scope.client.save_image_provider_config(endpoint,workflow,bearer_token=token,clear_bearer_token=clear,timeout_seconds=timeout))

    def _probe(self):
        self.status.set("Проверяю сохранённую конфигурацию; генерации не будет…")
        self._start("probe",self.scope.client.probe_image_provider)

    def _drain(self):
        if not self._active():self.destroy();return
        try:kind,value,error=self.events.get_nowait()
        except queue.Empty:self.after(75,self._drain);return
        self.busy=False
        for button in (self.reload,self.template,self.save,self.probe):button.configure(state="normal")
        if error:self.status.set(error)
        elif kind=="load":
            self.endpoint.set(value.get("base_url") or "http://127.0.0.1:8188")
            self.timeout.set(str(value.get("timeout_seconds") or 30))
            self.workflow.delete("1.0","end")
            if value.get("workflow"):self.workflow.insert("1.0",json.dumps(value["workflow"],ensure_ascii=False,indent=2))
            self.clear_token.set(False);self.token.set("")
            self.has_token.set("Ключ сохранён в Core." if value["has_bearer_token"] else "Ключ не задан.")
            self.status.set("Настройки прочитаны." if value["configured"] else "Провайдер ещё не настроен.")
        elif kind=="save":
            self.clear_token.set(False)
            self.has_token.set("Ключ сохранён в Core." if value.get("has_bearer_token") else "Ключ не задан.")
            self.status.set("Core подтвердил сохранение. Можно проверить связь.")
        elif kind=="probe":
            self.status.set("ComfyUI доступен; генерация не запускалась." if value["connection_reachable"] else "Связь не подтверждена.")
        self.after(75,self._drain)
