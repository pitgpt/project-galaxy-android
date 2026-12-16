"""Tkinter shell for the shared Lila Core; no credentials are written to disk."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from inspect import signature
import os
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
import uuid

from .voice import dictate
from .playback import SpeechPlayback
from .credentials import load_desktop_token
from .client import ConnectionSettings, LilaApiError, LilaClient, stable_conversation_id
from .task_window import TaskWindow


_HAS_STT_CHOICES = 'engine' in signature(dictate).parameters


class LilaDesktopApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Lila — Galaxy")
        self.root.geometry("860x660")
        self.root.minsize(580, 420)
        self.history: list[dict] = []
        self.history_hidden = False
        self.events: queue.Queue = queue.Queue()
        self.client: LilaClient | None = None
        self.tasks_window: TaskWindow | None = None
        self.conversation_id: str | None = None
        self.main_conversation_id: str | None = None
        self.navigation_generation = 0
        self.navigation_history_ready = True
        self.navigation_model_sync = False
        self.pending_model_selection: tuple[str, str] | None = None
        self.providers: list[dict] = []
        self.last_answer = ''
        self.speaking = False
        self.playback: SpeechPlayback | None = None
        self.dictation_stop: threading.Event | None = None
        self.operation_busy = False
        self.pending: tuple[str, str, str | None, str | None, str | None] | None = None
        self.report_review_id: str | None = None
        self.lesson_scope: str | None = None
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.after(50, self._apply_dark_frame, self.root)
        self.root.after(75, self._drain_events)
        self.root.after(0, self._connect_saved_token)

    def _apply_dark_frame(self, window: tk.Toplevel | tk.Tk) -> None:
        if os.name != "nt":
            return
        get_ancestor = ctypes.windll.user32.GetAncestor
        get_ancestor.argtypes = [wintypes.HWND, wintypes.UINT]
        get_ancestor.restype = wintypes.HWND
        hwnd = get_ancestor(window.winfo_id(), 2)  # GA_ROOT: Tk's native window frame
        if hwnd:
            dark = wintypes.BOOL(True)
            set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
            set_attribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
            set_attribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
            for attribute, color in ((35, 0x231915), (36, 0xF8F1ED)):
                # Windows COLORREF uses BGR order.
                value = wintypes.DWORD(color)
                set_attribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))

    def _build(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        background, panel, text = "#151923", "#202634", "#edf1f8"
        style.configure(".", background=background, foreground=text, bordercolor="#374153")
        style.configure("TButton", background=panel, padding=(10, 7))
        style.configure("TMenubutton", background=panel, padding=(10, 7))
        style.configure("Send.TButton", background="#5060d0", foreground="white")
        for button_style, hover in (("TButton", "#303a4d"), ("TMenubutton", "#303a4d"), ("Send.TButton", "#6071e4")):
            style.map(button_style, background=[("disabled", "#222936"), ("active", hover)],
                      foreground=[("disabled", "#a0a9ba")])
        for field in ("TEntry", "TCombobox"):
            style.configure(field, fieldbackground=panel, insertcolor=text, foreground=text,
                            selectbackground="#5060d0", selectforeground="white")
            style.map(field, fieldbackground=[("disabled", "#1a202b"), ("readonly", panel)],
                      foreground=[("disabled", "#a0a9ba")])
        self.root.option_add("*TCombobox*Listbox.background", panel)
        self.root.option_add("*TCombobox*Listbox.foreground", text)
        self.root.configure(background=background)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(2, weight=1)

        header = ttk.Frame(self.root)
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
        ttk.Label(header, text="Лила", font=("Segoe UI", 19, "bold")).pack(side="left")
        self.status = tk.StringVar(value="Не подключено")
        ttk.Label(header, textvariable=self.status).pack(side="left", padx=14)
        settings = ttk.Menubutton(header, text="Настройки")
        settings.pack(side="right")
        self.tasks_button = ttk.Button(header, text="Задачи", command=self._open_tasks, state="disabled")
        self.tasks_button.pack(side="right", padx=(0, 8))
        menu = tk.Menu(settings, tearoff=False, background=panel, foreground=text,
                       activebackground="#374563", activeforeground="white")
        menu.add_command(label="Открыть настройки", command=self._open_settings)
        menu.add_separator()
        menu.add_command(label="Очистить экран", command=self._clear_screen)
        menu.add_command(label="Показать историю", command=self._show_history)
        settings.configure(menu=menu)

        self.settings_window = tk.Toplevel(self.root, background=background)
        self.settings_window.title("Настройки Лилы")
        self.settings_window.transient(self.root)
        self.settings_window.withdraw()
        self.settings_window.protocol("WM_DELETE_WINDOW", self.settings_window.withdraw)
        connection = ttk.LabelFrame(self.settings_window, text="Подключение к Core")
        connection.pack(fill="x", padx=12, pady=(12, 6))
        self.core_url = tk.StringVar(value="http://127.0.0.1:18766")
        self.local_token = tk.StringVar()
        self.supabase_url = tk.StringVar(value="https://")
        self.publishable_key = tk.StringVar()
        self.email = tk.StringVar()
        self.password = tk.StringVar()
        fields = (
            ("Core API", self.core_url, 0),
            ("Supabase URL", self.supabase_url, 1),
            ("Publishable / anon key", self.publishable_key, 2),
            ("Email", self.email, 3),
            ("Пароль", self.password, 4),
            ("Локальный токен Core", self.local_token, 5),
        )
        for label, variable, row in fields:
            ttk.Label(connection, text=label).grid(row=row, column=0, sticky="w", padx=8, pady=3)
            entry = ttk.Entry(connection, textvariable=variable, show="•" if row in {4, 5} else "")
            entry.grid(row=row, column=1, sticky="ew", padx=8, pady=3)
        connection.columnconfigure(1, weight=1)
        self.connect_button = ttk.Button(connection, text="Войти и подключиться", command=self._connect)
        self.connect_button.grid(row=0, column=2, rowspan=2, padx=8, pady=3)

        model_bar = ttk.Frame(self.root)
        model_bar.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 5))
        model_bar.columnconfigure(0, weight=1)
        self.model_choice = tk.StringVar(value="По умолчанию Core")
        selection = ttk.Label(model_bar, textvariable=self.model_choice, justify="left")
        selection.grid(row=0, column=0, sticky="ew", padx=(0, 12))
        selection.bind("<Configure>", lambda event: selection.configure(wraplength=event.width))
        self.model_picker = ttk.Button(model_bar, text="Провайдер и модель", command=self._choose_model, state="disabled")
        self.model_picker.grid(row=0, column=1, sticky="e")

        navigation = ttk.Frame(model_bar)
        navigation.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.new_chat_button = ttk.Button(navigation, text="Новый чат", command=self._new_chat, state="disabled")
        self.new_chat_button.pack(side="left", padx=(0, 8))
        self.main_chat_button = ttk.Button(navigation, text="Основной чат", command=self._main_chat, state="disabled")
        self.main_chat_button.pack(side="left")

        model_row = ttk.Frame(self.settings_window)
        model_row.pack(fill="x", padx=12, pady=6)
        self.refresh_button = ttk.Button(model_row, text="Обновить список моделей", command=self._load_catalog, state="disabled")
        self.refresh_button.pack(side="left")
        self.memory_button = ttk.Button(model_row, text="Общая память", command=self._open_memory, state="disabled")
        self.memory_button.pack(side="left", padx=(8, 0))
        self.profile_button = ttk.Button(model_row, text="Профиль", command=self._load_profile, state="disabled")
        self.profile_button.pack(side="left", padx=(8, 0))
        self.transcript = ScrolledText(
            self.root, wrap="word", state="disabled", font=("Segoe UI", 11),
            background=panel, foreground=text, selectbackground="#5060d0",
            selectforeground="white", borderwidth=0, padx=18, pady=16,
            spacing1=2, spacing3=2,
        )
        self.transcript.tag_configure("speaker", foreground="#aab5ff", font=("Segoe UI", 10, "bold"))
        self.transcript.tag_configure("lesson_applied", foreground="#88c588", font=("Segoe UI", 9, "italic"))
        self.transcript.grid(row=2, column=0, sticky="nsew", padx=20, pady=6)
        input_row = ttk.Frame(self.root)
        input_row.grid(row=3, column=0, sticky="ew", padx=20, pady=(8, 18))
        action_row = ttk.Frame(input_row)
        action_row.pack(side="bottom", fill="x", pady=(8, 0))
        self.message = tk.StringVar()
        self.message_entry = ttk.Entry(input_row, textvariable=self.message, state="disabled")
        self.message_entry.pack(fill="x")
        self.message_entry.bind("<Return>", lambda _event: self._send())
        self.send_button = ttk.Button(action_row, text="Отправить", command=self._send, state="disabled", style="Send.TButton")
        self.send_button.pack(side="right")
        self.retry_button = ttk.Button(action_row, text="Повторить", command=self._retry, state="disabled")
        self.report_attachment = ttk.Button(action_row, text="Убрать проверку", command=self._clear_report_attachment)
        self.lesson_attachment = ttk.Button(action_row, command=self._clear_lesson_scope)
        speech_row = ttk.Frame(self.settings_window)
        speech_row.pack(fill="x", padx=12, pady=(6, 14))
        ttk.Label(speech_row, text="Распознавание:").pack(side="left")
        self.stt_engine = tk.StringVar(value="Windows STT" if _HAS_STT_CHOICES else "Vosk")
        self.stt_picker = ttk.Combobox(
            speech_row, textvariable=self.stt_engine,
            values=("Windows STT", "Whisper CUDA", "Whisper CPU INT8") if _HAS_STT_CHOICES else ("Vosk",),
            state="readonly" if _HAS_STT_CHOICES else "disabled", width=18,
        )
        self.stt_picker.pack(side="left", padx=(4, 0))
        self.dictation_button = ttk.Button(action_row, text="Микрофон", command=self._dictate)
        self.dictation_button.pack(side="right", padx=(0, 8))
        self.speech_button = ttk.Button(
            action_row, text="Озвучить ответ", command=self._speak_answer, state="disabled",
        )
        self.speech_button.pack(side="left")

    def _open_settings(self) -> None:
        self.settings_window.deiconify()
        self.settings_window.lift()
        self.settings_window.after_idle(self._apply_dark_frame, self.settings_window)

    def _open_tasks(self) -> None:
        if self.client is None:
            return
        if self.tasks_window is not None and self.tasks_window.winfo_exists():
            self.tasks_window.show()
            return
        self.tasks_window = TaskWindow(
            self.root, self.client, self.conversation_id, attach_report=self._attach_report,
            attach_chat_lesson=self._attach_lesson_scope,
        )
        self.tasks_window.after_idle(self._apply_dark_frame, self.tasks_window)

    def _attach_report(self, review_id: str) -> bool:
        if self.operation_busy or self.pending or not self.navigation_history_ready:
            return False
        self.report_review_id = review_id
        self.report_attachment.pack(side="left", padx=6)
        self.status.set("Проверка отчёта прикреплена к следующему сообщению.")
        return True

    def _clear_report_attachment(self) -> None:
        self.report_review_id = None
        self.report_attachment.pack_forget()

    def _attach_lesson_scope(self, scope: str) -> bool:
        if self.operation_busy or self.pending or not self.navigation_history_ready:
            return False
        self.lesson_scope = scope
        label = scope[:24] + ("…" if len(scope) > 24 else "")
        self.lesson_attachment.configure(text=f"Убрать область «{label}»")
        self.lesson_attachment.pack(side="left", padx=6)
        self.status.set("Область урока выбрана для следующего сообщения.")
        return True

    def _clear_lesson_scope(self) -> None:
        self.lesson_scope = None
        self.lesson_attachment.pack_forget()

    def _clear_screen(self) -> None:
        if self.operation_busy:
            return
        self.history_hidden = True
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.configure(state="disabled")
        self.status.set("Экран очищен. История сохранена.")

    def _show_history(self) -> None:
        if self.operation_busy:
            return
        self.history_hidden = False
        self._render_history(self.history)
        self.status.set("История показана")

    def _navigation_allowed(self) -> bool:
        return bool(self.client and self.main_conversation_id and not self.operation_busy
                    and not self.pending and self.dictation_stop is None and not self.speaking)

    def _update_navigation_controls(self) -> None:
        allowed = self._navigation_allowed()
        self.new_chat_button.configure(state="normal" if allowed else "disabled")
        can_return = allowed and (self.conversation_id != self.main_conversation_id
                                  or not self.navigation_history_ready)
        self.main_chat_button.configure(state="normal" if can_return else "disabled")
        # Do not let an old dictation result become a draft for a different owner.
        self.connect_button.configure(state="disabled" if (self.operation_busy
                                      or self.dictation_stop is not None or self.speaking) else "normal")

    def _reset_conversation(self, history: list[dict]) -> None:
        self.pending = None
        self.pending_model_selection = None
        self.message.set("")
        self._clear_report_attachment()
        self._clear_lesson_scope()
        self.history_hidden = False
        self._render_history(history)

    def _new_chat(self) -> None:
        if self._navigation_allowed():
            self._switch_chat(str(uuid.uuid4()), new=True)

    def _main_chat(self) -> None:
        if self._navigation_allowed() and (self.conversation_id != self.main_conversation_id
                                           or not self.navigation_history_ready):
            self._switch_chat(self.main_conversation_id, new=False)

    def _switch_chat(self, conversation_id: str, *, new: bool) -> None:
        if not self._navigation_allowed():
            return
        client = self.client
        self.navigation_generation += 1
        generation = self.navigation_generation
        self.conversation_id = conversation_id
        self.navigation_history_ready = False
        self.navigation_model_sync = True
        self._reset_conversation([])
        self._busy(False, "Загружаю историю…")

        def work() -> None:
            try:
                try:
                    history = client.get_history(conversation_id)
                except LilaApiError as error:
                    # A fresh UUID may not have a server-side conversation yet.
                    if not new or error.status != 404:
                        raise
                    history = []
                if new and history:
                    raise LilaApiError(None, "Новый идентификатор уже содержит историю. Создай новый чат.")
            except Exception as error:
                self.events.put(("navigation_history", generation, client, conversation_id, None, _safe_message(error)))
            else:
                self.events.put(("navigation_history", generation, client, conversation_id, history, None))

        threading.Thread(target=work, daemon=True).start()

    def _connect_saved_token(self) -> None:
        try:
            token = load_desktop_token()
        except (ValueError, OSError) as error:
            self.status.set(_safe_message(error))
            return
        if token:
            self._connect(token)

    def _connect(self, saved_token: str | None = None) -> None:
        if self.operation_busy or self.dictation_stop is not None or self.speaking:
            return
        if self.pending:
            # Keep the old client and retry state until the replacement connection
            # has authenticated and loaded its main history successfully.
            pending, client, generation = self.pending, self.client, self.navigation_generation
            if not messagebox.askyesno(
                "Отказаться от локального повтора?",
                "После успешного переподключения повтор этого запроса в Desktop будет недоступен. "
                "Ход на сервере не отменяется. Если подключение не удастся, повтор сохранится. "
                "Продолжить?",
                parent=self.root,
            ):
                return
            if (self.operation_busy or self.dictation_stop is not None or self.speaking
                    or self.pending is not pending or self.client is not client
                    or self.navigation_generation != generation):
                return
        self._busy(True, "Входим…")
        fields = (self.core_url.get(), self.supabase_url.get(), self.publishable_key.get())
        email, password = self.email.get(), self.password.get()
        token = self.local_token.get()
        if not token and not email.strip() and fields[0].strip().rstrip("/") == "http://127.0.0.1:18766":
            try:
                token = saved_token or load_desktop_token() or ""
            except (ValueError, OSError) as error:
                self._busy(False, _safe_message(error))
                return
        self.local_token.set("")
        self.password.set("")
        # Invalidate navigation results even while a replacement connection is pending.
        self.navigation_generation += 1

        def work():
            try:
                if token.strip() or not email.strip():
                    client = LilaClient(ConnectionSettings(fields[0]))
                    client.connect_local(token)
                    conversation_id = stable_conversation_id("local-owner")
                    history = client.get_history(conversation_id)
                    self.events.put(("connected", client, conversation_id, [], {}, history))
                else:
                    client = LilaClient(ConnectionSettings(*fields))
                    session = client.login(email, password)
                    conversation_id = stable_conversation_id(session.user_id)
                    providers = client.list_providers()
                    selection = client.get_selected_model(conversation_id)
                    history = client.get_history(conversation_id)
                    self.events.put(("connected", client, conversation_id, providers, selection, history))
            except Exception as error:
                self.events.put(("failure", "Не удалось подключиться", _safe_message(error)))

        threading.Thread(target=work, daemon=True).start()

    def _load_catalog(self) -> None:
        if not self.client or self.operation_busy or self.pending or not self.navigation_history_ready:
            return
        self._busy(True, "Загружаю провайдеры…")
        load = self.client.list_local_models if self.client.settings.is_local else self.client.list_providers
        self._run_api("catalog", load)

    def _dictate(self) -> None:
        if self.dictation_stop is not None:
            self.dictation_stop.set()
            return
        if self.speaking:
            return
        engine = {"Whisper CUDA": "whisper", "Whisper CPU INT8": "whisper_cpu"}.get(self.stt_engine.get(), "windows")
        stop = self.dictation_stop = threading.Event()
        self._update_navigation_controls()
        self.status.set(
            "Whisper: проверяю VRAM и загружаю модель; затем начнётся запись…"
            if engine == "whisper" else ("Whisper CPU INT8: загружаю модель; затем начнётся запись…" if engine == "whisper_cpu" else "Записываю речь локально…")
        )
        self.dictation_button.configure(text="Стоп")
        self.stt_picker.configure(state="disabled")
        self.speech_button.configure(state="disabled")

        def work():
            try:
                self.events.put((
                    "dictation_done",
                    dictate(stop, engine, lambda: self.events.put(("dictation_recording", engine)))
                    if _HAS_STT_CHOICES else dictate(stop),
                    None,
                ))
            except Exception as error:
                self.events.put(("dictation_done", "", _safe_message(error)))

        threading.Thread(target=work, daemon=True).start()

    def _close(self) -> None:
        if self.playback is not None:
            self.playback.stop()
        if self.dictation_stop is not None:
            self.dictation_stop.set()
        self.root.destroy()

    def _speak_answer(self) -> None:
        if self.playback is not None:
            self.playback.stop()
            self.speech_button.configure(state="disabled")
            return
        if not self.last_answer or self.dictation_stop is not None:
            return

        answer = self.last_answer
        playback = self.playback = SpeechPlayback()
        self.speaking = True
        self._update_navigation_controls()
        self.speech_button.configure(text="Остановить", state="normal")

        def work():
            try:
                playback.play(answer)
                self.events.put(("speech_done", playback, None))
            except RuntimeError as error:
                self.events.put(("speech_done", playback, str(error)))

        threading.Thread(target=work, daemon=True).start()

    def _load_profile(self) -> None:
        if self.client and not self.operation_busy and self.navigation_history_ready:
            self._busy(True, "Загружаю профиль…")
            self._run_api("profile_loaded", self.client.get_character_profile)

    def _edit_profile(self, profile: dict) -> None:
        client = self.client
        if client is None:
            return

        tones = {"default": "Обычный", "warm": "Тёплый", "concise": "Краткий", "formal": "Формальный"}
        window = tk.Toplevel(self.root)
        window.title("Профиль Лилы")
        window.transient(self.root)
        window.grab_set()
        ttk.Label(window, text="Имя").pack(anchor="w", padx=12, pady=(12, 4))
        name = ttk.Entry(window, width=36)
        name.insert(0, profile.get("display_name", "Лила"))
        name.pack(fill="x", padx=12)
        ttk.Label(window, text="Тон ответа").pack(anchor="w", padx=12, pady=(10, 4))
        tone = ttk.Combobox(window, state="readonly", values=list(tones.values()))
        tone.set(tones.get(profile.get("tone"), tones["default"]))
        tone.pack(fill="x", padx=12)

        def save() -> None:
            display_name = name.get().strip()
            if not 1 <= len(display_name) <= 64 or not display_name.isprintable():
                messagebox.showerror("Профиль", "Введи имя длиной от 1 до 64 символов.", parent=window)
                return
            chosen = next(key for key, label in tones.items() if label == tone.get())
            window.destroy()
            self._busy(True, "Сохраняю профиль…")
            self._run_api("profile_saved", lambda: client.save_character_profile(display_name, chosen))

        ttk.Button(window, text="Сохранить", command=save).pack(anchor="e", padx=12, pady=12)
        name.focus_set()

    def _open_memory(self) -> None:
        client = self.client
        if client is None:
            return
        window = tk.Toplevel(self.root)
        window.title("Общая память Lila")
        window.geometry("760x480")
        query = tk.StringVar()
        labels = {"Активные": None, "Спорные": "disputed", "Заменённые": "superseded", "Архив": "archived"}
        state_filter = tk.StringVar(value="Активные")
        ttk.Label(window, text="Поиск по памяти этого аккаунта").pack(anchor="w", padx=10, pady=(10, 4))
        row = ttk.Frame(window)
        row.pack(fill="x", padx=10)
        search = ttk.Entry(row, textvariable=query)
        search.pack(side="left", fill="x", expand=True)
        ttk.Combobox(row, textvariable=state_filter, values=tuple(labels), state="readonly", width=13).pack(
            side="left", padx=(8, 0)
        )
        results = tk.Listbox(window, activestyle="dotbox", exportselection=False)
        results.pack(fill="both", expand=True, padx=10, pady=10)
        records: list[dict] = []
        status_text = tk.StringVar()
        ttk.Label(window, textvariable=status_text).pack(anchor="w", padx=10)
        busy = False

        def request(action, completed) -> None:
            nonlocal busy
            if busy or self.client is not client or not window.winfo_exists():
                return
            busy = True
            status_text.set("Обращаюсь к Core…")

            def finish(value, error) -> None:
                nonlocal busy
                busy = False
                if not window.winfo_exists() or self.client is not client:
                    return
                if error is not None:
                    status_text.set(error)
                else:
                    completed(value)

            def work() -> None:
                try:
                    value = action()
                except Exception as error:
                    self.events.put(("memory_response", finish, None, _safe_message(error)))
                else:
                    self.events.put(("memory_response", finish, value, None))

            threading.Thread(target=work, daemon=True).start()

        def display(found: list[dict]) -> None:
            nonlocal records
            records = found
            results.delete(0, "end")
            for item in records:
                results.insert("end", item["content"])
            status_text.set(f"В памяти найдено: {len(records)}")

        def run_search() -> None:
            text = query.get().strip()
            if text:
                state = labels[state_filter.get()]
                request(lambda: client.search_memories(text, state=state), display)
            else:
                status_text.set("Введи текст для поиска.")

        def selected_record() -> dict | None:
            selected = results.curselection()
            if not selected:
                status_text.set("Выбери воспоминание.")
                return None
            return records[selected[0]]

        def open_details() -> None:
            item = selected_record()
            if item is None:
                return
            memory_id = item["memory_id"]

            def load():
                return client.get_memory_evidence(memory_id), client.get_memory_revisions(memory_id)

            def show(details) -> None:
                evidence, revisions = details
                detail_window = tk.Toplevel(window)
                detail_window.title("Источники и версии")
                detail_window.geometry("680x460")
                display_text = ScrolledText(detail_window, wrap="word")
                display_text.pack(fill="both", expand=True, padx=10, pady=10)
                lines = [item["content"], "", "Исходные сообщения"]
                for source in evidence:
                    message = source["message"]
                    lines.extend((f'{source["conversation_id"]}, сообщение {message["sequence"]}', message["content"], ""))
                if not evidence:
                    lines.append("Для записи нет прикреплённых источников.")
                lines.extend(("", "Предыдущие версии"))
                lines.extend(f"{number}. {revision['content']}" for number, revision in enumerate(revisions, 1))
                if not revisions:
                    lines.append("Предыдущих версий нет.")
                display_text.insert("1.0", "\n".join(lines))
                display_text.configure(state="disabled")
                status_text.set("Источники и версии загружены.")

            request(load, show)

        def edit_selected() -> None:
            item = selected_record()
            if item is None:
                return
            editor = tk.Toplevel(window)
            editor.title("Исправить воспоминание")
            editor.geometry("620x280")
            entry = ScrolledText(editor, wrap="word")
            entry.pack(fill="both", expand=True, padx=10, pady=10)
            entry.insert("1.0", item["content"])

            def save() -> None:
                text = entry.get("1.0", "end-1c")

                def saved(_result) -> None:
                    if editor.winfo_exists():
                        editor.destroy()
                    run_search()

                request(lambda: client.save_memory_content(item["memory_id"], text), saved)

            ttk.Button(editor, text="Сохранить", command=save).pack(anchor="e", padx=10, pady=(0, 10))
            entry.focus_set()

        def update_state(state: str) -> None:
            item = selected_record()
            if item is not None:
                request(lambda: client.set_memory_state(item["memory_id"], state), lambda _result: run_search())

        def delete_selected() -> None:
            item = selected_record()
            if item is None or busy:
                return
            if not messagebox.askyesno(
                "Удалить воспоминание?",
                "Запись и её версии будут удалены из памяти. Исходные сообщения сохранятся в истории чата.",
                parent=window,
            ):
                return

            def remove() -> None:
                if not client.delete_memory(item["memory_id"]):
                    raise LilaApiError(None, "Core не подтвердил удаление воспоминания.")

            request(remove, lambda _result: run_search())

        ttk.Button(row, text="Искать", command=run_search).pack(side="left", padx=(8, 0))
        actions = ttk.Frame(window)
        actions.pack(fill="x", padx=10, pady=(6, 10))
        for label, callback in (
            ("Источники и версии", open_details),
            ("Исправить", edit_selected),
            ("В архив", lambda: update_state("archived")),
            ("Активировать", lambda: update_state("active")),
            ("Удалить", delete_selected),
        ):
            ttk.Button(actions, text=label, command=callback).pack(side="left", padx=(0, 6))
        search.bind("<Return>", lambda _event: run_search())
        search.focus_set()

    def _select_model(self) -> None:
        if not self._model_change_allowed() or not self.conversation_id:
            return
        selected = self._selected_provider()
        if selected is None:
            return
        if self.client.settings.is_local:
            self.status.set("Модель выбрана для следующего сообщения")
            return
        self._busy(True, "Сохраняю выбор модели…")
        self._run_api(
            "model_selected",
            lambda: self.client.select_model(self.conversation_id, selected["provider_id"], selected["model_id"]),
        )

    def _run_api(self, event_name: str, action) -> None:
        def work():
            try:
                self.events.put((event_name, action()))
            except Exception as error:
                self.events.put(("failure", "Запрос не выполнен", _safe_message(error)))

        threading.Thread(target=work, daemon=True).start()

    def _send(self) -> None:
        if (self.operation_busy or not self.client or not self.conversation_id or self.pending
                or not self.navigation_history_ready):
            return
        message = self.message.get().strip()
        if not message:
            return
        selected = self._selected_provider()
        local = self.client.settings.is_local
        # Snapshot an explicit remote choice for retry as well as navigation sync.
        self.pending_model_selection = (
            (selected["provider_id"], selected["model_id"])
            if selected and not local else None
        )
        # Store the count of assistant messages before sending the turn
        assistant_count_before = sum(1 for item in self.history if item.get("role") == "assistant")
        self.pending = (
            message, str(uuid.uuid4()), selected["model_id"] if selected and local else None,
            self.report_review_id, self.lesson_scope, assistant_count_before,
        )
        self._clear_report_attachment()
        self._clear_lesson_scope()
        self.message.set("")
        self._transcript("Вы", message)
        self._submit_pending()

    def _retry(self) -> None:
        if self.pending and not self.operation_busy:
            self._submit_pending(reconcile=True)

    def _submit_pending(self, *, reconcile: bool = False) -> None:
        assert self.client is not None and self.conversation_id is not None and self.pending is not None
        message, key, model_id, report_review_id, lesson_scope, assistant_count_before = self.pending
        client, conversation_id = self.client, self.conversation_id
        model_selection = self.pending_model_selection if reconcile or self.navigation_model_sync else None
        self._busy(True, "Проверяю состояние ответа…" if reconcile else "Лила отвечает…")
        if not reconcile:
            self._transcript("Лила", "")

        def work() -> None:
            try:
                if reconcile:
                    status = client.get_turn_status(conversation_id, key)
                    if status == "completed":
                        history = client.get_history(conversation_id)
                        self.events.put(("turn_complete", None, history, assistant_count_before))
                        return
                    if status == "pending":
                        self.events.put(("turn_pending",))
                        return
                    self.events.put(("retry_stream",))
                if model_selection is not None:
                    client.select_model(conversation_id, *model_selection)
                result = client.stream_turn(
                    conversation_id,
                    message,
                    key,
                    lambda text: self.events.put(("delta", text)),
                    model_id=model_id,
                    report_review_id=report_review_id,
                    lesson_scope=lesson_scope,
                )
                history = client.get_history(conversation_id)
                self.events.put(("turn_complete", result, history, assistant_count_before))
            except Exception as error:
                self.events.put(("turn_failed", _safe_message(error)))

        threading.Thread(target=work, daemon=True).start()

    def _drain_events(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                name = event[0]
                if name == "connected":
                    _, client, conversation_id, providers, selection, history = event
                    if self.tasks_window is not None and self.tasks_window.winfo_exists():
                        self.tasks_window.destroy()
                    # No authenticated Core-instance + owner pair is exposed by this client.
                    # Always use the newly connected session's existing main-chat ID.
                    self.navigation_generation += 1
                    self.client, self.conversation_id = client, conversation_id
                    self.main_conversation_id = conversation_id
                    self.navigation_history_ready = True
                    self.navigation_model_sync = False
                    self.providers = providers
                    self._reset_conversation(history)
                    self._set_providers(providers)
                    if selection.get("selected"):
                        for item in providers:
                            if item["provider_id"] == selection.get("provider_id") and item["model_id"] == selection.get("model_id"):
                                self.model_choice.set(_provider_label(item))
                                break
                    else:
                        self.model_choice.set("По умолчанию Core")
                    self.refresh_button.configure(state="normal")
                    self.memory_button.configure(state="normal")
                    self.tasks_button.configure(state="normal")
                    self.model_picker.configure(state="normal" if providers else "disabled")
                    self.message_entry.configure(state="normal")
                    self.send_button.configure(state="normal")
                    self._busy(False, "Подключено")
                    if self.client.settings.is_local:
                        self._load_catalog()
                elif name == "navigation_history":
                    _, generation, client, conversation_id, history, error = event
                    if (generation != self.navigation_generation or client is not self.client
                            or conversation_id != self.conversation_id):
                        continue
                    self.navigation_history_ready = error is None
                    if error is None:
                        self._render_history(history)
                    text = (f"Не удалось загрузить историю: {error}" if error is not None
                            else ("Основной чат" if conversation_id == self.main_conversation_id else "Новый чат"))
                    if not self.operation_busy:
                        self._busy(False, text)
                    else:
                        self._update_navigation_controls()
                elif name == "catalog":
                    self.providers = event[1]
                    self._set_providers(self.providers)
                    self.model_picker.configure(state="normal" if self.providers else "disabled")
                    self._busy(False, "Список обновлён")
                elif name == "profile_loaded":
                    self._busy(False, "Профиль загружен")
                    self._edit_profile(event[1])
                elif name == "profile_saved":
                    self._busy(False, "Профиль сохранён в Core")
                elif name == "memory_response":
                    _, finish, value, error = event
                    finish(value, error)
                elif name == "model_selected":
                    self._busy(False, "Выбор модели сохранён для общего диалога")
                elif name == "dictation_recording":
                    engine = event[1]
                    self.status.set("Записываю речь в Whisper…" if engine.startswith("whisper") else "Записываю речь локально…")
                elif name == "dictation_done":
                    _, text, error = event
                    self.dictation_stop = None
                    self._update_navigation_controls()
                    self.dictation_button.configure(text="Микрофон")
                    self.stt_picker.configure(state="readonly")
                    self.speech_button.configure(state="normal" if self.last_answer else "disabled")
                    if text:
                        self.message.set(" ".join(filter(None, (self.message.get().strip(), text))))
                    self.status.set(error or ("Диктовка добавлена в поле ввода" if text else "Речь не распознана"))
                elif name == "speech_done":
                    _, finished_playback, error = event
                    if finished_playback is not self.playback:
                        continue
                    self.playback = None
                    self.speaking = False
                    self._update_navigation_controls()
                    self.speech_button.configure(
                        text="Озвучить ответ", state="normal" if self.last_answer else "disabled",
                    )
                    if error:
                        messagebox.showerror("Озвучивание", error)
                elif name == "delta":
                    self._append_delta(event[1])
                elif name == "turn_complete":
                    # Event tuple: (name, result, history, assistant_count_before)
                    _, result, history, assistant_count_before = event
                    if self.history_hidden and result is None and history:
                        self._transcript("Лила", history[-1].get("content", ""))
                    elif self.history_hidden:
                        self._append_delta("\n\n")
                    self.pending = None
                    self.pending_model_selection = None
                    self.navigation_model_sync = False
                    self.retry_button.configure(state="disabled")
                    # Validate required metadata fields before any indexing
                    observation = (result or {}).get("chat_lesson_observation")
                    required_fields = ("lesson_id", "revision", "scope", "response_format", "observed_matches_format")
                    observation_valid = (
                        observation
                        and result
                        and all(k in observation for k in required_fields)
                        and isinstance(observation.get("revision"), int)
                        and observation["revision"] >= 1
                        and observation.get("observed_matches_format") is True
                        and observation.get("response_format") in ("single_line", "bullet_list")
                        and isinstance(observation.get("scope"), str)
                        and observation["scope"]
                    )
                    # Store received history for future renders (e.g., manual refresh)
                    self.history = history
                    self.last_answer = next(
                        (item["content"] for item in reversed(history) if item.get("role") == "assistant"), "",
                    )
                    self.speech_button.configure(state="normal" if (self.speaking or self.last_answer) and self.dictation_stop is None else "disabled")
                    if result is None:
                        # Reconcile/retry completion: no streaming transcript, render from history
                        self._render_history(history)
                        self._busy(False, "Ответ сохранён в истории")
                    elif observation_valid:
                        # Normal streaming completion with valid observation: transcript already has the active response.
                        # Insert marker directly into the transcript block, don't re-render from history.
                        scope = observation.get("scope", "?")
                        fmt = observation.get("response_format", "?")
                        rev = observation.get("revision", "?")
                        self.transcript.configure(state="normal")
                        self.transcript.insert("end", f"  ✓ Применён урок: {scope} · {fmt} · рев. {rev}\n\n", "lesson_applied")
                        self.transcript.configure(state="disabled")
                        self.transcript.see("end")
                        matched = "формат соблюдён"
                        self._busy(False, f"Ответ сохранён · урок, ревизия {observation['revision']} · {matched}")
                    else:
                        # Normal streaming completion with invalid observation: render history to update transcript
                        self._render_history(history)
                        self._busy(False, "Ответ сохранён в истории")
                    # For valid observation during streaming, marker is temporary and will be replaced on next manual history refresh.
                elif name == "retry_stream":
                    self._transcript("Лила", "")
                    self.status.set("Лила отвечает…")
                elif name == "turn_pending":
                    self._busy(False, "Ответ на сервере ещё не завершён. Можно проверить снова.")
                elif name == "turn_failed":
                    self.retry_button.configure(state="normal")
                    self._busy(False, "Ошибка. Повтор доступен с тем же ключом")
                    messagebox.showerror("Lila Core", event[1])
                elif name == "failure":
                    _, title, detail = event
                    self._busy(False, "Ошибка соединения")
                    messagebox.showerror(title, detail)
        except queue.Empty:
            pass
        self.root.after(75, self._drain_events)

    def _selected_provider(self):
        value = self.model_choice.get()
        for item in self.providers:
            if value == _provider_label(item):
                return item
        return None

    def _set_providers(self, providers: list[dict]) -> None:
        if self.model_choice.get() not in {_provider_label(item) for item in providers}:
            self.model_choice.set("По умолчанию Core")

    def _model_change_allowed(self) -> bool:
        return bool(self.client and not self.operation_busy and not self.pending
                    and self.navigation_history_ready)

    def _choose_model(self) -> None:
        if not self._model_change_allowed() or not self.providers:
            return
        client, generation = self.client, self.navigation_generation

        picker = tk.Toplevel(self.root, background="#151923")
        picker.title("Провайдер и модель")
        picker.transient(self.root)
        picker.geometry(f"{max(460, min(780, self.root.winfo_width()))}x380")
        picker.minsize(360, 240)
        picker.grab_set()
        picker.bind("<Escape>", lambda _event: picker.destroy())

        actions = ttk.Frame(picker)
        actions.pack(side="bottom", fill="x", padx=12, pady=10)
        catalog = ScrolledText(picker, wrap="word", borderwidth=0, padx=8, pady=8,
                               background="#202634", cursor="arrow", takefocus=False)
        catalog.pack(fill="both", expand=True, padx=12, pady=(12, 0))

        selected = tk.StringVar(value=self.model_choice.get())
        labels = [_provider_label(item) for item in self.providers]
        if self.client.settings.is_local:
            labels.insert(0, "По умолчанию Core")
        elif selected.get() not in labels:
            selected.set(labels[0])

        entries = []
        for label in labels:
            entry = tk.Radiobutton(
                catalog, text=label, value=label, variable=selected, anchor="w", justify="left",
                background="#202634", foreground="#edf1f8", selectcolor="#394aba",
                activebackground="#303a4d", activeforeground="white", padx=8, pady=5,
            )
            catalog.window_create("end", window=entry)
            catalog.insert("end", "\n")
            entries.append(entry)
        catalog.configure(state="disabled")

        def resize(event):
            for entry in entries:
                entry.configure(wraplength=max(180, event.width - 64))

        catalog.bind("<Configure>", resize)

        def apply() -> None:
            # The dialog may have been opened before the pending turn or reconnect.
            if (not self._model_change_allowed() or self.client is not client
                    or self.navigation_generation != generation):
                picker.destroy()
                return
            if selected.get() not in {_provider_label(item) for item in self.providers} and not (
                    self.client.settings.is_local and selected.get() == "По умолчанию Core"):
                picker.destroy()
                return
            self.model_choice.set(selected.get())
            picker.destroy()
            self._select_model()

        ttk.Button(actions, text="Выбрать", command=apply).pack(side="right")
        picker.bind("<Return>", lambda _event: apply())
        entries[0].focus_set()
        picker.after_idle(self._apply_dark_frame, picker)

    def _render_history(self, history: list[dict]) -> None:
        self.history = history
        self.last_answer = next(
            (item["content"] for item in reversed(history) if item.get("role") == "assistant"), "",
        )
        self.speech_button.configure(state="normal" if (self.speaking or self.last_answer) and self.dictation_stop is None else "disabled")
        if self.history_hidden:
            return
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        for item in history:
            speaker = "Вы" if item.get("role") == "user" else "Лила"
            self.transcript.insert("end", f"{speaker}\n", "speaker")
            self.transcript.insert("end", f"{item.get('content', '')}\n\n")
            obs = item.get("lesson_observation")
            if obs and obs.get("observed_matches_format"):
                scope = obs.get("scope", "?")
                fmt = obs.get("response_format", "?")
                rev = obs.get("revision", "?")
                self.transcript.insert("end", f"  ✓ Применён урок: {scope} · {fmt} · рев. {rev}\n\n", "lesson_applied")
        self.transcript.configure(state="disabled")
        self.transcript.see("end")

    def _transcript(self, speaker: str, content: str) -> None:
        self.transcript.configure(state="normal")
        self.transcript.insert("end", f"{speaker}\n", "speaker")
        self.transcript.insert("end", content)
        if content:
            self.transcript.insert("end", "\n\n")
        self.transcript.configure(state="disabled")
        self.transcript.see("end")

    def _attach_lesson_observation_to_history(self, history: list[dict], assistant_count_before: int, observation: dict) -> None:
        """
        Attach lesson observation to the specific assistant message in history that was added
        by the completed turn. Matches by comparing with local history before the turn.
        Only attaches if observation is valid and exactly one new assistant message was added.
        """
        # Guard against None observation
        if not observation:
            return

        # Strict validation of observation fields
        required_fields = ("lesson_id", "revision", "scope", "response_format", "observed_matches_format")
        if not all(k in observation for k in required_fields):
            return
        if observation.get("observed_matches_format") is not True:
            return
        if observation.get("response_format") not in ("single_line", "bullet_list"):
            return
        if not isinstance(observation.get("revision"), int) or observation["revision"] < 1:
            return
        if not isinstance(observation.get("scope"), str) or not observation["scope"]:
            return

        # Get assistant messages from local history BEFORE the turn
        local_assistant_messages = [item for item in self.history if item.get("role") == "assistant"]
        
        # Get assistant messages from new history (from Core)
        new_assistant_messages = [item for item in history if item.get("role") == "assistant"]

        # Find the new assistant message by comparing with local history
        # The new message is the one in new history that wasn't in local history
        # (or the last one if we can't determine by content)
        new_assistant_msg = None
        
        # Create a set of (role, content) pairs from local assistant messages for quick lookup
        local_assistant_contents = set(
            (item.get("role"), item.get("content")) 
            for item in local_assistant_messages
        )
        
        # Find the first assistant message in new history not in local history
        for msg in new_assistant_messages:
            if (msg.get("role"), msg.get("content")) not in local_assistant_contents:
                new_assistant_msg = msg
                break
        
        # Fallback: if all messages exist in local history (unlikely but possible with duplicates),
        # the new message is the last assistant message
        if new_assistant_msg is None and new_assistant_messages:
            new_assistant_msg = new_assistant_messages[-1]
        
        if new_assistant_msg is None:
            return
            
        new_assistant_msg["lesson_observation"] = observation

    def _attach_lesson_observation_to_last_assistant(self, observation: dict) -> None:
        """Legacy method kept for compatibility; attaches to last assistant in self.history if valid."""
        # Strict validation of observation fields (legacy mode: lenient for backward compat)
        required_fields = ("revision", "scope", "response_format", "observed_matches_format")
        if not all(k in observation for k in required_fields):
            return
        if observation.get("observed_matches_format") is not True:
            return
        if observation.get("response_format") not in ("single_line", "bullet_list"):
            return
        if not isinstance(observation.get("revision"), int) or observation["revision"] < 1:
            return
        if not isinstance(observation.get("scope"), str) or not observation["scope"]:
            return

        # Find the LAST assistant message in history (legacy behavior)
        for item in reversed(self.history):
            if item.get("role") == "assistant":
                item["lesson_observation"] = observation
                break

    def _append_delta(self, content: str) -> None:
        self.transcript.configure(state="normal")
        self.transcript.insert("end", content)
        self.transcript.configure(state="disabled")
        self.transcript.see("end")

    def _busy(self, busy: bool, text: str) -> None:
        self.operation_busy = busy
        self.status.set(text)
        self._update_navigation_controls()
        unavailable = busy or not self.client or not self.navigation_history_ready
        self.refresh_button.configure(state="disabled" if unavailable or self.pending else "normal")
        self.profile_button.configure(state="disabled" if unavailable else "normal")
        self.retry_button.configure(state="normal" if not busy and self.pending else "disabled")
        if self.pending and not busy:
            self.retry_button.pack(side="left", padx=(8, 0))
        else:
            self.retry_button.pack_forget()
        self.send_button.configure(state="disabled" if unavailable or self.pending else "normal")
        self.model_picker.configure(state="disabled" if unavailable or self.pending or not self.providers else "normal")


def _provider_label(item: dict) -> str:
    return f"{item['provider_id']} — {item['provider_type']} — {item['model_id']}"


def _safe_message(error: Exception) -> str:
    if isinstance(error, LilaApiError):
        return error.detail[:300]
    if isinstance(error, (ValueError, RuntimeError)):
        return str(error)[:300]
    return "Не удалось выполнить запрос. Проверь настройки и состояние Core."


def main() -> None:
    root = tk.Tk()
    LilaDesktopApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
