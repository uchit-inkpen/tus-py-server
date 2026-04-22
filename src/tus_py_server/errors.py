"""TUS protocol errors — port of tusd/pkg/handler/error.go.

Errors are factory functions (not singletons) to avoid shared traceback state
across concurrent requests.
"""

from __future__ import annotations


class TusError(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(message)


def _err(code: int, msg: str) -> TusError:
    """Create a fresh TusError instance each time it's raised."""
    return TusError(code, msg)


# Usage: raise ErrNotFound()  (note the parentheses — these are factories)
def ErrNotFound():            return _err(404, "upload not found")
def ErrFileLocked():          return _err(423, "file currently locked")
def ErrLockTimeout():         return _err(500, "could not acquire lock in time")
def ErrMismatchOffset():      return _err(409, "mismatched offset")
def ErrSizeExceeded():        return _err(413, "request body too large")
def ErrMaxSizeExceeded():     return _err(413, "maximum upload size exceeded")
def ErrInvalidUploadLength(): return _err(400, "missing or invalid Upload-Length header")
def ErrInvalidOffset():       return _err(400, "missing or invalid Upload-Offset header")
def ErrInvalidContentType():  return _err(415, "missing or invalid Content-Type header")
def ErrModifyFinal():         return _err(403, "modifying a final upload is not allowed")
def ErrUploadNotFinished():   return _err(400, "one or more partial uploads are not finished")
def ErrInvalidConcat():       return _err(400, "invalid Upload-Concat header")
def ErrUploadLengthAlreadySet(): return _err(400, "upload length already set")
def ErrUploadLengthTooSmall():   return _err(400, "upload length must be >= current offset")
def ErrUnsupportedVersion():     return _err(412, "unsupported TUS protocol version")
def ErrUploadLengthAndDeferLength(): return _err(400, "Upload-Length and Upload-Defer-Length MUST NOT be used together")
def ErrOriginNotAllowed():    return _err(403, "request origin is not allowed")
