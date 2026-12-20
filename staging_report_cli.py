"""Read-only, JSON-only local CLI for M01 laboratory acceptance."""
from __future__ import annotations

import sys
# Running the script directly must not create bytecode files next to dependencies.
if __name__ == '__main__':
    sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
import re

from staging_verified_adapter import AcceptanceSummary, Reason, Status, summarize_staging

EXIT_VALIDATED = 0
EXIT_NOT_READY = 10
EXIT_INVALID = 20
EXIT_INVOCATION = 64
_DIGEST = re.compile(r'[0-9a-f]{64}', re.ASCII)


class _InvocationError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default diagnostics may echo private arguments or paths.
        raise _InvocationError() from None


def _parse(argv):
    parser = _Parser(add_help=False, allow_abbrev=False)
    parser.add_argument('staging')
    parser.add_argument('--expected-manifest-sha256', action='append')
    args = parser.parse_args(argv)
    pins = args.expected_manifest_sha256
    if not args.staging or (pins is not None and
            (len(pins) != 1 or _DIGEST.fullmatch(pins[0]) is None)):
        raise _InvocationError()
    return Path(args.staging), pins[0] if pins is not None else None


def _wire(status, reason, digest=None):
    return dict(status=status, reason=reason, manifest_sha256=digest,
                restore_authorized=False)


def _invalid():
    return EXIT_INVALID, _wire('INVALID', 'READER_FAILURE')


def _project(summary, pin):
    # Only the adapter's closed status/reason/digest contract crosses stdout.
    # Do not serialize arbitrary objects, exception text or extra fields.
    if (type(summary) is not AcceptanceSummary or
            type(summary.status) is not Status or type(summary.reason) is not Reason or
            summary.restore_authorized is not False):
        return _invalid()
    status, reason, digest = summary.status, summary.reason, summary.manifest_sha256
    if status is Status.VALIDATED:
        if (reason is not Reason.VERIFIED or type(digest) is not str or
                _DIGEST.fullmatch(digest) is None or (pin is not None and pin != digest)):
            return _invalid()
        return EXIT_VALIDATED, _wire(status.value, reason.value, digest)
    if digest is not None:
        return _invalid()
    if status is Status.NOT_READY and reason is Reason.READY_MISSING:
        return EXIT_NOT_READY, _wire(status.value, reason.value)
    if status is Status.INVALID and reason in (
        Reason.STAGING_INVALID, Reason.READER_FAILURE,
        Reason.EXPECTED_DIGEST_INVALID, Reason.DIGEST_MISMATCH,
    ):
        return EXIT_INVALID, _wire(status.value, reason.value)
    return _invalid()


def main(argv=None):
    """One JSON line, no human diagnostics; return stable process exit code."""
    try:
        root, pin = _parse(argv)
    except _InvocationError:
        code, result = EXIT_INVOCATION, _wire('INVOCATION_ERROR', 'INVALID_ARGUMENTS')
    else:
        try:
            # Always call the original adapter, even with a matching digest.
            code, result = _project(summarize_staging(
                root, expected_manifest_sha256=pin), pin)
        except Exception:
            code, result = _invalid()
    print(json.dumps(result, ensure_ascii=True, separators=(',', ':')))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
