"""Pure presentation of an M01 laboratory CLI report, not a verifier.

The caller selects the pinned *presentation contract* out of band. The CLI
wire format has no version field; no on-wire format change is introduced.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Literal

REPORT_CONTRACT_VERSION = 'M01-report-cli-v1'
MAX_REPORT_BYTES = 1024
_DIGEST = re.compile(r'[0-9a-f]{64}', re.ASCII)
_FIELDS = frozenset(('status', 'reason', 'manifest_sha256', 'restore_authorized'))


@dataclass(frozen=True)
class OperatorSummary:
    status: str
    reason: str
    title: str
    message: str
    manifest_sha256: str | None = None
    restore_authorized: Literal[False] = field(default=False, init=False)


# Closed vocabulary: never echo untrusted report strings or JSON errors.
_TEXT = {
    ('VALIDATED', 'VERIFIED'): (
        'Проверено', 'Отчёт сообщает о пройденной проверке. Восстановление не разрешено.'),
    ('NOT_READY', 'READY_MISSING'): (
        'Не готово', 'Отчёт сообщает об отсутствии READY.'),
    ('INVALID', 'STAGING_INVALID'): (
        'Проверка отклонена', 'Отчёт сообщает об ошибке проверки staging.'),
    ('INVALID', 'READER_FAILURE'): (
        'Проверка отклонена', 'Не удалось получить корректный результат проверки.'),
    ('INVALID', 'EXPECTED_DIGEST_INVALID'): (
        'Проверка отклонена', 'Некорректный ожидаемый digest.'),
    ('INVALID', 'DIGEST_MISMATCH'): (
        'Проверка отклонена', 'Digest описи не совпал с ожидаемым.'),
    ('INVOCATION_ERROR', 'INVALID_ARGUMENTS'): (
        'Ошибка вызова', 'CLI сообщает о некорректных аргументах.'),
}
_FAILURE_TEXT = {
    'UNSUPPORTED_REPORT_VERSION': 'Версия контракта отчёта не поддерживается.',
    'REPORT_INPUT_INVALID': 'Требуется непустой отчёт в виде bytes.',
    'REPORT_TOO_LARGE': 'Отчёт превышает допустимый размер.',
    'REPORT_MALFORMED': 'Отчёт повреждён или неоднозначен.',
    'REPORT_SCHEMA_INVALID': 'Структура или значения отчёта не поддерживаются.',
}


def _unavailable(reason: str) -> OperatorSummary:
    return OperatorSummary('REPORT_UNAVAILABLE', reason, 'Отчёт недоступен',
                           _FAILURE_TEXT[reason])


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def _reject_number(value):
    # The pinned wire schema contains no numbers, including NaN/Infinity.
    raise ValueError('number not supported')


def summarize_report(report: bytes, *, contract_version: str) -> OperatorSummary:
    """Interpret bounded UTF-8 bytes; no I/O, cache, CLI call or restore action.

    This is a presentation of a report, not authentication, freshness checking,
    or an independent confirmation of the staging. The version selector must
    come from the caller's known producer contract, not the untrusted JSON.
    """
    if type(contract_version) is not str or contract_version != REPORT_CONTRACT_VERSION:
        return _unavailable('UNSUPPORTED_REPORT_VERSION')
    if type(report) is not bytes or not report:
        return _unavailable('REPORT_INPUT_INVALID')
    if len(report) > MAX_REPORT_BYTES:
        return _unavailable('REPORT_TOO_LARGE')
    try:
        decoded = report.decode('utf-8', errors='strict')
        obj = json.loads(decoded, object_pairs_hook=_unique_object,
                         parse_int=_reject_number, parse_float=_reject_number,
                         parse_constant=_reject_number)
    except (UnicodeError, ValueError, RecursionError):
        return _unavailable('REPORT_MALFORMED')
    if type(obj) is not dict or obj.keys() != _FIELDS:
        return _unavailable('REPORT_SCHEMA_INVALID')
    status, reason = obj['status'], obj['reason']
    digest = obj['manifest_sha256']
    if (type(status) is not str or type(reason) is not str or
            obj['restore_authorized'] is not False):
        return _unavailable('REPORT_SCHEMA_INVALID')
    text = _TEXT.get((status, reason))
    if text is None:
        return _unavailable('REPORT_SCHEMA_INVALID')
    if status == 'VALIDATED':
        if type(digest) is not str or _DIGEST.fullmatch(digest) is None:
            return _unavailable('REPORT_SCHEMA_INVALID')
    elif digest is not None:
        return _unavailable('REPORT_SCHEMA_INVALID')
    return OperatorSummary(status, reason, *text, digest)
