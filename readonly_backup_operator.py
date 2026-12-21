"""M01 laboratory service interface: one trusted local CLI, then pure summary.
No restore, staging writes, cache, or alternate verification path.
"""
from __future__ import annotations

import sys
if __name__ == '__main__':
    sys.dont_write_bytecode = True

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import subprocess

from staging_report_summary import (
    MAX_REPORT_BYTES, REPORT_CONTRACT_VERSION, OperatorSummary, summarize_report,
)
from staging_report_cli import (
    EXIT_VALIDATED, EXIT_NOT_READY, EXIT_INVALID, EXIT_INVOCATION,
)

# Fixed local producer from the pinned laboratory package, never supplied by caller.
_PRODUCER = Path(__file__).resolve().with_name('staging_report_cli.py')
_PRODUCER_CONTRACT = 'M01-report-cli-v1'
_TIMEOUT = 30
_DIGEST = re.compile(r'[0-9a-f]{64}', re.ASCII)
EXIT_UNAVAILABLE = 30
_CODES = {'VALIDATED': EXIT_VALIDATED, 'NOT_READY': EXIT_NOT_READY,
          'INVALID': EXIT_INVALID, 'INVOCATION_ERROR': EXIT_INVOCATION}
_FAILURES = {
    'UNSUPPORTED_REPORT_VERSION': 'Версия контракта отчёта не поддерживается.',
    'REPORT_EXECUTION_FAILED': 'Не удалось получить отчёт проверки.',
    'REPORT_TIMEOUT': 'Превышено время получения отчёта.',
    'REPORT_OUTPUT_INVALID': 'Вывод проверки не соответствует контракту.',
    'REPORT_EXIT_MISMATCH': 'Код завершения не соответствует отчёту.',
    'REPORT_DIGEST_MISMATCH': 'Digest отчёта не совпадает с ожидаемым.',
}


def _unavailable(reason: str) -> OperatorSummary:
    return OperatorSummary('REPORT_UNAVAILABLE', reason, 'Отчёт недоступен',
                           _FAILURES[reason])


def _bad_invocation() -> OperatorSummary:
    # Use the existing presentation for invocation errors too.
    return summarize_report(
        b'{"status":"INVOCATION_ERROR","reason":"INVALID_ARGUMENTS",'
        b'"manifest_sha256":null,"restore_authorized":false}',
        contract_version=_PRODUCER_CONTRACT)


def inspect_operator(staging: str, *, contract_version: str = _PRODUCER_CONTRACT,
                     expected_manifest_sha256: str | None = None) -> OperatorSummary:
    """Fresh, read-only presentation of one local CLI execution.

    Requires trusted installed code/interpreter and a stable staging area.
    The version is selected out of band; it is not an authenticity claim.
    An earlier summary is never accepted as input or reused.
    """
    if (type(contract_version) is not str or contract_version != _PRODUCER_CONTRACT
            or REPORT_CONTRACT_VERSION != _PRODUCER_CONTRACT):
        return _unavailable('UNSUPPORTED_REPORT_VERSION')
    if (type(staging) is not str or not staging or '\x00' in staging or
            (expected_manifest_sha256 is not None and
             (type(expected_manifest_sha256) is not str or
              _DIGEST.fullmatch(expected_manifest_sha256) is None))):
        return _bad_invocation()
    command = [sys.executable, '-B', '-E', '-s', str(_PRODUCER)]
    if expected_manifest_sha256 is not None:
        command.extend(['--expected-manifest-sha256', expected_manifest_sha256])
    command.extend(['--', staging])
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        return _unavailable('REPORT_TIMEOUT')
    except Exception:
        return _unavailable('REPORT_EXECUTION_FAILED')
    # Never forward raw stdout/stderr. Pinned CLI promises one JSON line.
    raw = result.stdout
    if (type(raw) is not bytes or type(result.stderr) is not bytes or result.stderr
            or len(raw) > MAX_REPORT_BYTES or not raw.endswith(b'\n')
            or b'\n' in raw[:-1] or b'\r' in raw.removesuffix(b'\r\n').removesuffix(b'\n')):
        return _unavailable('REPORT_OUTPUT_INVALID')
    summary = summarize_report(raw, contract_version=contract_version)
    if summary.status == 'REPORT_UNAVAILABLE':
        return summary
    if type(result.returncode) is not int or _CODES.get(summary.status) != result.returncode:
        return _unavailable('REPORT_EXIT_MISMATCH')
    if (summary.status == 'VALIDATED' and expected_manifest_sha256 is not None
            and summary.manifest_sha256 != expected_manifest_sha256):
        return _unavailable('REPORT_DIGEST_MISMATCH')
    return summary


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _UsageError() from None


def main(argv=None) -> int:
    """Service CLI: one JSON presentation, not a change to the producer wire."""
    parser = _Parser(add_help=False, allow_abbrev=False)
    parser.add_argument('staging')
    parser.add_argument('--contract-version', action='append')
    parser.add_argument('--expected-manifest-sha256', action='append')
    try:
        args = parser.parse_args(argv)
        versions, pins = args.contract_version, args.expected_manifest_sha256
        if (versions is not None and len(versions) != 1) or (pins is not None and len(pins) != 1):
            raise _UsageError()
    except _UsageError:
        summary = _bad_invocation()
    else:
        summary = inspect_operator(args.staging,
            contract_version=versions[0] if versions else _PRODUCER_CONTRACT,
            expected_manifest_sha256=pins[0] if pins else None)
    print(json.dumps(asdict(summary), ensure_ascii=True, separators=(',', ':')))
    return _CODES.get(summary.status, EXIT_UNAVAILABLE)


if __name__ == '__main__':
    raise SystemExit(main())
