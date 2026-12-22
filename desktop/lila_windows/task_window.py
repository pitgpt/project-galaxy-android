"""Task controls for the existing authenticated Core connection."""

from collections import OrderedDict
import json
import queue
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText
from uuid import UUID, uuid4

from .client import LilaApiError, TASK_PAGE_SIZE


_STATES = {
    "created": "Создана", "planning": "Планируется", "planned": "План готов",
    "awaiting_approval": "Ждёт подтверждения", "queued": "В очереди", "running": "Выполняется",
    "paused": "На паузе", "verifying": "Проверяется", "completed": "Завершена",
    "failed": "Ошибка", "cancelled": "Отменена", "interrupted": "Прервана",
    "outcome_unknown": "Исход неизвестен",
}
_ACTIVE = {"created", "planning", "queued", "running", "verifying", "interrupted"}
_NOTIFICATION_OUTCOMES = {
    "completed": "Выполнена", "failed": "Завершилась ошибкой", "cancelled": "Отменена",
}
_WATCHABLE = _STATES.keys() - _NOTIFICATION_OUTCOMES.keys() - {"outcome_unknown"}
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


_TASK_SNAPSHOT_LIMIT = 120


def _remember_task_revision(view, item):
    """Keep only the latest observed revision, scoped to this authenticated window."""
    cache = getattr(view, "_latest_task_records", None)
    if cache is None:
        cache = view._latest_task_records = OrderedDict()
    task_id = item["task_id"]
    previous = cache.get(task_id)
    latest = previous if previous is not None and previous["revision"] > item["revision"] else item
    cache[task_id] = latest
    cache.move_to_end(task_id)
    if len(cache) > _TASK_SNAPSHOT_LIMIT:
        cache.popitem(last=False)
    return latest


class TaskWindow(tk.Toplevel):
    def __init__(self, parent, client, conversation_id, *, attach_report=None, attach_chat_lesson=None):
        super().__init__(parent, background="#151923")
        self.title("Задачи Лилы")
        self.geometry("920x620")
        self.minsize(720, 500)
        self.client = client
        self.conversation_id = conversation_id
        self.attach_report = attach_report
        self.attach_chat_lesson = attach_chat_lesson
        self.workspaces = None
        self.check_types = []
        self.records = {}
        self._latest_task_records = OrderedDict()
        self.cursor = None
        self.cursor_stack = []
        self.next_cursor = None
        self.selected_id = None
        self.selected = None
        self.dialog = None
        self.report_dialog = None
        self.chat_lesson_dialog = None
        self._schedule = None
        self._work = queue.Queue()
        self._busy = False
        self._closed = False
        self._watches = {}  # task_id -> (last observed revision, local notification title)
        self._hidden_for_watches = False
        self.protocol("WM_DELETE_WINDOW", self._close_window)

        toolbar = ttk.Frame(self, padding=(12, 8))
        toolbar.pack(fill="x")
        self.create_button = ttk.Button(toolbar, text="Новая задача", command=self._new)
        self.create_button.pack(side="left")
        self.refresh_button = ttk.Button(toolbar, text="Обновить", command=self.refresh)
        self.refresh_button.pack(side="left", padx=6)
        self.reports_button = ttk.Button(toolbar, text="Проверки отчётов", command=self._open_reports)
        self.reports_button.pack(side="left")
        self.chat_lessons_button = ttk.Button(toolbar, text="Уроки чата", command=self._open_chat_lessons)
        self.chat_lessons_button.pack(side="left", padx=6)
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
        self.experience_button=ttk.Button(controls,text="Опыт и рефлексия",command=self._show_experience)
        self.experience_button.grid(row=3,column=0,columnspan=4,sticky="ew",pady=2)
        self.notify_enabled = tk.BooleanVar(self, value=False)
        self.notify_button = ttk.Checkbutton(
            controls, text="Уведомить о завершении", variable=self.notify_enabled,
            command=self._toggle_notification,
        )
        self.notify_button.grid(row=2, column=0, columnspan=4, sticky="w", pady=2)
        self.status = tk.StringVar(value="Подключаемся к задачам Core…")
        ttk.Label(self, textvariable=self.status, wraplength=680, padding=(12, 0, 12, 8)).pack(fill="x")
        self._configure_controls()
        self._request(self._load_initial, self._ready)

    def _close_window(self):
        form = getattr(self, "dialog", None)
        keep_create = isinstance(form, NewTaskDialog) and form.winfo_exists() and form._unresolved_create()
        if not self._watches and not keep_create:
            self.destroy()
            return
        # Keep the existing poller and any unresolved create form alive.
        for child in self.winfo_children():
            if isinstance(child, tk.Toplevel):
                if keep_create and child is form:
                    child.withdraw()
                else:
                    child.destroy()
        self._hidden_for_watches = True
        self.withdraw()
        self._schedule_poll()

    def show(self):
        was_hidden = self._hidden_for_watches
        self._hidden_for_watches = False
        self.deiconify()
        self.lift()
        if was_hidden and not self._busy:
            self.refresh()

    def destroy(self):
        self._closed = True
        self._watches.clear()
        self._latest_task_records.clear()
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

    def _request_dialog(self, dialog, action, callback):
        def safe_action():
            try:
                return action(), None
            except (ValueError, LilaApiError) as error:
                return None, error.detail if isinstance(error, LilaApiError) else str(error)

        def done(outcome):
            if not dialog.winfo_exists():
                return
            result, error = outcome
            dialog.status.set(error or "")
            if error is None:
                callback(result)

        self._cancel_timer()
        if self._request(safe_action, done):
            dialog.status.set("Запрашиваю Core…")
        else:
            dialog.status.set("Дождись завершения текущего запроса.")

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
                on_error(error)
            if isinstance(error, LilaApiError) and error.status == 409:
                self.status.set("Состояние изменилось. Обновляю задачу, проверь план перед повтором.")
                self.after_idle(self._poll)
            else:
                self.status.set(error.detail[:300] if isinstance(error, LilaApiError) else (
                    "Не удалось выполнить запрос к задачам Core."
                ))
        self._configure_controls()
        self._schedule_poll()

    def _schedule_poll(self):
        if self._busy or self._closed:
            return
        self._cancel_timer()
        if self._watches or (not self._hidden_for_watches and self.selected
                             and self.selected["state"] in _ACTIVE):
            self._schedule = self.after(1800, self._poll)

    def _toggle_notification(self):
        item = self.selected
        if self._busy or not item or item["state"] not in _WATCHABLE:
            self._configure_controls()
            return
        task_id = item["task_id"]
        if self.notify_enabled.get():
            # Core has no independent title: objective is the task contents.
            # Never copy it (or the dialogue, evidence, error details) to a popup.
            default = f"Задача {task_id[:8]}"
            title = simpledialog.askstring(
                "Название уведомления", "Короткое название без секретов и содержимого задачи:",
                initialvalue=default, parent=self,
            )
            # The modal dialog runs the Tk loop; a poll may have changed the selection/state.
            if self._closed:
                return
            if (title is not None and self.selected_id == task_id and self.selected
                    and self.selected["state"] in _WATCHABLE):
                title = " ".join(title.split())[:80] or default
                self._watches[task_id] = (self.selected["revision"], title)
        else:
            self._watches.pop(task_id, None)
        self._configure_controls()
        self._schedule_poll()

    def _observe_notification(self, item):
        task_id = item["task_id"]
        watch = self._watches.get(task_id)
        if watch is None or item["revision"] <= watch[0]:
            return
        state = item["state"]
        if state in _NOTIFICATION_OUTCOMES:
            # Consume before presenting: repeated snapshots cannot duplicate it.
            del self._watches[task_id]
            self._show_completion(watch[1], _NOTIFICATION_OUTCOMES[state])
        elif state == "outcome_unknown":
            # Core cannot establish an outcome; never report it as success/failure.
            del self._watches[task_id]
        else:
            self._watches[task_id] = (item["revision"], watch[1])

    def _show_completion(self, title, outcome):
        popup = tk.Toplevel(self)
        popup.title("Задача Лилы")
        popup.resizable(False, False)
        popup.attributes("-topmost", True)
        ttk.Label(popup, text=title, wraplength=360, padding=(14, 12, 14, 4)).pack(fill="x")
        ttk.Label(popup, text=outcome, padding=(14, 0, 14, 8)).pack(fill="x")
        ttk.Button(popup, text="Закрыть", command=popup.destroy).pack(pady=(0, 12))

    def _configure_controls(self):
        state = self.selected["state"] if self.selected else ""
        for action, button in self.action_buttons.items():
            button.configure(state="normal" if not self._busy and state in _ACTIONS[action][1] else "disabled")
        self.create_button.configure(state="normal" if not self._busy and self.workspaces is not None else "disabled")
        self.refresh_button.configure(state="disabled" if self._busy else "normal")
        self.previous_button.configure(state="normal" if not self._busy and self.cursor_stack else "disabled")
        self.next_button.configure(state="normal" if not self._busy and self.next_cursor else "disabled")
        self.events_button.configure(state="normal" if not self._busy and self.selected else "disabled")
        if hasattr(self,"experience_button"):
            self.experience_button.configure(state="normal" if not self._busy and state in {
                "completed","failed","cancelled","interrupted","outcome_unknown"} else "disabled")
        self.reports_button.configure(state="disabled" if self._busy else "normal")
        self.chat_lessons_button.configure(state="disabled" if self._busy else "normal")
        self.listing.state(["disabled"] if self._busy else ["!disabled"])
        self.notify_enabled.set(self.selected_id in self._watches)
        self.notify_button.configure(state="normal" if not self._busy and state in _WATCHABLE else "disabled")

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
            self._move_page(self.next_cursor, [*self.cursor_stack, self.cursor])

    def _previous(self):
        if self.cursor_stack:
            self._move_page(self.cursor_stack[-1], self.cursor_stack[:-1])

    def _move_page(self, cursor, stack):
        if self._busy or self._closed:
            return
        self._cancel_timer()

        def apply(records):
            self.cursor = cursor
            self.cursor_stack = stack
            self._render_page(records)

        self._request(lambda: self.client.list_tasks(cursor=cursor), apply)

    def _render_page(self, records):
        self.next_cursor = records[-1]["task_id"] if len(records) == TASK_PAGE_SIZE else None
        # Apply revision monotonicity only to rows the current page actually returned.
        previous = dict(self.records)
        if self.selected is not None:
            current = previous.get(self.selected_id)
            if current is None or self.selected["revision"] > current["revision"]:
                previous[self.selected_id] = self.selected
        visible = []
        for item in records:
            prior = previous.get(item["task_id"])
            latest = prior if prior is not None and prior["revision"] > item["revision"] else item
            visible.append(_remember_task_revision(self, latest))
        records = visible
        for item in self.listing.get_children():
            self.listing.delete(item)
        self.records = {item["task_id"]: item for item in records}
        for item in records:
            self._observe_notification(item)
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
        item = _remember_task_revision(self, item)
        if self.selected and item["task_id"] == self.selected_id and item["revision"] < self.selected["revision"]:
            return
        self._observe_notification(item)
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
            f"Номер задачи: {item['task_id']}",
            f"Область: {goal.get('workspace_id') or '—'} · Уровень: {goal.get('autonomy', '—')}",
        ]
        if goal.get("deliverables"):
            lines.extend(["", "Ожидаемый результат", *goal["deliverables"]])
        if goal.get("acceptance"):
            lines.extend(["", "Критерии владельца", *goal["acceptance"]])
        expectations = _expectation_lines(goal)
        if expectations:
            lines.extend(["", *expectations])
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
        # Same authenticated GET and same worker/timer, even across pages.
        selected = None if self._hidden_for_watches else self.selected_id
        task_ids = tuple(dict.fromkeys(([selected] if selected else []) + list(self._watches)))
        if not task_ids:
            return

        def load():
            records, errors = [], []
            for task_id in task_ids:
                try:
                    records.append(self.client.get_task(task_id))
                except LilaApiError:
                    # One unavailable task must not prevent the others from updating.
                    errors.append(task_id)
            return records, errors

        def display(result):
            records, errors = result
            for item in records:
                item = _remember_task_revision(self, item)
                task_id = item["task_id"]
                if task_id == self.selected_id:
                    self._display(item)
                else:
                    self._observe_notification(item)
                    previous = self.records.get(task_id)
                    if previous is not None and item["revision"] >= previous["revision"]:
                        self.records[task_id] = item
                        self._put_row(item)
            if errors:
                self.status.set("Не удалось обновить некоторые задачи Core. Повторю запрос.")

        self._request(load, display)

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
                    *_expectation_lines(task["goal"]),
                    "Срок разрешения: 120 секунд.", "", *_plan_lines(plan),
                ])
                if not messagebox.askyesno("Подтвердить точный план Core", review, parent=self):
                    return
            request = lambda: self.client.review_task(task["task_id"], task["revision"], plan["digest"], action)
        else:
            request = lambda: self.client.control_task(task["task_id"], task["revision"], action)
        self._cancel_timer()
        self._request(request, self._display)

    def _show_experience(self):
        if self._busy or self.selected is None:return
        task=self.selected; session=self.client.session
        def display(review):
            if self.client.session!=session or self.selected_id!=task["task_id"] or self.selected["revision"]!=task["revision"]:return
            evidence=review["experience"];reflection=review["reflection"]
            lines=[f"Ревизия опыта: {evidence['source_revision']}",
                   {"verified":"Результат подтверждён","discrepancy":"Обнаружено расхождение",
                    "inconclusive":"Недостаточно свидетельств"}[evidence["assessment"]]]
            labels={"satisfied":"подтверждён","mismatch":"расхождение","not_observed":"не наблюдался"}
            for c in evidence["checks"]:
                lines.append(f"Критерий {c['criterion_index']+1} · {c['check']}: {labels[c['assessment']]}")
            if reflection is None:lines.append("Рефлексия ещё не зарегистрирована.")
            elif reflection["status"]=="cancelled":lines.append("Рефлексия отменена.")
            else:
                findings={"verified_outcome":"Итог проверен по свидетельствам","criterion_mismatch":"Критерий не совпал с наблюдением",
                    "missing_verification":"Не хватает проверки результата","cause_unconfirmed":"Причина не установлена"}
                lines.extend(findings[f] for f in reflection["findings"])
            messagebox.showinfo("Опыт и рефлексия Core","\n".join(lines),parent=self)
        self._cancel_timer()
        self._request(lambda:self.client.read_task_review(task),display)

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
            self.dialog.title("Новая задача" if self.dialog.conversation_id == self.conversation_id
                              else "Новая задача · предыдущий чат")
            self.dialog.deiconify()
            self.dialog.lift()
            return
        self.dialog = NewTaskDialog(self, self.workspaces, self.check_types)

    def _open_reports(self):
        if self.report_dialog is not None and self.report_dialog.winfo_exists():
            self.report_dialog.lift()
            return
        self.report_dialog = ReportReviewDialog(self, self.selected)

    def _open_chat_lessons(self):
        if self.chat_lesson_dialog is not None and self.chat_lesson_dialog.winfo_exists():
            self.chat_lesson_dialog.title("Уроки из исправлений" if self.chat_lesson_dialog.conversation_id == self.conversation_id
                                          else "Уроки из исправлений · предыдущий чат")
            self.chat_lesson_dialog.lift()
            return
        self.chat_lesson_dialog = ChatLessonDialog(self)

    def submit(self, dialog, payload, request_key):
        self._cancel_timer()

        def created(result):
            if dialog.winfo_exists():
                dialog.created()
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


def _expected_evidence(check, value):
    if not value:
        return {}
    if check == "sha256" and len(value) == 64:
        field = "expected_sha256"
    elif (check == "git_head" or check in _PROJECT_CHECKS) and len(value) == 40:
        field = "expected_git_commit"
    else:
        raise ValueError("Invalid expected revision or digest")
    if any(char not in "0123456789abcdef" for char in value):
        raise ValueError("Expected revision or digest must be hexadecimal")
    return {field: value}


def _expectation_lines(goal):
    lines = []
    for requirement in goal.get("evidence", ()):
        if requirement.get("expected_git_commit"):
            lines.append(f"{requirement['path']} · ожидаемый Git-коммит {requirement['expected_git_commit']}")
        if requirement.get("expected_sha256"):
            lines.append(f"{requirement['path']} · ожидаемый SHA-256 {requirement['expected_sha256']}")
    return lines


_REPORT_ASSESSMENTS = {
    "correct_revision": "Отчёт относится к запрошенному коммиту.",
    "wrong_revision": "Выбранный отчёт относится к другому коммиту.",
    "unverified_selection": "Выбор не подтверждён проверенным отчётом.",
    "eligible_not_chosen": "Подходящий отчёт найден, но не выбран.",
    "no_eligible": "Подходящего проверенного отчёта нет.",
}

_REPORT_MODE_LABELS = {"reported": "Зафиксированный выбор", "baseline": "Без урока", "lesson": "С уроком"}


def _outcome_lines(outcomes):
    if outcomes is None:
        return []
    lines = ["", "Сводка проверок по рабочей области"]
    for mode, label in _REPORT_MODE_LABELS.items():
        counts = outcomes["mode_counts"].get(mode, {})
        if counts:
            lines.append(label)
            for assessment, description in _REPORT_ASSESSMENTS.items():
                if assessment in counts:
                    lines.append(f"  {description} {counts[assessment]}")
    if len(lines) == 2:
        lines.append("Сохранённых исходов пока нет.")
    if outcomes.get("lesson_revisions"):
        revisions = ", ".join(str(item["revision"]) for item in outcomes["lesson_revisions"])
        lines.append(f"Применённые ревизии урока: {revisions}")
    return lines


class ReportReviewDialog(tk.Toplevel):
    def __init__(self, parent, task):
        super().__init__(parent)
        self.parent = parent
        self.client = parent.client
        self.conversation_id = parent.conversation_id
        self._report_session = self.client.session
        self.title("Проверки отчётов")
        self.geometry("720x470")
        self.columnconfigure(1, weight=1)
        self.rowconfigure(5, weight=1)
        goal = (task or {}).get("goal", {})
        self.workspace = tk.StringVar(value=goal.get("workspace_id") or "")
        self.commit = tk.StringVar(value=next((
            item["expected_git_commit"] for item in goal.get("evidence", ())
            if item.get("expected_git_commit")
        ), ""))
        self.candidates = tk.StringVar(value=(task or {}).get("task_id", ""))
        self.review_id = tk.StringVar()
        self.status = tk.StringVar()
        self.lesson = None
        self.review = None
        for row, (label, variable) in enumerate((
            ("Рабочая область", self.workspace), ("Git-коммит", self.commit),
            ("Номера задач через запятую", self.candidates), ("Номер проверки", self.review_id),
        )):
            ttk.Label(self, text=label).grid(row=row, column=0, padx=10, pady=4, sticky="w")
            ttk.Entry(self, textvariable=variable).grid(row=row, column=1, padx=10, pady=4, sticky="ew")
        self.copy_id_button = ttk.Button(self, text="Скопировать ID", command=self._copy_review_id, state="disabled")
        self.copy_id_button.grid(row=3, column=2, padx=(0, 10), sticky="e")
        actions = ttk.Frame(self)
        actions.grid(row=4, column=0, columnspan=3, sticky="ew", padx=10, pady=6)
        ttk.Button(actions, text="Подобрать отчёт", command=self._select).pack(side="left")
        ttk.Button(actions, text="Открыть проверку", command=self._open).pack(side="left", padx=6)
        self.revoke = ttk.Button(actions, text="Отозвать урок", command=self._revoke, state="disabled")
        self.revoke.pack(side="right")
        self.record = ttk.Button(actions, text="Зафиксировать ошибку выбора", command=self._record, state="disabled")
        self.record.pack(side="left")
        if self.parent.attach_report is not None:
            self.attach_button = ttk.Button(actions, text="В чат", command=self._attach, state="disabled")
            self.attach_button.pack(side="left", padx=6)
        else:
            self.attach_button = None
        self.details = ScrolledText(self, wrap="word", state="disabled", height=11)
        self.details.grid(row=5, column=0, columnspan=3, sticky="nsew", padx=10, pady=6)
        ttk.Label(self, textvariable=self.status, wraplength=670).grid(row=6, column=0, columnspan=3, sticky="w", padx=10)

    def _select(self):
        candidates = [value.strip() for value in self.candidates.get().split(",") if value.strip()]
        workspace, commit = self.workspace.get().strip(), self.commit.get().strip().lower()
        if not workspace or not 1 <= len(candidates) <= 16 or len(commit) != 40:
            self.status.set("Укажи рабочую область, полный Git-коммит и от 1 до 16 номеров задач.")
            return
        self._load(lambda: self.client.select_project_report(workspace, candidates, commit))

    def _open(self):
        try:
            identifier = str(UUID(self.review_id.get().strip()))
        except ValueError:
            self.status.set("Укажи номер проверки в формате UUID.")
            return
        self._load(lambda: self.client.get_project_report_review(identifier))

    def _load(self, fetch):
        def action():
            review = fetch()
            try:
                lesson = self.client.get_project_report_lesson(review["request"]["workspace_id"])
            except LilaApiError as error:
                if error.status != 404:
                    raise
                lesson = None
            try:
                outcomes = self.client.get_project_report_outcomes(review["request"]["workspace_id"])
            except LilaApiError as error:
                if error.status != 404:
                    raise
                outcomes = None
            return review, lesson, outcomes

        self._request(action, self._show)

    def _request(self, action, callback):
        self.parent._request_dialog(self, action, callback)

    def _show(self, result):
        review, self.lesson, outcomes = result
        self.review = review
        self.review_id.set(review["review_id"])
        self.copy_id_button.configure(state="normal")
        self.workspace.set(review["request"]["workspace_id"])
        self.commit.set(review["request"]["requested_commit"])
        lines = [_REPORT_ASSESSMENTS.get(review["assessment"], "Результат проверки неизвестен.")]
        if review.get("observed_commit"):
            lines.append(f"Коммит выбранного отчёта: {review['observed_commit']}")
        if review.get("lesson"):
            lines.append(f"Применённая ревизия урока: {review['lesson']['revision']}")
        if self.lesson:
            status = "отозван" if self.lesson["status"] == "deactivated" else "проверен"
            lines.append(f"Текущий урок: ревизия {self.lesson['revision']}, {status}.")
            if self.lesson["status"] == "validated" and self.lesson.get("available_for_use") is False:
                lines.append("Применение урока заблокировано до сверки журнала исключений.")
        self.revoke.configure(state="normal" if self.lesson and self.lesson["status"] == "validated" else "disabled")
        self.record.configure(state="normal" if (
            review["assessment"] == "wrong_revision" and review.get("eligible") and not self.lesson
        ) else "disabled")
        if self.attach_button is not None:
            self.attach_button.configure(state="normal")
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", "\n".join([*lines, *_outcome_lines(outcomes)]))
        self.details.configure(state="disabled")

    def _revoke(self):
        lesson = self.lesson
        if not lesson or lesson["status"] != "validated":
            return
        if not messagebox.askyesno(
            "Отозвать урок", f"Отозвать урок для области «{lesson['workspace_id']}»?", parent=self,
        ):
            return
        workspace, revision = lesson["workspace_id"], lesson["revision"]

        def revoked(updated):
            self.lesson = updated
            self.revoke.configure(state="disabled")
            self.status.set(f"Урок отозван. Ревизия {updated['revision']}.")

        self._request(lambda: self.client.deactivate_project_report_lesson(workspace, revision), revoked)

    def _record(self):
        if self.review and self.review["assessment"] == "wrong_revision" and not self.lesson:
            request = self.review["request"]
            self._load(lambda: self.client.record_project_report_review(request))

    def _copy_review_id(self):
        if (self._report_session is None or self.client.session is not self._report_session
                or self.parent.client is not self.client or self.parent._busy or self.parent._closed
                or self.parent.conversation_id != self.conversation_id or not self.review
                or self.review_id.get().strip() != self.review.get("review_id")):
            self.status.set("Сначала открой проверку в текущем чате.")
            return
        try:
            identifier = str(UUID(self.review["review_id"]))
        except (ValueError, TypeError):
            self.status.set("Core не подтвердил ID проверки.")
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(identifier)
        except tk.TclError:
            self.status.set("Не удалось скопировать ID проверки.")
            return
        self.status.set("ID скопирован. Вставь его в «Проверка проекта» в Android.")

    def _attach(self):
        if self.conversation_id != self.parent.conversation_id:
            self.status.set("Это окно открыто из другого чата. Открой проверку из текущего диалога.")
            return
        if self.review and self.parent.attach_report(self.review["review_id"]):
            self.status.set("Проверка прикреплена к следующему сообщению.")


_CHAT_FORMATS = {"Одна строка": "single_line", "Список с маркерами": "bullet_list"}
_CHAT_LESSON_STATUS = {
    "candidate": "Ждёт подтверждения", "validated": "Подтверждён",
    "disputed": "Есть противоречащие исправления", "deactivated": "Отозван",
}


class ChatLessonDialog(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        self.client = parent.client
        self.conversation_id = parent.conversation_id
        self.title("Уроки из исправлений")
        self.geometry("760x300")
        self.columnconfigure(1, weight=1)
        self.status = tk.StringVar()
        self.summary = tk.StringVar()
        self.scope = tk.StringVar()
        self.format_name = tk.StringVar(value=next(iter(_CHAT_FORMATS)))
        self.lesson = None
        self.answers = {}
        self.corrections = {}
        ttk.Label(self, text="Область урока").grid(row=0, column=0, padx=10, sticky="w")
        ttk.Entry(self, textvariable=self.scope).grid(row=0, column=1, padx=10, pady=5, sticky="ew")
        ttk.Label(self, text="Формат").grid(row=1, column=0, padx=10, sticky="w")
        ttk.Combobox(self, textvariable=self.format_name, values=tuple(_CHAT_FORMATS), state="readonly").grid(
            row=1, column=1, padx=10, pady=5, sticky="ew",
        )
        self.answer_box = self._message_box(2, "Ответ Лилы")
        self.correction_box = self._message_box(3, "Твоё исправление")
        actions = ttk.Frame(self)
        actions.grid(row=4, column=0, columnspan=2, padx=10, pady=6, sticky="ew")
        self.load_button = ttk.Button(actions, text="Открыть урок", command=self._load)
        self.create_button = ttk.Button(actions, text="Добавить исправление", command=self._propose)
        self.confirm_button = ttk.Button(actions, text="Подтвердить формат", command=self._confirm, state="disabled")
        self.revoke_button = ttk.Button(actions, text="Отозвать", command=self._revoke, state="disabled")
        self.attach_button = ttk.Button(actions, text="В чат", command=self._attach, state="disabled")
        for button in (self.load_button, self.create_button, self.confirm_button, self.revoke_button, self.attach_button):
            button.pack(side="left", padx=(0, 5))
        ttk.Label(self, textvariable=self.summary, wraplength=720).grid(
            row=5, column=0, columnspan=2, padx=10, pady=4, sticky="w",
        )
        ttk.Label(self, textvariable=self.status, wraplength=720).grid(
            row=6, column=0, columnspan=2, padx=10, pady=4, sticky="w",
        )
        parent._request_dialog(self, lambda: self.client.get_history(self.conversation_id), self._show_history)

    def _message_box(self, row, label):
        ttk.Label(self, text=label).grid(row=row, column=0, padx=10, sticky="w")
        box = ttk.Combobox(self, state="readonly")
        box.grid(row=row, column=1, padx=10, pady=5, sticky="ew")
        return box

    def _show_history(self, history):
        for item in reversed(history):
            sequence, text = item.get("sequence"), item.get("content")
            if type(sequence) is not int or not isinstance(text, str):
                continue
            label = f"{sequence} · {' '.join(text.split())[:115]}"
            if item.get("role") == "assistant":
                self.answers[label] = sequence
            elif item.get("role") == "user":
                self.corrections[label] = sequence
        self.answer_box.configure(values=tuple(self.answers))
        self.correction_box.configure(values=tuple(self.corrections))

    def _load(self):
        scope = self.scope.get().strip()
        self.parent._request_dialog(self, lambda: self.client.get_chat_lesson(scope), self._show)

    def _propose(self):
        answer = self.answers.get(self.answer_box.get())
        correction = self.corrections.get(self.correction_box.get())
        if answer is None or correction is None or answer >= correction:
            self.status.set("Выбери ответ Лилы и более позднее исправление.")
            return
        scope, response_format = self.scope.get().strip(), _CHAT_FORMATS[self.format_name.get()]
        self.parent._request_dialog(self, lambda: self.client.propose_chat_lesson_from_correction(
            self.conversation_id, answer, correction, scope, response_format,
        ), self._show)

    def _show(self, lesson):
        self.lesson = lesson
        self.scope.set(lesson["scope"])
        revision, status = lesson["revision"], lesson["status"]
        formats = [label for label, key in _CHAT_FORMATS.items() if key == lesson.get("approved_format")]
        self.summary.set(f"{_CHAT_LESSON_STATUS[status]} · ревизия {revision} · источников {len(lesson.get('evidence', ()))}"
                         + (f" · {formats[0]}" if formats else ""))
        self.confirm_button.configure(state="normal" if status in {"candidate", "disputed"} else "disabled")
        self.revoke_button.configure(state="disabled" if status == "deactivated" else "normal")
        self.attach_button.configure(state="normal" if status == "validated" and self.parent.attach_chat_lesson else "disabled")

    def _confirm(self):
        lesson = self.lesson
        response_format = _CHAT_FORMATS[self.format_name.get()]
        self.parent._request_dialog(self, lambda: self.client.confirm_chat_lesson(
            lesson["scope"], lesson["revision"], response_format,
        ), self._show)

    def _revoke(self):
        lesson = self.lesson
        if messagebox.askyesno("Отозвать урок", f"Отозвать урок области «{lesson['scope']}»?", parent=self):
            self.parent._request_dialog(self, lambda: self.client.deactivate_chat_lesson(
                lesson["scope"], lesson["revision"],
            ), self._show)

    def _attach(self):
        if self.conversation_id != self.parent.conversation_id:
            self.status.set("Это окно открыто из другого чата. Открой урок из текущего диалога.")
            return
        if self.parent.attach_chat_lesson(self.lesson["scope"]):
            self.status.set("Область урока выбрана для следующего сообщения.")
        else:
            self.status.set("Дождись завершения отправки сообщения.")


class NewTaskDialog(tk.Toplevel):
    def __init__(self, parent, workspaces, available_checks):
        super().__init__(parent, background="#151923")
        self.parent = parent
        self.conversation_id = parent.conversation_id
        self.title("Новая задача")
        self.transient(parent)
        self.resizable(True, False)
        self.draft = None
        self.request_key = None
        self._original_editor = None
        self._outcome_unknown = False
        self._submitting = False
        self.protocol("WM_DELETE_WINDOW", self._close_form)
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
        for column, title in enumerate(("Путь в рабочей области", "Что проверить", "SHA-256 или Git-коммит")):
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
        self.retry_previous_button = ttk.Button(fields, text="Повторить исходную отправку",
                                                command=self._retry_previous)
        self.retry_previous_button.grid(row=9, column=0, sticky="w", pady=(8, 0))
        self.retry_previous_button.grid_remove()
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

    def _editor_signature(self):
        return (
            self.objective.get(), self.deliverable.get(), self.workspace.get(), self.autonomy.get(),
            self.remember.get(), tuple((path.get(), check.get(), sha.get()) for path, check, sha, _ in self.rows),
        )

    def _unresolved_create(self) -> bool:
        return self._submitting or self._outcome_unknown

    def _close_form(self):
        if self._unresolved_create():
            self.withdraw()
        else:
            self.destroy()

    def created(self):
        self._submitting = False
        if self._editor_signature() == self._original_editor:
            self.destroy()
            return
        self.draft = self.request_key = self._original_editor = None
        self._outcome_unknown = False
        self.retry_previous_button.grid_remove()
        self.submit_button.configure(state="normal")
        self.error.set("Исходная задача создана. Новые правки остались в форме и ещё не отправлены.")

    def ready(self, error):
        if not self.winfo_exists():
            return
        self._submitting = False
        self.submit_button.configure(state="normal")
        if not self._outcome_unknown and isinstance(error, LilaApiError) and error.status == 422:
            self.draft = self.request_key = self._original_editor = None
            self.retry_previous_button.grid_remove()
            self.error.set("Core отклонил параметры. Исправь форму перед новой отправкой.")
            return
        self._outcome_unknown = True
        self.retry_previous_button.configure(state="normal")
        self.retry_previous_button.grid()
        self.error.set("Исход не подтверждён. Можно повторить исходную отправку тем же ключом.")

    def _send_original(self):
        self._submitting = True
        self.error.set("")
        self.submit_button.configure(state="disabled")
        self.retry_previous_button.configure(state="disabled")
        self.parent.submit(self, self.draft, self.request_key)

    def _retry_previous(self):
        if self.parent._busy or not self._outcome_unknown or self.draft is None or self.request_key is None:
            return
        self._send_original()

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
            if not path or len(path) > 240:
                self.error.set("Укажи относительный путь до 240 символов. Для корня укажи точку.")
                return
            try:
                expectation = _expected_evidence(_CHECKS[label], sha)
            except ValueError:
                self.error.set("Для SHA-256 укажи 64 hex-символа. Для Git HEAD и проверок проекта укажи полный хеш коммита из 40.")
                return
            evidence.append({"path": path, "check": _CHECKS[label], **expectation})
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
            "workspace_id": self.workspace.get() or None, "conversation_id": self.conversation_id,
            "acceptance": acceptance or ["Core подготовил план"], "evidence": evidence,
            "remember_verified_outcome": self.remember.get(),
        }
        if payload != self.draft:
            if self._outcome_unknown:
                self.error.set("Новые правки сохранены. Сначала повтори исходную отправку тем же ключом.")
                return
            self.draft, self.request_key = payload, str(uuid4())
            self._original_editor = self._editor_signature()
        self._send_original()
