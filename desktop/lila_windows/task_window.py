"""Task controls for the existing authenticated Core connection."""

import json
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from uuid import uuid4

from .client import LilaApiError, TASK_PAGE_SIZE


_STATES = {
    "created": "Создана", "planning": "Планируется", "planned": "План готов",
    "awaiting_approval": "Ждёт подтверждения", "queued": "В очереди", "running": "Выполняется",
    "paused": "На паузе", "verifying": "Проверяется", "completed": "Завершена",
    "failed": "Ошибка", "cancelled": "Отменена", "interrupted": "Прервана",
    "outcome_unknown": "Исход неизвестен",
}
_ACTIVE = {"created", "planning", "queued", "running", "verifying", "interrupted"}
_CHECKS = {
    "Каталог": "directory", "Обычный файл": "regular_file",
    "Контрольная сумма SHA-256": "sha256", "Проверка Python, код выхода 0": "exit_zero",
    "Создан пустой файл": "created_empty_file", "Git HEAD": "git_head", "Статус Git": "git_status",
    "Проверка изменений Git": "git_diff",
    "Сборка Python-проекта": "project_build", "Тесты Python-проекта": "project_tests",
}
_PROJECT_CHECKS = {"project_build", "project_tests"}
_A2_CHECKS = {"exit_zero", "created_empty_file"} | _PROJECT_CHECKS
_ACTIONS = {
    "approve": ("Подтвердить план", {"awaiting_approval"}),
    "reject": ("Отклонить", {"awaiting_approval"}),
    "revoke": ("Отозвать разрешение", {"queued", "running", "paused"}),
    "pause": ("Пауза", {"queued", "running"}),
    "resume": ("Продолжить", {"paused"}),
    "replan": ("Перепланировать", {"planned", "awaiting_approval", "failed"}),
    "cancel": ("Отменить задачу", _ACTIVE | {"planned", "awaiting_approval", "paused"}),
}


def _label(state):
    return _STATES.get(state, state)


class TaskWindow(tk.Toplevel):
    def __init__(self, parent, client, conversation_id):
        super().__init__(parent, background="#151923")
        self.title("Задачи Лилы")
        self.geometry("920x620")
        self.minsize(720, 500)
        self.client = client
        self.conversation_id = conversation_id
        self.workspaces = None
        self.check_types = []
        self.records = {}
        self.cursor = None
        self.cursor_stack = []
        self.next_cursor = None
        self.selected_id = None
        self.selected = None
        self.dialog = None
        self._schedule = None
        self._work = queue.Queue()
        self._busy = False
        self._closed = False
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        toolbar = ttk.Frame(self, padding=(12, 8))
        toolbar.pack(fill="x")
        self.create_button = ttk.Button(toolbar, text="Новая задача", command=self._new)
        self.create_button.pack(side="left")
        self.refresh_button = ttk.Button(toolbar, text="Обновить", command=self.refresh)
        self.refresh_button.pack(side="left", padx=6)
        self.previous_button = ttk.Button(toolbar, text="Предыдущие", command=self._previous)
        self.next_button = ttk.Button(toolbar, text="Следующие", command=self._next)
        self.next_button.pack(side="right")
        self.previous_button.pack(side="right", padx=6)

        panes = ttk.Panedwindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=12)
        first = ttk.Frame(panes)
        self.listing = ttk.Treeview(first, columns=("state",), show="tree headings", selectmode="browse")
        self.listing.heading("#0", text="Задача")
        self.listing.column("#0", minwidth=120, width=166)
        self.listing.heading("state", text="Статус")
        self.listing.column("state", minwidth=105, width=118, stretch=False)
        self.listing.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(first, command=self.listing.yview)
        scroll.pack(side="right", fill="y")
        self.listing.configure(yscrollcommand=scroll.set)
        self.listing.bind("<<TreeviewSelect>>", self._choose)
        panes.add(first, weight=1)
        self.details = ScrolledText(
            panes, background="#202634", foreground="#edf1f8", wrap="word",
            font=("Segoe UI", 10), state="disabled", padx=10, pady=8,
        )
        panes.add(self.details, weight=3)

        controls = ttk.Frame(self, padding=(12, 8))
        controls.pack(fill="x")
        self.action_buttons = {}
        for index, (action, (label, _)) in enumerate(_ACTIONS.items()):
            button = ttk.Button(controls, text=label, command=lambda name=action: self._action(name))
            button.grid(row=index // 4, column=index % 4, sticky="ew", padx=(0, 5), pady=2)
            self.action_buttons[action] = button
        self.events_button = ttk.Button(controls, text="Журнал", command=self._show_events)
        self.events_button.grid(row=1, column=3, sticky="ew", pady=2)
        self.status = tk.StringVar(value="Подключаемся к задачам Core…")
        ttk.Label(self, textvariable=self.status, wraplength=680, padding=(12, 0, 12, 8)).pack(fill="x")
        self._configure_controls()
        self._request(self._load_initial, self._ready)

    def destroy(self):
        self._closed = True
        if self._schedule is not None:
            self.after_cancel(self._schedule)
        super().destroy()

    def _load_initial(self):
        checks = [check for check in _CHECKS.values() if check not in _PROJECT_CHECKS]
        try:
            workspaces = self.client.list_task_workspaces()
        except LilaApiError as error:
            if error.status not in {403, 404, 503}:
                raise
            workspaces = None
        if workspaces is not None:
            try:
                checks = self.client.list_task_checks()
            except LilaApiError as error:
                if error.status != 404:
                    raise
        return workspaces, checks, self.client.list_tasks()

    def _ready(self, result):
        self.workspaces, self.check_types, records = result
        self._render_page(records)
        if self.workspaces is None:
            self.status.set("Запуск задач недоступен для этого подключения к Core.")

    def _request(self, action, callback, on_error=None):
        if self._busy or self._closed:
            return False
        self._busy = True
        self._configure_controls()

        def worker():
            try:
                self._work.put((callback, action(), None, on_error))
            except Exception as error:
                self._work.put((callback, None, error, on_error))

        threading.Thread(target=worker, daemon=True).start()
        self._schedule = self.after(40, self._drain)
        return True

    def _drain(self):
        self._schedule = None
        try:
            callback, result, error, on_error = self._work.get_nowait()
        except queue.Empty:
            self._schedule = self.after(40, self._drain)
            return
        self._busy = False
        if error is None:
            self.status.set("")
            callback(result)
        else:
            if on_error:
                on_error()
            if isinstance(error, LilaApiError) and error.status == 409:
                self.status.set("Состояние изменилось. Обновляю задачу, проверь план перед повтором.")
                self.after_idle(self._poll)
            else:
                self.status.set(error.detail[:300] if isinstance(error, LilaApiError) else (
                    "Не удалось выполнить запрос к задачам Core."
                ))
        self._configure_controls()
        if not self._busy and self.selected and self.selected["state"] in _ACTIVE:
            self._schedule = self.after(1800, self._poll)

    def _configure_controls(self):
        state = self.selected["state"] if self.selected else ""
        for action, button in self.action_buttons.items():
            button.configure(state="normal" if not self._busy and state in _ACTIONS[action][1] else "disabled")
        self.create_button.configure(state="normal" if not self._busy and self.workspaces is not None else "disabled")
        self.refresh_button.configure(state="disabled" if self._busy else "normal")
        self.previous_button.configure(state="normal" if not self._busy and self.cursor_stack else "disabled")
        self.next_button.configure(state="normal" if not self._busy and self.next_cursor else "disabled")
        self.events_button.configure(state="normal" if not self._busy and self.selected else "disabled")
        self.listing.state(["disabled"] if self._busy else ["!disabled"])

    def _cancel_timer(self):
        if self._schedule is not None and not self._busy:
            self.after_cancel(self._schedule)
            self._schedule = None

    def refresh(self):
        self._cancel_timer()
        if self.workspaces is None and self.cursor is None:
            self._request(self._load_initial, self._ready)
        else:
            cursor = self.cursor
            self._request(lambda: self.client.list_tasks(cursor=cursor), self._render_page)

    def _next(self):
        if self.next_cursor:
            self.cursor_stack.append(self.cursor)
            self.cursor = self.next_cursor
            self.refresh()

    def _previous(self):
        if self.cursor_stack:
            self.cursor = self.cursor_stack.pop()
            self.refresh()

    def _render_page(self, records):
        self.next_cursor = records[-1]["task_id"] if len(records) == TASK_PAGE_SIZE else None
        for item in self.listing.get_children():
            self.listing.delete(item)
        self.records = {item["task_id"]: item for item in records}
        for item in records:
            self._put_row(item)
        if self.selected_id in self.records:
            self._display(self.records[self.selected_id])
        elif records:
            self._display(records[0])
        else:
            self.selected_id = self.selected = None
            self._write("Задач пока нет.")

    def _put_row(self, item):
        key = item["task_id"]
        title = item.get("goal", {}).get("objective", key).replace("\n", " ")[:120]
        fields = {"text": title, "values": (_label(item["state"]),)}
        if self.listing.exists(key):
            self.listing.item(key, **fields)
        else:
            self.listing.insert("", "end", iid=key, **fields)

    def _write(self, text):
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", text)
        self.details.configure(state="disabled")

    def _display(self, item):
        if self.selected and item["task_id"] == self.selected_id and item["revision"] < self.selected["revision"]:
            return
        self.selected = item
        self.selected_id = item["task_id"]
        self.records[self.selected_id] = item
        self._put_row(item)
        if self.listing.selection() != (self.selected_id,):
            self.listing.selection_set(self.selected_id)
        plan = item.get("plan") or {}
        goal = item.get("goal") or {}
        lines = [
            f"{_label(item['state'])} · ревизия {item['revision']}", goal.get("objective", ""),
            f"Область: {goal.get('workspace_id') or '—'} · Уровень: {goal.get('autonomy', '—')}",
        ]
        if goal.get("deliverables"):
            lines.extend(["", "Ожидаемый результат", *goal["deliverables"]])
        if goal.get("acceptance"):
            lines.extend(["", "Критерии владельца", *goal["acceptance"]])
        if goal.get("constraints"):
            lines.extend(["", "Ограничения владельца", *goal["constraints"]])
        if plan:
            lines.extend(["", f"План v{plan['revision']} · {plan['digest']}"])
            if item.get("project_image_id"):
                lines.append(f"Изолированный образ: {item['project_image_id']}")
            lines.extend(_plan_lines(plan))
        if item.get("active_step"):
            lines.extend(["", f"Текущий шаг: {item['active_step']}"])
        if item.get("checkpoints"):
            lines.extend(["", "Проверенные результаты"])
            for entry in item["checkpoints"]:
                observation = {key: value for key, value in entry["observation"].items() if value is not None}
                lines.append(f"{entry['step_id']} · {json.dumps(observation, ensure_ascii=False)}")
        if item.get("error_code"):
            lines.extend(["", f"Код Core: {item['error_code']}"])
            if item.get("last_observation"):
                observation = {key: value for key, value in item["last_observation"].items() if value is not None}
                lines.append(json.dumps(observation, ensure_ascii=False))
        self._write("\n".join(lines))
        self._configure_controls()

    def _choose(self, _event):
        selection = self.listing.selection()
        if not selection or selection[0] == self.selected_id or self._busy:
            return
        self._display(self.records[selection[0]])
        self._poll()

    def _poll(self):
        self._cancel_timer()
        if self.selected_id:
            task_id = self.selected_id
            self._request(lambda: self.client.get_task(task_id), self._display)

    def _action(self, action):
        if self._busy or self.selected is None:
            return
        task = self.selected
        plan = task.get("plan") or {}
        if action in {"approve", "reject", "revoke"}:
            if action == "approve":
                review = "\n".join([
                    f"Область: {task['goal']['workspace_id']}", f"План: {plan['digest']}",
                    *([f"Изолированный образ: {task['project_image_id']}"] if task.get("project_image_id") else []),
                    "Срок разрешения: 120 секунд.", "", *_plan_lines(plan),
                ])
                if not messagebox.askyesno("Подтвердить точный план Core", review, parent=self):
                    return
            request = lambda: self.client.review_task(task["task_id"], task["revision"], plan["digest"], action)
        else:
            request = lambda: self.client.control_task(task["task_id"], task["revision"], action)
        self._cancel_timer()
        self._request(request, self._display)

    def _show_events(self):
        task_id = self.selected_id
        self._cancel_timer()
        self._request(lambda: self.client.list_task_events(task_id), self._render_events)

    def _render_events(self, events):
        window = tk.Toplevel(self, background="#151923")
        window.title("Журнал задачи")
        window.geometry("640x410")
        log = ScrolledText(window, wrap="word", background="#202634", foreground="#edf1f8")
        log.pack(fill="both", expand=True, padx=10, pady=10)
        after = [0]
        task_id = self.selected_id

        def append(items):
            log.configure(state="normal")
            for item in items:
                extra = " · ".join(filter(None, [item.get("active_step"), item.get("error_code")]))
                log.insert("end", f"#{item['revision']} · {_label(item['state'])}" + (f" · {extra}" if extra else "") + "\n")
                after[0] = item["revision"]
            log.configure(state="disabled")
            more.configure(state="normal" if len(items) == TASK_PAGE_SIZE else "disabled")

        more = ttk.Button(window, text="Следующие события", command=lambda: self._event_page(task_id, after[0], window, append))
        more.pack(pady=(0, 10))
        append(events)

    def _event_page(self, task_id, after, window, append):
        self._cancel_timer()
        self._request(lambda: self.client.list_task_events(task_id, after=after),
                      lambda items: append(items) if window.winfo_exists() else None)

    def _new(self):
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        self.dialog = NewTaskDialog(self, self.workspaces, self.check_types)

    def submit(self, dialog, payload, request_key):
        self._cancel_timer()

        def created(result):
            if dialog.winfo_exists():
                dialog.destroy()
            self._display(result)

        self._request(lambda: self.client.create_task(payload, request_key), created, dialog.ready)


def _plan_lines(plan):
    return [
        f"{step['id']} · {step['tool_id']} v{step['tool_version']} · "
        f"{json.dumps(step['arguments'], ensure_ascii=True)} · {step['verification']} · "
        f"до {step['timeout_seconds']} с, повторы: {step.get('retry_limit', 0)}"
        + (f" · после {', '.join(step['dependencies'])}" if step.get("dependencies") else "")
        for step in plan["steps"]
    ]


class NewTaskDialog(tk.Toplevel):
    def __init__(self, parent, workspaces, available_checks):
        super().__init__(parent, background="#151923")
        self.parent = parent
        self.title("Новая задача")
        self.transient(parent)
        self.resizable(True, False)
        self.draft = None
        self.request_key = None
        self.objective = tk.StringVar()
        self.deliverable = tk.StringVar()
        self.workspace = tk.StringVar(value=workspaces[0] if workspaces else "")
        self.autonomy = tk.StringVar(value="A1" if workspaces else "A0")
        self.remember = tk.BooleanVar()
        self.error = tk.StringVar()
        self.check_labels = tuple(label for label, check in _CHECKS.items() if check in available_checks)
        fields = ttk.Frame(self, padding=12)
        fields.pack(fill="x")
        fields.columnconfigure(1, weight=1)
        for index, (label, variable) in enumerate((("Цель", self.objective), ("Что получить", self.deliverable))):
            ttk.Label(fields, text=label).grid(row=index, column=0, sticky="w", pady=3)
            field = ttk.Entry(fields, width=58, textvariable=variable)
            field.grid(row=index, column=1, sticky="ew", padx=(8, 0), pady=3)
            if index == 0:
                field.focus_set()
        for index, (label, variable, values) in enumerate((
            ("Рабочая область", self.workspace, workspaces),
            ("Режим", self.autonomy, ("A0", "A1", "A2") if workspaces else ("A0",)),
        ), start=2):
            ttk.Label(fields, text=label).grid(row=index, column=0, sticky="w", pady=3)
            ttk.Combobox(fields, textvariable=variable, values=values, state="readonly").grid(
                row=index, column=1, sticky="ew", padx=(8, 0), pady=3,
            )
        ttk.Label(fields, text="A0 — план · A1 — просмотр · A2 — разрешённые действия").grid(
            row=4, column=1, sticky="w", padx=(8, 0),
        )
        self.checks = ttk.LabelFrame(fields, text="Проверки результата", padding=8)
        self.checks.grid(row=5, column=0, columnspan=2, sticky="ew", pady=8)
        self.rows = []
        for column, title in enumerate(("Путь в рабочей области", "Что проверить", "Ожидаемый SHA-256")):
            ttk.Label(self.checks, text=title).grid(row=0, column=column, sticky="w", padx=3)
        actions = ttk.Frame(fields)
        actions.grid(row=6, column=0, columnspan=2, sticky="ew")
        self.add_button = ttk.Button(actions, text="Добавить проверку", command=self.add_check)
        self.add_button.pack(side="left", padx=(0, 6))
        self.remove_button = ttk.Button(actions, text="Убрать последнюю", command=self._remove_check)
        self.remove_button.pack(side="left")
        ttk.Checkbutton(fields, text="Сохранить проверенный итог в памяти", variable=self.remember).grid(
            row=7, column=0, columnspan=2, sticky="w", pady=8,
        )
        ttk.Label(fields, textvariable=self.error, wraplength=560).grid(row=8, column=0, columnspan=2, sticky="w")
        self.submit_button = ttk.Button(fields, text="Создать задачу", style="Send.TButton", command=self._submit)
        self.submit_button.grid(row=9, column=1, sticky="e", pady=(8, 0))
        self.add_check()

    def add_check(self):
        if len(self.rows) >= 8 or not self.check_labels:
            return
        path, check, sha = tk.StringVar(), tk.StringVar(value=self.check_labels[0]), tk.StringVar()
        row = len(self.rows) + 1
        widgets = (
            ttk.Entry(self.checks, width=23, textvariable=path),
            ttk.Combobox(self.checks, textvariable=check, values=self.check_labels, state="readonly", width=33),
            ttk.Entry(self.checks, width=24, textvariable=sha),
        )
        for index, widget in enumerate(widgets):
            widget.grid(row=row, column=index, padx=3, pady=3, sticky="ew")
        self.rows.append((path, check, sha, widgets))

    def _remove_check(self):
        if self.rows:
            for widget in self.rows.pop()[3]:
                widget.destroy()

    def ready(self):
        if self.winfo_exists():
            self.submit_button.configure(state="normal")
            self.error.set("Запрос не подтверждён. Повтор без правок использует тот же ключ.")

    def _submit(self):
        objective, deliverable = self.objective.get().strip(), self.deliverable.get().strip()
        if not (1 <= len(objective) <= 2048 and 1 <= len(deliverable) <= 512):
            self.error.set("Укажи цель до 2048 символов и результат до 512 символов.")
            return
        evidence, acceptance = [], []
        for path, check, sha, _ in self.rows:
            path, label, sha = path.get().strip(), check.get(), sha.get().strip().lower()
            if not path and not sha:
                continue
            if not path or len(path) > 240 or (sha and (
                _CHECKS[label] != "sha256" or len(sha) != 64 or any(char not in "0123456789abcdef" for char in sha)
            )):
                self.error.set("Укажи относительный путь и, если нужна, контрольную сумму из 64 hex-символов.")
                return
            evidence.append({"path": path, "check": _CHECKS[label], **({"expected_sha256": sha} if sha else {})})
            acceptance.append(f"{label} · {path}")
        if self.autonomy.get() != "A0" and not evidence:
            self.error.set("Для выполнения нужна хотя бы одна проверка результата. Для корня укажи точку.")
            return
        if self.autonomy.get() != "A2" and any(item["check"] in _A2_CHECKS for item in evidence):
            self.error.set("Для выбранных проверок нужен режим A2.")
            return
        if any(item["check"] in _PROJECT_CHECKS and item["path"] != "." for item in evidence):
            self.error.set("Для сборки и тестов проекта укажи точку.")
            return
        if self.parent._busy:
            self.error.set("Подожди ответа Core и повтори отправку.")
            return
        payload = {
            "objective": objective, "deliverables": [deliverable], "autonomy": self.autonomy.get(),
            "workspace_id": self.workspace.get() or None, "conversation_id": self.parent.conversation_id,
            "acceptance": acceptance or ["Core подготовил план"], "evidence": evidence,
            "remember_verified_outcome": self.remember.get(),
        }
        if payload != self.draft:
            self.draft, self.request_key = payload, str(uuid4())
        self.error.set("")
        self.submit_button.configure(state="disabled")
        self.parent.submit(self, payload, self.request_key)
