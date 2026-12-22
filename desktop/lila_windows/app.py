"""Tkinter shell for the shared Lila Core; no credentials are written to disk."""

from __future__ import annotations

import ctypes
import base64
from ctypes import wintypes
from collections.abc import Callable
from inspect import signature
from sqlite3 import DatabaseError
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Literal
import uuid

from .voice import dictate
from .playback import SpeechPlayback
from .credentials import load_desktop_token
from .cold_recovery import RecoveryAttempt, check_saved_response
from .client import (ConnectionSettings, LilaApiError, LilaClient, LilaRouteMismatch,
                     LilaRouteUnsupported, stable_conversation_id, present_core_route)
from .task_window import TaskWindow
from .review_window import IdentityReviewWindow
from .image_window import ImageHistoryScope, ImageHistoryWindow, preview_subsample
from .provider_window import ProviderSettingsWindow
from .conversation_directory import ConversationDirectoryWindow
from .conversation_timeline import merge_conversation_timeline, can_preview_image
from .m01_backup_panel import M01BackupPanel
from .m01_operator_composition import M01OperatorComposition, ROOT_ENV
from .route_draft_slots import Attempt, Draft, Scope, Slots


_HAS_STT_CHOICES = 'engine' in signature(dictate).parameters



class LilaDesktopApp:
    def __init__(
        self, root: tk.Tk, *, m01_trusted_root: str | None = None,
        cold_send_preflight: Callable[[LilaClient, Scope, str, tuple[str, str]], bool | Literal["occupied"]] | None = None,
        cold_display_observer: Callable[[LilaClient, Scope, str, str], None] | None = None,
        cold_saved_attempt: Callable[[], RecoveryAttempt | None] | None = None,
    ):
        self.root = root
        # Unset in the normal launcher. A test composition must independently
        # verify the authoritative Core scope before storing these identifiers.
        self._cold_send_preflight = cold_send_preflight
        self._cold_display_observer = cold_display_observer
        self._cold_saved_attempt = cold_saved_attempt
        self._cold_lookup_job = None
        self._cold_attempt: tuple[LilaClient, Scope, str] | None = None
        self.root.title("Lila — Galaxy")
        self.root.geometry("860x660")
        self.root.minsize(580, 420)
        self.history: list[dict] = []
        self.history_hidden = False
        self._timeline_image_jobs: list[dict] = []
        self._timeline_image_scope: ImageHistoryScope | None = None
        self._timeline_image_serial=0
        self._timeline_previews: dict = {}
        self._timeline_preview_pending: set = set()
        self.events: queue.Queue = queue.Queue()
        self._m01_panel = M01BackupPanel(root, self.events)
        self._m01_selection = M01OperatorComposition(self, m01_trusted_root)
        self.client: LilaClient | None = None
        self.tasks_window: TaskWindow | None = None
        self.identity_review_window: IdentityReviewWindow | None = None
        self.image_history_window: ImageHistoryWindow | None = None
        self.provider_settings_window: ProviderSettingsWindow | None = None
        self._image_drafts: dict = {}
        self.conversation_id: str | None = None
        self.main_conversation_id: str | None = None
        self.navigation_generation = 0
        self.navigation_history_ready = True
        self.navigation_model_sync = False
        self.pending_model_selection: tuple[str, str] | None = None
        self.providers: list[dict] = []
        self._managed_local_catalog = False
        self.last_answer = ''
        self.speaking = False
        self.playback: SpeechPlayback | None = None
        self._auto_speech_enabled = tk.BooleanVar(root, value=False)
        self._auto_speech_attempt: tuple | None = None
        self._auto_playback: SpeechPlayback | None = None
        self.dictation_stop: threading.Event | None = None
        self.operation_busy = False
        self._connection_pending = False
        self.pending: tuple[str, str, str | None, str | None, str | None] | None = None
        self._server_observed_key: str | None = None
        self.route_slots = Slots()
        self._strict_reselect_required: Scope | None = None
        self.report_review_id: str | None = None
        self.lesson_scope: str | None = None
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.bind("<FocusOut>", lambda _: self.root.after_idle(self._check_auto_speech_focus), add="+")
        self.root.after(50, self._apply_dark_frame, self.root)
        self.root.after(75, self._drain_events)
        self.root.after(0, self._connect_saved_token)

    def _choose_m01_snapshot(self) -> None:
        outcome = self._m01_selection.choose(lambda: simpledialog.askstring(
            "Выбор снимка M01",
            "Относительное имя снимка в настроенном доверенном каталоге (через /):",
            parent=self.root,
        ))
        if outcome != "SUPERSEDED":
            self._m01_panel.open()

    def bind_m01_readonly(self, authority, source, snapshot=None) -> bool:
        """Explicit trusted local M01 composition; call only on the UI thread."""
        return self._m01_panel.bind(authority, source, snapshot)

    def set_m01_snapshot(self, snapshot) -> None:
        """The trusted selection owner supplies the new immutable snapshot."""
        self._m01_panel.set_snapshot(snapshot)

    def unbind_m01_readonly(self) -> None:
        self._m01_panel.unbind()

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
        menu.add_command(label="Список диалогов Core", command=self._open_conversation_directory)
        menu.add_command(label="Изображения текущего чата", command=self._open_images)
        menu.add_command(label="Обновить изображения в ленте", command=self._refresh_image_timeline)
        menu.add_command(label="Скрыть изображения в ленте", command=self._hide_image_timeline)
        menu.add_command(label="Сверить учётную запись Core", command=self._check_client_identity)
        menu.add_command(label="Настройки текстовых провайдеров Core", command=self._open_provider_settings)
        menu.add_command(label="Состояние резервных копий", command=self._m01_panel.open)
        menu.add_command(label="Выбрать снимок M01", command=self._choose_m01_snapshot)
        menu.add_command(label="Отозвать выбор M01", command=self._m01_selection.revoke)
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
        self.core_ca = tk.StringVar()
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
            ("Публичный CA Core (HTTPS localhost)",self.core_ca,6),
        )
        for label, variable, row in fields:
            ttk.Label(connection, text=label).grid(row=row, column=0, sticky="w", padx=8, pady=3)
            entry = ttk.Entry(connection, textvariable=variable, show="•" if row in {4, 5} else "")
            entry.grid(row=row, column=1, sticky="ew", padx=8, pady=3)
        ttk.Button(connection,text="Выбрать",command=lambda:self.core_ca.set(
            filedialog.askopenfilename(parent=self.settings_window,filetypes=[("Public CA certificate","*.pem *.crt *.cer *.der"),("All files","*.*")])
        )).grid(row=6,column=2,padx=8)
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
        self.identity_review_button = ttk.Button(model_row, text="Предложения", command=self._open_identity_review, state="disabled")
        self.identity_review_button.pack(side="left", padx=(8, 0))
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
        self.retry_button = ttk.Button(action_row, text="Проверить ответ", command=self._retry, state="disabled")
        self.previous_launch_button = None
        if self._cold_saved_attempt is not None:
            self.previous_launch_button = ttk.Button(
                action_row, text="Проверить ответ из прошлого запуска",
                command=self._retry_previous_launch, state="disabled",
            )
            self.previous_launch_button.pack(side="left", padx=(8, 0))
            self._cold_preview_panel = ttk.LabelFrame(input_row, text="Ответ из прошлого запуска")
            self._cold_preview_text = ScrolledText(self._cold_preview_panel, height=5, wrap="word", state="disabled")
            self._cold_preview_text.pack(fill="both", expand=True)
        self.report_attachment = ttk.Button(action_row, text="Убрать проверку", command=self._clear_report_attachment)
        self.lesson_attachment = ttk.Button(action_row, command=self._clear_lesson_scope)
        self.strict_route = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.settings_window, text="Проверять точную модель при удалённой отправке",
                        variable=self.strict_route, command=self._strict_route_changed).pack(anchor="w", padx=12)
        ttk.Button(self.settings_window, text="Подтвердить выбранную модель", command=self._select_model
                   ).pack(anchor="w", padx=12)
        self.restore_route_draft_button = ttk.Button(action_row, text="Вернуть черновик",
                                                     command=self._restore_rejected_route_draft)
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
        ttk.Checkbutton(
            action_row, text="Читать новые ответы", variable=self._auto_speech_enabled,
            command=self._auto_speech_changed,
        ).pack(side="left", padx=(8, 0))

    def _open_settings(self) -> None:
        self.settings_window.deiconify()
        self.settings_window.lift()
        self.settings_window.after_idle(self._apply_dark_frame, self.settings_window)

    def _open_identity_review(self) -> None:
        if self.client is None or not self.client.settings.is_local or self.operation_busy:
            return
        existing = self.identity_review_window
        if existing is not None and existing.winfo_exists():
            if existing._active():
                existing.lift()
                return
            existing.destroy()
        self.identity_review_window = IdentityReviewWindow(self.root, lambda: self.client)

    def _clear_identity_review(self) -> None:
        review = self.identity_review_window
        self.identity_review_window = None
        if review is not None and review.winfo_exists():
            review.destroy()

    def _sync_task_window_chat(self) -> None:
        window = getattr(self, "tasks_window", None)
        if window is None or not window.winfo_exists():
            return
        if window.client is not self.client:
            window.destroy()
            self.tasks_window = None
            return
        # Defaults for future forms only. Existing forms own their captured chat.
        window.conversation_id = self.conversation_id

    def _open_provider_settings(self) -> None:
        client=self.client
        if client is None or client.session is None or not self.conversation_id or not self._model_change_allowed():
            return
        existing=getattr(self,"provider_settings_window",None)
        if existing and existing.winfo_exists():
            if existing._active():existing.lift();return
            existing.destroy()
        scope=ImageHistoryScope(client,client.session,self.conversation_id,self.navigation_generation)

        def selected(row):
            if not scope.matches(self.client,self.conversation_id,self.navigation_generation):
                return
            # Core stores the selected owner-managed route. Do not send an old
            # operator model ID in a local-auth turn after this selection.
            if client.settings.is_local and not self._managed_local_catalog:
                self._managed_local_catalog=True
                self.providers=[]
            self.providers=[p for p in self.providers if p["provider_id"]!=row["provider_id"]]+[row]
            self.model_choice.set(_provider_label(row))
            self._strict_reselect_required=None
            self._busy(False,"Выбрана в Core: "+str(row["model_id"]))

        self.provider_settings_window=ProviderSettingsWindow(self.root,scope,
            lambda:(self.client,self.conversation_id,self.navigation_generation),selected)

    def _check_client_identity(self) -> None:
        client=self.client
        if client is None or client.session is None or self.operation_busy:
            return
        scope=Scope(self.navigation_generation,self.conversation_id)
        session=client.session
        self._busy(True,"Сверяю учётную запись Core…")
        self._run_api("client_identity_checked",lambda:(client,session,scope,client.get_client_identity()))

    def _open_images(self,job:dict|None=None) -> None:
        client = self.client
        if client is None or client.session is None or not self.conversation_id or not self.navigation_history_ready:
            messagebox.showinfo("Изображения", "Сначала открой чат Core.", parent=self.root)
            return
        existing = getattr(self, "image_history_window", None)
        if existing is not None and existing.winfo_exists():
            if existing._active():
                existing.lift()
                if job is not None:existing.focus_job(job)
                return
            existing.destroy()
        scope = ImageHistoryScope(client, client.session, self.conversation_id, self.navigation_generation)
        self.image_history_window = ImageHistoryWindow(
            self.root, scope, lambda: (self.client, self.conversation_id, self.navigation_generation),
            self._image_drafts,
        )
        if job is not None:self.image_history_window.focus_job(job)

    def _refresh_image_timeline(self) -> None:
        client=self.client
        if client is None or client.session is None or not self.conversation_id or not self.navigation_history_ready or self.operation_busy or self.pending:
            return
        scope=ImageHistoryScope(client,client.session,self.conversation_id,self.navigation_generation)
        serial=getattr(self,"_timeline_image_serial",0)+1
        self._timeline_image_serial=serial
        self._timeline_preview_pending=set()
        def load():
            try:
                page=client.get_image_history(scope.conversation_id)
                self.events.put(("image_timeline",serial,scope,page,None))
            except Exception as error:
                self.events.put(("image_timeline",serial,scope,None,_safe_message(error)))
        self.status.set("Сверяю последние 10 заданий изображений Core…")
        threading.Thread(target=load,daemon=True).start()

    def _preview_timeline_image(self,scope,job:dict) -> None:
        if (scope is None or scope!=getattr(self,"_timeline_image_scope",None) or
            not scope.matches(self.client,self.conversation_id,self.navigation_generation) or
            self.operation_busy or self.pending or not can_preview_image(job)):return
        identity=job["job_id"]
        if not any(row==job for row in self._timeline_image_jobs):return
        if identity in self._timeline_previews or identity in self._timeline_preview_pending:return
        serial=self._timeline_image_serial
        if len(self._timeline_previews)+len(self._timeline_preview_pending)>=4:
            self.status.set("До четырёх превью в ленте; обнови ленту или открой оригинал в каталоге.")
            return
        self._timeline_preview_pending.add(identity)
        def load():
            try:
                data=scope.client.get_image_asset(job)
                self.events.put(("image_timeline_preview",serial,scope,job,data,None))
            except Exception:
                self.events.put(("image_timeline_preview",serial,scope,job,None,"Превью недоступно; изображение не подтверждено."))
        threading.Thread(target=load,daemon=True).start()

    def _hide_image_timeline(self) -> None:
        if self.operation_busy or self.pending:return
        self._timeline_image_jobs=[]
        self._timeline_image_scope=None
        self._timeline_image_serial=getattr(self,"_timeline_image_serial",0)+1
        self._timeline_previews={};self._timeline_preview_pending=set()
        self._render_history(self.history)

    def _clear_images(self) -> None:
        self._timeline_image_jobs=[]
        self._timeline_image_scope=None
        self._timeline_image_serial=getattr(self,"_timeline_image_serial",0)+1
        self._timeline_previews={};self._timeline_preview_pending=set()
        existing = getattr(self, "image_history_window", None)
        self.image_history_window = None
        if existing is not None and existing.winfo_exists():
            existing.destroy()

    def _open_tasks(self) -> None:
        if self.client is None:
            return
        self._sync_task_window_chat()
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
        self._clear_cold_preview()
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

    def _strict_enabled(self) -> bool:
        option = getattr(self, "strict_route", None)
        return bool(self.client is not None and (
            (self.client.settings.is_local and getattr(self,"_managed_local_catalog",False))
            or (not self.client.settings.is_local and option is not None and option.get())))

    def _strict_needs_reselect(self) -> bool:
        needed = getattr(self, "_strict_reselect_required", None)
        return bool(needed is not None and needed == Scope(self.navigation_generation, self.conversation_id))

    def _strict_route_changed(self) -> None:
        if not self.operation_busy:
            self._busy(False, self.status.get())

    def _held_route_draft(self) -> bool:
        slots = getattr(self, "route_slots", None)
        return slots is not None and slots.rejected is not None

    def _restore_rejected_route_draft(self, *, announce: bool = True) -> bool:
        if self.operation_busy or self.pending or not self.navigation_history_ready:
            return False
        editor = Draft(self.message.get(), self.report_review_id, self.lesson_scope)
        scope = Scope(self.navigation_generation, self.conversation_id)
        slots, restored = self.route_slots.restore_into_empty_editor(scope, editor)
        if slots is self.route_slots:
            if announce and self._held_route_draft():
                self.status.set("Отклонённый текст сохранён отдельно. Чтобы вернуть его, освободите поле ввода и вложения.")
            return False
        self.route_slots = slots
        self.message.set(restored.text)
        if restored.report:
            self._attach_report(restored.report)
        if restored.lesson:
            self._attach_lesson_scope(restored.lesson)
        if announce:
            self._busy(False, "Черновик возвращён. Подтвердите модель перед новой отправкой.")
        return True

    def _navigation_allowed(self) -> bool:
        return bool(self.client and self.main_conversation_id and not self.operation_busy
                    and not self.pending and not self._held_route_draft()
                    and self.dictation_stop is None and not self.speaking)

    def _update_navigation_controls(self) -> None:
        allowed = self._navigation_allowed()
        self.new_chat_button.configure(state="normal" if allowed else "disabled")
        can_return = allowed and (self.conversation_id != self.main_conversation_id
                                  or not self.navigation_history_ready)
        self.main_chat_button.configure(state="normal" if can_return else "disabled")
        # Do not let an old dictation result become a draft for a different owner.
        self.connect_button.configure(state="disabled" if (self.operation_busy
                                      or self._held_route_draft() or self.dictation_stop is not None or self.speaking) else "normal")

    def _reset_conversation(self, history: list[dict]) -> None:
        self._auto_speech_attempt = None
        enabled = getattr(self, "_auto_speech_enabled", None)
        if enabled is not None:
            enabled.set(False)
        self._stop_auto_speech()
        self._clear_cold_preview()
        self.pending = None
        self.route_slots = Slots()
        self._strict_reselect_required = None
        self._server_observed_key = None
        self.pending_model_selection = None
        self.message.set("")
        self._clear_report_attachment()
        self._clear_lesson_scope()
        self.history_hidden = False
        self._render_history(history)

    def _open_conversation_directory(self) -> None:
        client=self.client
        if client is None or client.session is None or not self.conversation_id or not self._navigation_allowed():
            return
        scope=ImageHistoryScope(client,client.session,self.conversation_id,self.navigation_generation)
        def current():return self.client,self.conversation_id,self.navigation_generation
        def open_chat(identifier):
            if scope.matches(*current()) and self._navigation_allowed() and identifier!=self.conversation_id:
                self._switch_chat(identifier,new=False)
        ConversationDirectoryWindow(self.root,scope,current,self.main_conversation_id,open_chat)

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
        managed = bool(getattr(self,"_managed_local_catalog",False))
        self.navigation_generation += 1
        self._clear_images()
        generation = self.navigation_generation
        self.conversation_id = conversation_id
        self._sync_task_window_chat()
        self.navigation_history_ready = False
        self.navigation_model_sync = True
        self._reset_conversation([])
        if getattr(self,"_managed_local_catalog",False):
            self.model_choice.set("Выберите провайдер и модель Core")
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
                if not managed:
                    self.events.put(("navigation_history", generation, client, conversation_id, history, None))
                    return
                # Both reads are owner-scoped and do not call the model or write
                # the user's previously chosen route. History remains readable
                # even if the catalog or previous choice cannot be confirmed.
                rows, selection, model_error = [], {}, None
                try:
                    rows = [row for row in client.list_provider_settings() if row["enabled"]]
                    if not new:
                        selection = client.get_selected_model(conversation_id)
                except Exception as error:
                    model_error = _safe_message(error)
                self.events.put(("navigation_history", generation, client, conversation_id,
                                 history, None, (rows, selection, model_error)))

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
        if self.operation_busy or self._held_route_draft() or self.dictation_stop is not None or self.speaking:
            return
        if self.pending:
            # Keep the old client and retry state until the replacement connection
            # has authenticated and loaded its main history successfully.
            pending, client, generation = self.pending, self.client, self.navigation_generation
            saved = getattr(self, "_cold_attempt", None)
            retained = (saved is not None and saved[0] is client
                        and saved[1] == Scope(generation, self.conversation_id) and saved[2] == pending[1])
            consequence = (
                "Запись о запросе сохранена. После переподключения сверить её можно только "
                "в исходном чате при совпадении учётной записи и базы. "
                if retained else
                "После успешного переподключения проверить этот запрос в Desktop уже не получится. "
            )
            if not messagebox.askyesno(
                "Переподключиться?" if retained else "Прекратить локальную проверку ответа?",
                consequence + "Ход на сервере не отменяется. "
                "Если подключение не удастся, проверка останется доступна. Продолжить?",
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
        ca_variable=getattr(self,"core_ca",None)
        ca_file=ca_variable.get().strip() if ca_variable is not None else ""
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
        self._clear_images()

        def work():
            try:
                if token.strip() or not email.strip():
                    client = LilaClient(ConnectionSettings(fields[0],local_ca_file=ca_file))
                    client.connect_local(token)
                    conversation_id = stable_conversation_id(client.session.user_id)
                    history = client.get_history(conversation_id)
                    try:
                        rows=client.list_provider_settings()
                    except LilaApiError as error:
                        if error.status!=404:raise
                        rows=[]
                    managed=bool(rows)
                    providers=[row for row in rows if row["enabled"]]
                    selection=client.get_selected_model(conversation_id) if managed else {}
                    self.events.put(("connected", client, conversation_id, providers, selection, history, managed))
                else:
                    client = LilaClient(ConnectionSettings(*fields,local_ca_file=ca_file))
                    session = client.login(email, password)
                    conversation_id = stable_conversation_id(session.user_id)
                    providers = client.list_providers()
                    selection = client.get_selected_model(conversation_id)
                    history = client.get_history(conversation_id)
                    self.events.put(("connected", client, conversation_id, providers, selection, history))
            except Exception as error:
                self.events.put(("connection_failure", "Не удалось подключиться", _safe_message(error)))

        self._connection_pending = True
        threading.Thread(target=work, daemon=True).start()

    def _load_catalog(self) -> None:
        if not self.client or self.operation_busy or self.pending or not self.navigation_history_ready:
            return
        self._busy(True, "Загружаю провайдеры…")
        client=self.client
        if client.settings.is_local:
            def load():
                try:rows=client.list_provider_settings()
                except LilaApiError as error:
                    if error.status!=404:raise
                    rows=[]
                if rows or self._managed_local_catalog:
                    return [row for row in rows if row["enabled"]],True
                return client.list_local_models(),False
            self._run_api("local_catalog",load)
        else:self._run_api("catalog",client.list_providers)

    def _dictate(self) -> None:
        if self.dictation_stop is not None:
            self.dictation_stop.set()
            return
        if self.speaking or getattr(self, "_connection_pending", False):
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
        self._clear_images()
        self._clear_identity_review()
        try:
            self._m01_selection.shutdown()
        finally:
            self._m01_panel.shutdown()
        if self.playback is not None:
            self.playback.stop()
        if self.dictation_stop is not None:
            self.dictation_stop.set()
        self.root.destroy()

    def _auto_speech_foreground(self) -> bool:
        focused = self.root.focus_get()
        return focused is not None and focused.winfo_toplevel() is self.root

    def _stop_auto_speech(self) -> None:
        playback = getattr(self, "_auto_playback", None)
        if playback is not None and playback is self.playback:
            playback.stop()

    def _check_auto_speech_focus(self) -> None:
        if not self._auto_speech_foreground():
            self._stop_auto_speech()

    def _auto_speech_changed(self) -> None:
        if not self._auto_speech_enabled.get():
            self._auto_speech_attempt = None
            self._stop_auto_speech()

    def _maybe_auto_speak(self, attempt, result, replay) -> None:
        if attempt is None or attempt is not getattr(self, "_auto_speech_attempt", None):
            return
        self._auto_speech_attempt = None
        client, scope, _ = attempt
        if (client is not self.client or scope != Scope(self.navigation_generation, self.conversation_id)
                or replay is not None or not result or not self.last_answer
                or result.get("text") != self.last_answer or self.history_hidden
                or not self._auto_speech_enabled.get() or self.playback is not None
                or self.dictation_stop is not None or not self._auto_speech_foreground()):
            return
        self._speak_answer()
        self._auto_playback = self.playback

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
        kinds={"Все типы":None,"Факт":"fact","Гипотеза":"hypothesis","Предпочтение":"preference","Инструкция":"instruction","Наблюдение":"observation"}
        layers={"Все слои":None,"Рабочий":"working","Эпизодический":"episodic","Семантический":"semantic",
                "Автобиографический":"autobiographical","Процедурный":"procedural","Индекс":"index","Архивный":"archival"}
        kind_filter=tk.StringVar(value="Все типы");layer_filter=tk.StringVar(value="Все слои");date_filter=tk.StringVar()
        filters=ttk.Frame(window);filters.pack(fill="x",padx=10,pady=(4,0))
        ttk.Combobox(filters,textvariable=kind_filter,values=tuple(kinds),state="readonly",width=16).pack(side="left")
        ttk.Combobox(filters,textvariable=layer_filter,values=tuple(layers),state="readonly",width=19).pack(side="left",padx=5)
        ttk.Label(filters,text="На дату (ГГГГ-ММ-ДД):").pack(side="left")
        ttk.Entry(filters,textvariable=date_filter,width=13).pack(side="left",padx=5)
        ttk.Label(window,text="Пустая дата: сейчас. Дата: полночь местного времени.").pack(anchor="w",padx=10)
        results = tk.Listbox(window, activestyle="dotbox", exportselection=False)
        results.pack(fill="both", expand=True, padx=10, pady=10)
        records: list[dict] = []
        status_text = tk.StringVar()
        ttk.Label(window, textvariable=status_text).pack(anchor="w", padx=10)
        busy = False

        def request(action, completed, failed=None) -> None:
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
                    if failed is not None:
                        failed(error)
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
                kind=kinds[kind_filter.get()];layer=layers[layer_filter.get()]
                date=date_filter.get().strip()
                try:
                    from datetime import datetime
                    value=int(datetime.strptime(date,"%Y-%m-%d").timestamp()*1000) if date else None
                    if value is not None and value<0:raise ValueError()
                except (ValueError,OverflowError,OSError):
                    status_text.set("Введи дату ГГГГ-ММ-ДД после 1970.");return
                request(lambda:client.search_memories(text,state=state,kind=kind,layer=layer,valid_at_ms=value),display)
            else:
                status_text.set("Введи текст для поиска.")

        def review_duplicates() -> None:
            def show(plan):
                dialog=tk.Toplevel(window)
                dialog.title("Проверка совпадений памяти")
                dialog.geometry("660x400");dialog.transient(window);dialog.grab_set()
                ttk.Label(dialog,text="Предложения для сравнения. Ни одна запись не изменена.",wraplength=620).pack(padx=12,pady=8,anchor="w")
                pairs=plan["proposals"]
                choices=tk.Listbox(dialog,exportselection=False)
                choices.pack(fill="both",expand=True,padx=12,pady=6)
                for index,pair in enumerate(pairs,1):
                    reason="Текст совпадает" if pair["reason"]=="exact_text_duplicate" else "Возможное смысловое совпадение"
                    choices.insert("end",f'{index}. {reason} · {pair["kind"]}')
                note=f'Рассмотрено записей: {plan["candidate_count"]}; предложений: {len(pairs)}.'
                if plan["truncated"]:note+=" Показана ограниченная выборка."
                ttk.Label(dialog,text=note,wraplength=620).pack(padx=12,anchor="w")
                dialog_status=tk.StringVar()
                ttk.Label(dialog,textvariable=dialog_status,wraplength=620).pack(padx=12,pady=4,anchor="w")
                def compare():
                    selection=choices.curselection()
                    if not selection:return
                    pair=pairs[selection[0]]
                    def load():
                        return [client.get_memory_record(pair["first_memory_id"]),
                                client.get_memory_record(pair["second_memory_id"])]
                    def opened(found):
                        if not dialog.winfo_exists():return
                        dialog.destroy()
                        display(found)
                        status_text.set("Сравни две текущие записи и источники. Предложение само ничего не меняет.")
                    request(load,opened,lambda error:dialog_status.set(error) if dialog.winfo_exists() else None)
                ttk.Button(dialog,text="Сравнить записи",command=compare).pack(anchor="e",padx=12,pady=8)
            request(client.list_memory_consolidation_proposals,show)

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
                current=client.get_memory_record(memory_id)
                task_source=None
                source_error=False
                try:
                    task_source=client.verify_memory_task_source(current)
                except LilaApiError:
                    source_error=True
                return current,client.get_memory_evidence(memory_id),client.get_memory_revisions(memory_id),task_source,source_error

            def show(details) -> None:
                current,evidence,revisions,task_source,source_error = details
                detail_window = tk.Toplevel(window)
                detail_window.title("Источники и версии")
                detail_window.geometry("680x460")
                display_text = ScrolledText(detail_window, wrap="word")
                display_text.pack(fill="both", expand=True, padx=10, pady=10)
                from datetime import datetime
                meta=current.get("metadata") or {}
                def stamp(value):
                    if value is None:return "без границы"
                    try:return datetime.fromtimestamp(value/1000).strftime("%d.%m.%Y %H:%M")
                    except (ValueError,OverflowError,OSError,TypeError):return "неизвестно"
                lines=[current["content"],"",
                       f"Тип: {meta.get('kind') or 'не задан'} · Слой: {meta.get('layer') or 'не задан'}",
                       f"Срок: {stamp(meta.get('valid_from_ms'))} — {stamp(meta.get('valid_until_ms'))} (конец не включён)"]
                confidence=meta.get("confidence")
                if isinstance(confidence,(int,float)) and 0<=confidence<=1:lines.append(f"Оценка уверенности Core: {confidence:.0%}")
                if task_source:
                    lines.extend(["",f"Источник задачи Core: {task_source['task_id']} · ревизия {task_source['revision']}",
                                  f"Core подтвердил {task_source['criteria']} критериев связанной задачи; это не подтверждает последующие правки текста."])
                elif source_error:
                    lines.extend(["","Core не подтвердил источник задачи. Не считать его проверенным."])
                lines.extend(["","Исходные сообщения"])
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
            memory_id = item["memory_id"]

            def open_editor(state) -> None:
                saved_content, marker = state
                editor = tk.Toplevel(window)
                editor.title("Исправить воспоминание")
                editor.geometry("620x280")
                entry = ScrolledText(editor, wrap="word")
                entry.pack(fill="both", expand=True, padx=10, pady=10)
                entry.insert("1.0", saved_content)
                editor_status = tk.StringVar()
                ttk.Label(editor, textvariable=editor_status, wraplength=560).pack(anchor="w", padx=10)

                def save() -> None:
                    text = entry.get("1.0", "end-1c")
                    expected = marker

                    def saved(new_marker) -> None:
                        nonlocal marker
                        marker = new_marker
                        if editor.winfo_exists():
                            if entry.get("1.0", "end-1c") == text:
                                editor.destroy()
                            else:
                                editor_status.set("Отправленная версия сохранена. Новый черновик остался здесь.")
                        run_search()

                    def failed(error) -> None:
                        if editor.winfo_exists():
                            editor_status.set(error)

                    request(lambda: client.save_guarded_memory_content(memory_id, text, expected), saved, failed)

                ttk.Button(editor, text="Сохранить", command=save).pack(anchor="e", padx=10, pady=(0, 10))
                entry.focus_set()

            request(lambda: client.get_memory_edit_state(memory_id), open_editor)

        def update_state(state: str) -> None:
            item = selected_record()
            if item is not None:
                request(lambda: client.set_memory_state(item["memory_id"], state), lambda _result: run_search())

        def resolve_selected_dispute() -> None:
            item=selected_record()
            if busy or item is None:return
            if item.get("state")!="disputed" or not item.get("related_memory_ids"):
                status_text.set("Выбери спорную запись со связанным воспоминанием.");return
            first=item["memory_id"];links=tuple(item["related_memory_ids"])
            session=client.session
            chooser=tk.Toplevel(window);chooser.title("Выбери связанную спорную запись");chooser.transient(window)
            chosen=tk.StringVar(value=links[0])
            ttk.Combobox(chooser,textvariable=chosen,values=links,state="readonly",width=65).pack(padx=10,pady=8)
            def compare():
                second=chosen.get()
                if second not in links or client.session!=session:return
                chooser.destroy()
                def load():
                    return client.get_memory_edit_state(first),client.get_memory_edit_state(second)
                def review(pair):
                    if client.session!=session or self.client is not client or not window.winfo_exists():return
                    dialog=tk.Toplevel(window);dialog.title("Разрешить спор");dialog.transient(window);dialog.geometry("680x420")
                    ttk.Label(dialog,text="Выбранная запись станет активной. Вторая сохранится как заменённая; другие записи не меняются.",wraplength=650).pack(padx=10,pady=8)
                    for index, (content,_) in enumerate(pair):
                        box=ScrolledText(dialog,height=5,wrap="word");box.pack(fill="both",expand=True,padx=10,pady=4)
                        box.insert("1.0",content);box.configure(state="disabled")
                        def choose(i=index):
                            if client.session!=session or not messagebox.askyesno("Подтвердить выбор?",
                                "Эта запись станет активной, другая заменённой. Обе исходные версии сохранятся.",parent=dialog):return
                            kept,rejected=(first,second) if i==0 else (second,first)
                            def resolve():
                                if client.session!=session:raise LilaApiError(None,"Сеанс изменился.")
                                return client.resolve_memory_dispute(kept,rejected,pair[i][1],pair[1-i][1],confirmed=True)
                            if dialog.winfo_exists():dialog.destroy()
                            request(resolve,lambda _result:run_search())
                        ttk.Button(dialog,text=f"Подтвердить запись {index+1}",command=choose).pack(pady=4)
                request(load,review)
            ttk.Button(chooser,text="Сравнить",command=compare).pack(pady=6)

        def delete_selected() -> None:
            item = selected_record()
            if item is None or busy:
                return
            memory_id=item["memory_id"]; session=client.session
            def review(state):
                if client.session!=session or self.client is not client or not window.winfo_exists():return
                content,marker=state
                if not messagebox.askyesno(
                    "Забыть текущую версию воспоминания?",
                    content+"\n\nЗапись и версии будут удалены из памяти; источники исключены из будущего воспроизведения. "
                    "Это может затронуть связанные записи с тем же источником. Переписка останется в истории. Отменить удаление нельзя.",
                    parent=window,
                ):return
                def remove():
                    if client.session!=session:raise LilaApiError(None,"Сеанс изменился. Удаление не отправлено.")
                    client.forget_guarded_memory(memory_id,marker,confirmed=True)
                request(remove,lambda _result:run_search())
            request(lambda:client.get_memory_edit_state(memory_id),review)

        ttk.Button(row, text="Искать", command=run_search).pack(side="left", padx=(8, 0))
        ttk.Button(row,text="Совпадения",command=review_duplicates).pack(side="left",padx=(8,0))
        actions = ttk.Frame(window)
        actions.pack(fill="x", padx=10, pady=(6, 10))
        for label, callback in (
            ("Источники и версии", open_details),
            ("Исправить", edit_selected),
            ("В архив", lambda: update_state("archived")),
            ("Активировать", lambda: update_state("active")),
            ("Удалить", delete_selected),
            ("Разрешить спор", resolve_selected_dispute),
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
        if self.client.settings.is_local and not getattr(self,"_managed_local_catalog",False):
            self.status.set("Модель выбрана для следующего сообщения")
            return
        if self._strict_enabled():
            client = self.client
            scope = Scope(self.navigation_generation, self.conversation_id)
            pair = (selected["provider_id"], selected["model_id"])
            self._strict_reselect_required = scope

            def confirm_choice():
                result = (client.select_text_provider_for_chat(scope.chat,*pair)
                          if client.settings.is_local else client.select_model(scope.chat,*pair))
                if (not isinstance(result, dict) or result.get("selected") is not True
                        or result.get("conversation_id") != scope.chat
                        or (result.get("provider_id"), result.get("model_id")) != pair):
                    raise LilaApiError(None, "Core не подтвердил точный выбор модели.")
                return client, scope

            self._busy(True, "Подтверждаю выбор модели…")
            self._run_api("strict_model_selected", confirm_choice)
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
        if self._held_route_draft():
            self.status.set("Сначала верните сохранённый отклонённый черновик.")
            return
        typed_message = self.message.get()
        message = typed_message.strip()
        if not message:
            return
        selected = self._selected_provider()
        local = self.client.settings.is_local
        strict = self._strict_enabled()
        if strict and self._strict_needs_reselect():
            self.status.set("Сначала подтвердите выбранную модель. Черновик сохранён.")
            return
        if strict and not selected:
            self.status.set("Сначала выберите точную модель. Черновик сохранён.")
            return
        preflight = getattr(self, "_cold_send_preflight", None)
        if preflight is not None and local and not selected:
            self.status.set("Сначала выберите модель для восстановления запроса. Черновик сохранён.")
            return
        key = str(uuid.uuid4())
        if strict or (local and preflight is not None):
            attempt = Attempt(
                Scope(self.navigation_generation, self.conversation_id), key,
                (selected["provider_id"], selected["model_id"]),
                Draft(typed_message, self.report_review_id, self.lesson_scope),
            )
            next_slots = self.route_slots.submitted(attempt) if strict else None
            if preflight is not None:
                try:
                    recorded = preflight(self.client, attempt.scope, key, attempt.route)
                except (DatabaseError, OSError, ValueError, RuntimeError):
                    recorded = False
                if recorded is not True:
                    self.status.set(
                        "Предыдущая попытка ещё не сверена. Черновик сохранён." if recorded == "occupied"
                        else "Не удалось сохранить попытку. Запрос не отправлен, черновик сохранён."
                    )
                    return
                self._cold_attempt = self.client, attempt.scope, key
            if next_slots is not None:
                self.route_slots = next_slots
        # Snapshot an explicit remote choice for initial navigation sync.
        self.pending_model_selection = (
            (selected["provider_id"], selected["model_id"])
            if selected and not local else None
        )
        # Store the count of assistant messages before sending the turn
        assistant_count_before = sum(1 for item in self.history if item.get("role") == "assistant")
        self.pending = (
            message, key, selected["model_id"] if selected and local and not strict else None,
            self.report_review_id, self.lesson_scope, assistant_count_before,
        )
        self._clear_report_attachment()
        self._clear_lesson_scope()
        enabled = getattr(self, "_auto_speech_enabled", None)
        self._auto_speech_attempt = (self.client, Scope(self.navigation_generation, self.conversation_id), key) if (
            enabled is not None and enabled.get()
        ) else None
        self._stop_auto_speech()
        self.message.set("")
        self._transcript("Вы", message)
        self._submit_pending()

    def _retry(self) -> None:
        if self.pending and not self.operation_busy:
            self._auto_speech_attempt = None
            self._submit_pending(reconcile=True)

    def _clear_cold_preview(self) -> None:
        panel = getattr(self, "_cold_preview_panel", None)
        if panel is not None:
            self._cold_preview_text.configure(state="normal")
            self._cold_preview_text.delete("1.0", "end")
            self._cold_preview_text.configure(state="disabled")
            panel.pack_forget()

    def _show_cold_preview(self, text: str) -> None:
        self._cold_preview_text.configure(state="normal")
        self._cold_preview_text.insert("1.0", text)
        self._cold_preview_text.configure(state="disabled")
        self._cold_preview_panel.pack(fill="x", pady=(8, 0))

    def _read_cold_saved_attempt(self) -> RecoveryAttempt | None:
        reader = getattr(self, "_cold_saved_attempt", None)
        if reader is None:
            return None
        try:
            attempt = reader()
        except (DatabaseError, OSError, ValueError):
            return None
        return attempt if isinstance(attempt, RecoveryAttempt) else None

    def _retry_previous_launch(self) -> None:
        client, chat = self.client, self.conversation_id
        if (client is None or chat is None or self.operation_busy or self.pending is not None
                or not self.navigation_history_ready or getattr(self, "_cold_lookup_job", None) is not None):
            return
        self._clear_cold_preview()
        saved = self._read_cold_saved_attempt()
        if saved is None or saved.scope.chat != chat:
            self._busy(False, "Для этого диалога нет сохранённой попытки.")
            return
        view, session, job = Scope(self.navigation_generation, chat), client.session, object()
        self._cold_lookup_job = job
        self._busy(True, "Проверяю сохранённый ответ без повторной отправки…")

        def work():
            result = None
            try:
                if client.session is session:
                    result = check_saved_response(client, view, saved)
            finally:
                self.events.put(("cold_lookup", job, client, session, view, saved, result))

        threading.Thread(target=work, daemon=True).start()

    def _finish_cold_lookup(self, event) -> None:
        _, job, client, session, view, saved, result = event
        if job is not getattr(self, "_cold_lookup_job", None):
            return
        self._cold_lookup_job = None
        current = Scope(self.navigation_generation, self.conversation_id)
        if (self.client is not client or client.session is not session or view != current
                or self.pending is not None or not self.navigation_history_ready
                or self._read_cold_saved_attempt() != saved or result is None):
            self._busy(False, "Сохранённый ответ не подтверждён для текущего диалога.")
            return
        text = result.text_for(client, current, saved)
        if text is not None:
            self._show_cold_preview(text)
            self._busy(False, "Сохранённый ответ подтверждён. Запрос не повторялся.")
        elif result.status == "pending":
            self._busy(False, "Исходный запрос ещё не завершён. Запрос не повторялся.")
        else:
            self._busy(False, "Исход сохранённого запроса неизвестен. Запрос не повторялся.")

    def _submit_pending(self, *, reconcile: bool = False) -> None:
        assert self.client is not None and self.conversation_id is not None and self.pending is not None
        message, key, model_id, report_review_id, lesson_scope, assistant_count_before = self.pending
        client, conversation_id = self.client, self.conversation_id
        model_selection = self.pending_model_selection if not reconcile and self.navigation_model_sync else None
        slots = getattr(self, "route_slots", None)
        candidate = slots.pending if slots else None
        strict_attempt = candidate if candidate is not None and candidate.key == key else None
        if strict_attempt is not None:
            model_selection = None  # never silently change the shared selection for a strict retry
        previously_observed = getattr(self, "_server_observed_key", None) == key
        origin = getattr(self, "_cold_attempt", None)
        observer = getattr(self, "_cold_display_observer", None)
        if (observer is None or origin is None or origin[0] is not client
                or origin[1] != Scope(self.navigation_generation, conversation_id) or origin[2] != key):
            origin = None

        speech_attempt = getattr(self, "_auto_speech_attempt", None) if not reconcile else None

        def complete(result, history, replay=None):
            event = ("turn_complete", result, history, assistant_count_before)
            if origin is not None:
                event += (replay, origin)
            elif replay is not None:
                event += (replay,)
            if speech_attempt is not None and result is not None:
                event = (*event[:4], replay, origin, speech_attempt)
            self.events.put(event)

        self._busy(True, "Проверяю состояние ответа…" if reconcile else "Лила отвечает…")
        if not reconcile:
            self._transcript("Лила", "")

        def work() -> None:
            try:
                if reconcile:
                    status, receipt = client.get_turn_receipt(conversation_id, key)
                    if status == "completed":
                        if (strict_attempt is not None
                                and (receipt.get("fallback_used",False) or (receipt.get("provider_id"), receipt.get("model_id")) != strict_attempt.route)):
                            self.events.put(("strict_receipt_route_unconfirmed", key))
                            return
                        try:
                            history = client.get_history(conversation_id)
                        except LilaApiError:
                            self.events.put(("completed_history_unavailable", key))
                            return
                        complete(None, history, (message, receipt["text"]))
                        return
                    if status == "pending":
                        self.events.put(("turn_pending", key))
                        return
                    if previously_observed and status == "missing":
                        self.events.put(("registered_turn_unconfirmed", key))
                        return
                    self.events.put(("turn_outcome_unknown", key))
                    return
                if model_selection is not None:
                    client.select_model(conversation_id, *model_selection)
                emit = lambda text: self.events.put(("delta", text))
                if strict_attempt is not None:
                    result = client.stream_turn_expected_route(
                        conversation_id, message, key, strict_attempt.route, emit,
                        report_review_id=report_review_id, lesson_scope=lesson_scope,
                    )
                else:
                    result = client.stream_turn(
                        conversation_id, message, key, emit, model_id=model_id,
                        report_review_id=report_review_id, lesson_scope=lesson_scope,
                    )
                try:
                    history = client.get_history(conversation_id)
                except LilaApiError:
                    if strict_attempt is None:
                        raise
                    # The exact Core response was already validated by the strict client.
                    self.events.put(("completed_history_unavailable", key))
                    return
                complete(result, history)
            except (LilaRouteMismatch, LilaRouteUnsupported) as error:
                if strict_attempt is not None and not reconcile:
                    self.events.put(("strict_route_refused", strict_attempt.scope, key, error.detail))
                else:
                    # A refusal of a later retry is not proof the first request did not reach Core.
                    self.events.put(("turn_failed", "Исход запроса ещё не подтверждён. Исходный ключ сохранён."))
            except Exception as error:
                self.events.put(("turn_failed", _safe_message(error)))

        threading.Thread(target=work, daemon=True).start()

    def _drain_events(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                name = event[0]
                if name == "cold_lookup":
                    self._finish_cold_lookup(event)
                elif name == "m01_ui":
                    self._m01_panel.dispatch(event[1])
                elif name == "connected":
                    self._connection_pending = False
                    _, client, conversation_id, providers, selection, history, *managed = event
                    self._managed_local_catalog=bool(managed and managed[0])
                    if self.tasks_window is not None and self.tasks_window.winfo_exists():
                        self.tasks_window.destroy()
                    # No authenticated Core-instance + owner pair is exposed by this client.
                    # Always use the newly connected session's existing main-chat ID.
                    self.navigation_generation += 1
                    self._clear_identity_review()
                    self._image_drafts = {}
                    self.client, self.conversation_id = client, conversation_id
                    self.main_conversation_id = conversation_id
                    self.navigation_history_ready = True
                    self.navigation_model_sync = False
                    self.providers = providers
                    self._reset_conversation(history)
                    if self._managed_local_catalog:
                        self.model_choice.set("Выберите провайдер и модель Core")
                    self._set_providers(providers)
                    if self._managed_local_catalog:
                        self._restore_managed_chat_selection(conversation_id,providers,selection)
                    elif selection.get("selected"):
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
                    # Provider discovery spends generation quota; only refresh on an explicit request.
                elif name == "navigation_history":
                    _, generation, client, conversation_id, history, error, *managed_result = event
                    if (generation != self.navigation_generation or client is not self.client
                            or conversation_id != self.conversation_id):
                        continue
                    self.navigation_history_ready = error is None
                    if error is None:
                        self._render_history(history)
                    text = (f"Не удалось загрузить историю: {error}" if error is not None
                            else ("Основной чат" if conversation_id == self.main_conversation_id else "Новый чат"))
                    if managed_result and self._managed_local_catalog and error is None:
                        rows, selection, model_error = managed_result[0]
                        self._restore_managed_chat_selection(conversation_id,rows,selection)
                        if model_error:
                            text += " · Выбор модели не подтверждён: " + model_error
                    if not self.operation_busy:
                        self._busy(False, text)
                    else:
                        self._update_navigation_controls()
                elif name == "image_timeline":
                    _,serial,scope,page,error=event
                    if serial!=getattr(self,"_timeline_image_serial",0) or not scope.matches(self.client,self.conversation_id,self.navigation_generation):continue
                    if error:
                        self.status.set("Изображения в ленте временно недоступны; текстовый чат не затронут.")
                    else:
                        self._timeline_image_scope=scope
                        self._timeline_image_jobs=page["jobs"]
                        self._timeline_previews={};self._timeline_preview_pending=set()
                        if not self.operation_busy and not self.pending:self._render_history(self.history)
                        self.status.set(f"В ленте {len(page['jobs'])} последних заданий изображений; остальное — в каталоге.")
                elif name == "image_timeline_preview":
                    _,serial,scope,job,data,error=event
                    if serial!=getattr(self,"_timeline_image_serial",0) or not scope.matches(self.client,self.conversation_id,self.navigation_generation):continue
                    self._timeline_preview_pending.discard(job["job_id"])
                    if error or job not in self._timeline_image_jobs or not can_preview_image(job):
                        self.status.set(error or "Задание изменилось, превью не показано.")
                    else:
                        try:
                            photo=tk.PhotoImage(master=self.root,data=base64.b64encode(data),format="png")
                            if photo.width()!=job["asset"]["width"] or photo.height()!=job["asset"]["height"]:raise ValueError()
                            self._timeline_previews[job["job_id"]]=photo.subsample(preview_subsample(photo.width(),photo.height()))
                            if not self.operation_busy and not self.pending:self._render_history(self.history)
                            self.status.set("Проверенное превью из Core добавлено в ленту.")
                        except (tk.TclError,ValueError):
                            self.status.set("Не удалось отобразить проверенное превью.")
                elif name == "client_identity_checked":
                    client, session, scope, identity = event[1]
                    if (client is self.client and client.session is session
                            and scope == Scope(self.navigation_generation,self.conversation_id)):
                        matches = (identity["owner_id"]==session.user_id and
                                   identity["conversation_id"]==self.main_conversation_id)
                        self._busy(False,"Учётная запись подтверждена" if matches else "Учётная запись не совпадает")
                        messagebox.showinfo("Идентичность Core",
                            f"Владелец Core: {identity['owner_id']}\nОсновной диалог: {identity['conversation_id']}\n"
                            + ("Совпадает с Desktop." if matches else "Не совпадает с текущей привязкой Desktop. История не переключена."),
                            parent=self.root)
                elif name == "local_catalog":
                    self.providers, self._managed_local_catalog = event[1]
                    self._set_providers(self.providers)
                    self._busy(False,"Список обновлён")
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
                elif name == "strict_model_selected":
                    client, scope = event[1]
                    if (client is self.client and scope == Scope(self.navigation_generation, self.conversation_id)):
                        self._strict_reselect_required = None
                        self._busy(False, "Точная модель подтверждена.")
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
                    if finished_playback is getattr(self, "_auto_playback", None):
                        self._auto_playback = None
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
                    _, result, history, assistant_count_before = event[:4]
                    replay = event[4] if len(event) > 4 else None
                    origin = event[5] if len(event) > 5 else None
                    pending_message = None
                    if origin is not None:
                        client, scope, key = origin
                        if (origin is not getattr(self, "_cold_attempt", None) or client is not self.client
                                or scope != Scope(self.navigation_generation, self.conversation_id)
                                or self.pending is None or self.pending[1] != key):
                            continue
                        pending_message = self.pending[0]
                    if self.history_hidden and replay is not None:
                        self._transcript("Лила · сверенный ответ", replay[1])
                    elif self.history_hidden and result is None and history:
                        self._transcript("Лила", history[-1].get("content", ""))
                    elif self.history_hidden:
                        self._append_delta("\n\n")
                    slots = getattr(self, "route_slots", None)
                    if self.pending is not None and slots is not None:
                        self.route_slots = slots.completed(Scope(self.navigation_generation, self.conversation_id),
                                                           self.pending[1])
                    self.pending = None
                    self._server_observed_key = None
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
                        if replay is not None and not self.history_hidden:
                            original, saved_reply = replay
                            visible = any(
                                user.get("role") == "user" and user.get("content") == original
                                and assistant.get("role") == "assistant" and assistant.get("content") == saved_reply
                                for user, assistant in zip(history, history[1:])
                            )
                            if not visible:
                                self._transcript("Лила · сверенный ответ вне последних сообщений", saved_reply)
                        if replay is not None:
                            self.last_answer = replay[1]
                            self.speech_button.configure(state="normal" if self.dictation_stop is None else "disabled")
                        self._busy(False, "Ответ подтверждён Core" if replay is not None else "Ответ сохранён в истории")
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
                    # Confirm only a rendering path that actually displayed this text.
                    if origin is not None and not self.history_hidden:
                        text = replay[1] if replay is not None else (result or {}).get("text")
                        rendered = replay is not None or (
                            not observation_valid and isinstance(text, str) and any(
                                user.get("role") == "user" and user.get("content") == pending_message
                                and assistant.get("role") == "assistant" and assistant.get("content") == text
                                for user, assistant in zip(history, history[1:])
                            )
                        )
                        observer = getattr(self, "_cold_display_observer", None)
                        if rendered and text and observer is not None:
                            try:
                                observer(*origin, text)
                            except (DatabaseError, OSError, ValueError, RuntimeError):
                                self.status.set("Ответ показан, но запись попытки пока не закрыта.")
                    if len(event) > 6:
                        self._maybe_auto_speak(event[6], result, replay)
                    # For valid observation during streaming, marker is temporary and will be replaced on next manual history refresh.
                elif name == "turn_outcome_unknown":
                    if self.pending is not None and event[1] == self.pending[1]:
                        self._busy(False, "Исход неизвестен. Запрос не отправлен повторно. Можно проверить снова.")
                elif name == "turn_pending":
                    if self.pending is not None and event[1] == self.pending[1]:
                        self._server_observed_key = event[1]
                        self._busy(False, "Ответ на сервере ещё не завершён. Можно проверить снова.")
                elif name == "strict_receipt_route_unconfirmed":
                    if self.pending is not None and event[1] == self.pending[1]:
                        self._server_observed_key = event[1]
                        self._busy(False, "Маршрут сохранённого ответа не подтверждён. Исходный ключ сохранён.")
                elif name == "completed_history_unavailable":
                    if self.pending is not None and event[1] == self.pending[1]:
                        self._server_observed_key = event[1]
                        self._busy(False, "Ответ подтверждён Core, но история пока недоступна. Можно проверить снова.")
                elif name == "registered_turn_unconfirmed":
                    if self.pending is not None and event[1] == self.pending[1]:
                        self._busy(False, "Сервер больше не видит ранее принятый запрос. Сообщение повторно не отправлено.")
                elif name == "strict_route_refused":
                    _, scope, key, detail = event
                    if (self.pending is not None and self.pending[1] == key
                            and scope == Scope(self.navigation_generation, self.conversation_id)):
                        held = self.route_slots.reject_before_dispatch(scope, key)
                        if held is self.route_slots:
                            continue
                        self.route_slots = held
                        self._strict_reselect_required = scope
                        self.pending = None
                        self.pending_model_selection = None
                        self._server_observed_key = None
                        self.operation_busy = False
                        if not self.history_hidden:
                            self._render_history(self.history)
                        restored = self._restore_rejected_route_draft(announce=False)
                        self._busy(False, detail + " "
                                   + ("Черновик возвращён." if restored else "Исходный черновик сохранён отдельно."))
                elif name == "turn_failed":
                    self.retry_button.configure(state="normal")
                    self._busy(False, "Ошибка. Можно проверить ответ по исходному ключу.")
                    messagebox.showerror("Lila Core", event[1])
                elif name in ("failure", "connection_failure"):
                    if name == "connection_failure":
                        self._connection_pending = False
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

    def _restore_managed_chat_selection(self, conversation_id: str, providers: list[dict], selection: dict) -> None:
        # A saved choice may be a discovered model, not the configured provider default.
        # Only an enabled, current provider and an exact Core chat receipt may
        # supply that extra picker row. Sending still uses the expected-route guard.
        self.providers = [row for row in providers if row.get("enabled") is True]
        self.model_choice.set("Выберите провайдер и модель Core")
        if (not isinstance(selection,dict) or selection.get("selected") is not True
                or selection.get("conversation_id") != conversation_id):
            return
        model=selection.get("model_id")
        if not isinstance(model,str) or not 1<=len(model)<=256 or not model.isprintable():
            return
        row=next((row for row in self.providers if row["provider_id"]==selection.get("provider_id")),None)
        if row is None:
            return
        chosen={**row,"model_id":model}
        if _provider_label(chosen) not in {_provider_label(item) for item in self.providers}:
            self.providers.append(chosen)
        self.model_choice.set(_provider_label(chosen))

    def _set_providers(self, providers: list[dict]) -> None:
        if self.model_choice.get() not in {_provider_label(item) for item in providers}:
            self.model_choice.set("Выберите провайдер и модель Core" if getattr(self,"_managed_local_catalog",False) else "По умолчанию Core")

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
        if self.client.settings.is_local and not getattr(self,"_managed_local_catalog",False):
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
                    self.client.settings.is_local and not getattr(self,"_managed_local_catalog",False)
                    and selected.get() == "По умолчанию Core"):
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
        scope=getattr(self,"_timeline_image_scope",None)
        images=getattr(self,"_timeline_image_jobs",[]) if scope and scope.matches(self.client,self.conversation_id,self.navigation_generation) else []
        for kind,item in merge_conversation_timeline(history,images):
            if kind=="image":
                state={"prepared":"подготовлено","queued":"в очереди","running":"выполняется","completed":"готово","failed":"ошибка","cancelled":"отменено",
                       "submitting":"отправляется","submission_unknown":"отправка не подтверждена","provider_completed":"провайдер завершил","result_pending":"результат ожидается"}.get(item.get("state"),"состояние неизвестно")
                self.transcript.insert("end","Изображение Core · "+state+"\n","speaker")
                self.transcript.insert("end",str(item.get("prompt",""))[:300]+"\n")
                preview=getattr(self,"_timeline_previews",{}).get(item["job_id"])
                if preview is not None:
                    self.transcript.image_create("end",image=preview)
                    self.transcript.insert("end","\n")
                elif can_preview_image(item):
                    preview_tag="preview_"+item["job_id"].replace("-","")
                    self.transcript.insert("end","Показать здесь · ",preview_tag)
                    self.transcript.tag_configure(preview_tag,underline=True)
                    def preview_scoped(_event,expected=scope,job=item):
                        self._preview_timeline_image(expected,job)
                    self.transcript.tag_bind(preview_tag,"<Button-1>",preview_scoped)
                tag="image_"+item["job_id"].replace("-","")
                self.transcript.insert("end","Открыть это изображение\n\n",tag)
                self.transcript.tag_configure(tag,underline=True)
                def open_scoped(_event,expected=scope,job=item):
                    if expected and expected.matches(self.client,self.conversation_id,self.navigation_generation):self._open_images(job)
                self.transcript.tag_bind(tag,"<Button-1>",open_scoped)
                continue
            speaker = "Вы" if item.get("role") == "user" else "Лила"
            self.transcript.insert("end", f"{speaker}\n", "speaker")
            self.transcript.insert("end", f"{item.get('content', '')}\n\n")
            if item.get("role")=="assistant":
                try:
                    actual,fallback=present_core_route(item)
                    if actual:self.transcript.insert("end",f"  Ответ: {actual}\n")
                    if fallback:self.transcript.insert("end",f"  {fallback}\n")
                except LilaApiError:
                    self.transcript.insert("end","  Core не подтвердил сведения о маршруте ответа.\n")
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
        self.identity_review_button.configure(
            state="disabled" if unavailable or not self.client.settings.is_local else "normal")
        self.retry_button.configure(state="normal" if not busy and self.pending else "disabled")
        previous_launch = getattr(self, "previous_launch_button", None)
        if previous_launch is not None:
            previous_launch.configure(state="disabled" if unavailable or self.pending else "normal")
        if self.pending and not busy:
            self.retry_button.pack(side="left", padx=(8, 0))
        else:
            self.retry_button.pack_forget()
        restore = getattr(self, "restore_route_draft_button", None)
        if restore is not None:
            if self._held_route_draft():
                restore.pack(side="left", padx=6)
            else:
                restore.pack_forget()
        strict_blocked = self._strict_enabled() and self._strict_needs_reselect()
        self.send_button.configure(state="disabled" if unavailable or self.pending or self._held_route_draft()
                                   or strict_blocked else "normal")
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
    LilaDesktopApp(root, m01_trusted_root=os.environ.get(ROOT_ENV))
    root.mainloop()


if __name__ == "__main__":
    main()
