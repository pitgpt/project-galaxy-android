"""Pure, bounded Desktop projection of pinned M01 readiness CLI JSON.

No imports from the operator, no IO, no raw strings in the view. A completed
batch is not a restore permission or a statement about all backups.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Literal

MAX_CANDIDATES = 16
MAX_REPORT_BYTES = 65536  # local consumer cap, not a change to producer
_VERSION = 'M01-report-cli-v1'
_DIGEST = re.compile(r'[0-9a-f]{64}', re.ASCII)
_EXIT = {'COMPLETED': 0, 'INPUT_INVALID': 64, 'POLICY_REJECTED': 65,
         'REPORT_UNAVAILABLE': 30}
_INPUT = frozenset('ARGUMENTS_INVALID INPUT_READ_FAILED INPUT_SIZE_INVALID '
                   'INPUT_JSON_INVALID INPUT_DUPLICATE_KEY INPUT_SCHEMA_INVALID'.split())
_POLICY = {
    'ROOT_CONFIG_INVALID': 'Некорректная конфигурация разрешённых областей.',
    'ROOT_INVALID': 'Недопустимая разрешённая область.',
    'ROOT_NOT_ALLOWED': 'Область не разрешена.',
    'PATH_INVALID': 'Недопустимый путь кандидата.',
    'PATH_UNAVAILABLE': 'Кандидат недоступен.',
    'PATH_NOT_DIRECTORY': 'Кандидат не является каталогом.',
    'PATH_LINK_FORBIDDEN': 'Обнаружена запрещённая ссылка.',
    'PATH_MOUNT_FORBIDDEN': 'Обнаружена запрещённая граница монтирования.',
    'PATH_OBJECT_FORBIDDEN': 'Обнаружен запрещённый объект.',
    'PATH_IDENTITY_UNAVAILABLE': 'Идентичность кандидата не подтверждена.',
    'CANDIDATE_DUPLICATE': 'Кандидат повторяется.',
    'TREE_LIMIT_EXCEEDED': 'Превышен предел размера дерева.',
}
_UNAVAILABLE = frozenset('HANDOFF_FAILURE HANDOFF_REJECTED'.split())
_CANDIDATE = {
    ('VALIDATED', 'VERIFIED'): ('Проверено', 'Проверка по манифесту пройдена на момент отчёта.'),
    ('NOT_READY', 'READY_MISSING'): ('Не готово', 'Отсутствует READY.'),
    ('INVALID', 'STAGING_INVALID'): ('Проверка отклонена', 'Проверка staging не пройдена.'),
    ('INVALID', 'READER_FAILURE'): ('Проверка отклонена', 'Ошибка получения результата проверки.'),
    ('INVALID', 'EXPECTED_DIGEST_INVALID'): ('Проверка отклонена', 'Некорректный ожидаемый хеш.'),
    ('INVALID', 'DIGEST_MISMATCH'): ('Проверка отклонена', 'Хеш манифеста не совпал.'),
    ('INVOCATION_ERROR', 'INVALID_ARGUMENTS'): ('Ошибка вызова', 'Некорректные аргументы проверки.'),
}
for _reason in ('UNSUPPORTED_REPORT_VERSION REPORT_INPUT_INVALID REPORT_TOO_LARGE '
                'REPORT_MALFORMED REPORT_SCHEMA_INVALID REPORT_EXECUTION_FAILED '
                'REPORT_TIMEOUT REPORT_OUTPUT_INVALID REPORT_EXIT_MISMATCH '
                'REPORT_DIGEST_MISMATCH OPERATOR_FAILURE').split():
    _CANDIDATE['REPORT_UNAVAILABLE', _reason] = (
        'Отчёт недоступен', 'Результат проверки кандидата не подтверждён.')
_LOCAL = {
    'NO_REPORT': 'Отчёт не получен или источник недоступен.',
    'PENDING': 'Ожидание нового отчёта.',
    'STALE': 'Ответ не относится к текущему запросу.',
    'MALFORMED': 'Отчёт не соответствует закреплённому контракту.',
    'INVALIDATED': 'Отображение сброшено; требуется новый отчёт.',
}


@dataclass(frozen=True)
class CandidateView:
    number: int
    status: str
    reason: str
    title: str
    message: str


@dataclass(frozen=True)
class ReadinessView:
    status: str
    reason: str
    title: str
    message: str
    rejected_candidate: int | None = None
    candidates: tuple[CandidateView, ...] = ()
    disposition: Literal['HOLD'] = field(default='HOLD', init=False)
    restore_authorized: Literal[False] = field(default=False, init=False)
    scope: str = field(default='Снимок на момент проверки, не гарантия текущей пригодности.', init=False)


def unavailable(reason: str = 'NO_REPORT') -> ReadinessView:
    if type(reason) is not str or reason not in _LOCAL:
        reason = 'NO_REPORT'
    return ReadinessView('REPORT_UNAVAILABLE', reason, 'Отчёт недоступен', _LOCAL[reason])


def _need(condition):
    if not condition:
        raise ValueError('invalid report')


def _keys(obj, keys):
    _need(type(obj) is dict and obj.keys() == set(keys.split()))


def _unique(pairs):
    out = {}
    for key, value in pairs:
        _need(key not in out)
        out[key] = value
    return out


def _integer(s):
    _need(len(s) <= 2)
    return int(s)


def _reject(_):
    raise ValueError('invalid number')


def _number(value, maximum):
    return type(value) is int and 1 <= value <= maximum


def _digest(value):
    return type(value) is str and _DIGEST.fullmatch(value) is not None


def _present(raw, exit_code, expected_count):
    _need(_number(expected_count, MAX_CANDIDATES))
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_REPORT_BYTES)
    obj = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique,
                     parse_int=_integer, parse_float=_reject, parse_constant=_reject)
    _keys(obj, 'status reason candidate_number report restore_authorized')
    status, reason, rejected, report = (obj[k] for k in ('status', 'reason', 'candidate_number', 'report'))
    _need(type(status) is str and type(reason) is str and status in _EXIT
          and type(exit_code) is int and exit_code == _EXIT[status]
          and obj['restore_authorized'] is False)
    if status != 'COMPLETED':
        _need(report is None)
        if status == 'POLICY_REJECTED':
            _need(reason in _POLICY and (rejected is None or _number(rejected, expected_count)))
            # Root config failure always precedes candidate admission; root errors
            # may also arise during root ancestry checks without a candidate.
            _need(reason != 'ROOT_CONFIG_INVALID' or rejected is None)
            if reason in ('ROOT_NOT_ALLOWED', 'PATH_INVALID', 'PATH_MOUNT_FORBIDDEN',
                          'PATH_IDENTITY_UNAVAILABLE', 'CANDIDATE_DUPLICATE', 'TREE_LIMIT_EXCEEDED'):
                _need(rejected is not None)
            return ReadinessView(status, reason, 'Политика отклонила набор',
                                 _POLICY[reason], rejected)
        _need(rejected is None)
        if status == 'INPUT_INVALID':
            _need(reason in _INPUT)
            return ReadinessView(status, reason, 'Некорректный запрос', 'Набор не был обработан.')
        _need(reason in _UNAVAILABLE)
        return ReadinessView(status, reason, 'Отчёт недоступен', 'Обработка набора не подтверждена.')
    _need(reason == 'CANDIDATES_PROCESSED' and rejected is None)
    _keys(report, 'batch_status reason candidates restore_authorized')
    _need(report['batch_status'] == 'COMPLETED' and report['reason'] == reason
          and report['restore_authorized'] is False)
    rows = report['candidates']
    _need(type(rows) is list and len(rows) == expected_count)
    views = []
    groups = {}
    supported_group = None
    for index, row in enumerate(rows, 1):
        _keys(row, 'candidate_number version_group contract_version version_supported expected_manifest_sha256 summary')
        n, g, version, supported, pin, summary = (row[k] for k in (
            'candidate_number', 'version_group', 'contract_version', 'version_supported', 'expected_manifest_sha256', 'summary'))
        _need(type(n) is int and n == index and _number(g, index) and type(supported) is bool)
        _need(version == _VERSION if supported else version is None)
        _need(pin is None or _digest(pin))
        if g not in groups:
            _need(g == len(groups) + 1)
            groups[g] = supported
        _need(groups[g] is supported)
        if supported:
            _need(supported_group is None or supported_group == g)
            supported_group = g
        _keys(summary, 'status reason title message manifest_sha256 restore_authorized')
        s, r, digest = (summary[k] for k in ('status', 'reason', 'manifest_sha256'))
        _need(type(s) is str and type(r) is str and (s, r) in _CANDIDATE
              and summary['restore_authorized'] is False
              and all(type(summary[k]) is str and len(summary[k]) <= 1024 for k in ('title', 'message')))
        _need(supported or (s == 'REPORT_UNAVAILABLE' and r in ('UNSUPPORTED_REPORT_VERSION', 'OPERATOR_FAILURE')))
        _need(not supported or r != 'UNSUPPORTED_REPORT_VERSION')
        if s == 'VALIDATED':
            _need(_digest(digest) and (pin is None or pin == digest))
        else:
            _need(digest is None)
        views.append(CandidateView(n, s, r, *_CANDIDATE[s, r]))
    return ReadinessView(status, reason, 'Обработка набора завершена',
                         'Завершена обработка, а не подтверждение пригодности всех копий.',
                         candidates=tuple(views))


def present(raw: bytes, *, exit_code: int, expected_count: int) -> ReadinessView:
    """Strictly project the pinned CLI response, never trust its free text."""
    try:
        return _present(raw, exit_code, expected_count)
    except (ValueError, TypeError, RecursionError, UnicodeError):
        return unavailable('MALFORMED')
