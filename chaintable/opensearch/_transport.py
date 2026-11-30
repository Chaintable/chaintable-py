"""The four proxy calls, and turning a failed one into an error that names the call.

Every function takes and returns raw bytes; JSON is the caller's business. Tests replace these
functions rather than the gRPC stub.
"""

import functools
import os

import grpc

# A backstop against a wedged proxy, not a latency target. A bulk request with wait=True waits
# for a refresh (about a second), so every call is expected to answer within seconds.
# CHAINTABLE_COLLECTION_RPC_TIMEOUT_S overrides it, read per call; 0 turns it off.
_DEFAULT_TIMEOUT_S = 300.0
_TIMEOUT_ENV = "CHAINTABLE_COLLECTION_RPC_TIMEOUT_S"


def _timeout():
    raw = os.environ.get(_TIMEOUT_ENV)
    if raw is None:
        return _DEFAULT_TIMEOUT_S
    value = float(raw)
    return None if value <= 0 else value


def _stub():
    from chaintable._grpc_client import connection

    return connection.collection_stub()


def _pb():
    import chaintable._grpc_client  # noqa: F401  puts the generated modules on sys.path
    import search_pb2

    return search_pb2


def search(collection_id: str, body: bytes) -> bytes:
    req = _pb().SearchRequest(collection_id=collection_id, json=body)
    return _stub().Search(req, timeout=_timeout()).json


def count(collection_id: str, body: bytes) -> bytes:
    req = _pb().CountRequest(collection_id=collection_id, json=body)
    return _stub().Count(req, timeout=_timeout()).json


def bulk(collection_id: str, body: bytes, wait: bool) -> bytes:
    if wait:
        # The proxy's Bulk has no refresh option yet, so there is nothing to wait with.
        raise NotImplementedError(
            "wait=True is not supported yet: the proxy cannot refresh after a write. Rows "
            "become searchable about a second after write() returns.")
    req = _pb().BulkRequest(collection_id=collection_id, ndjson=body)
    return _stub().Bulk(req, timeout=_timeout()).json


def get_mapping(collection_id: str) -> bytes:
    req = _pb().MappingRequest(collection_id=collection_id)
    return _stub().Mapping(req, timeout=_timeout()).json


class CollectionRpcError(grpc.RpcError):
    """A failed collection call, explained. `code()` / `details()` are the underlying RPC's, so
    code matching on the gRPC status keeps working; the original is also `__cause__`."""

    def __init__(self, message: str, cause: grpc.RpcError):
        super().__init__(message)
        self.cause = cause

    def code(self):
        return self.cause.code()

    def details(self):
        return self.cause.details()

    def __str__(self):
        return self.args[0]


_HINTS = {
    grpc.StatusCode.NOT_FOUND:
        "The collection does not exist. Collections are created on the Collections page.",
    grpc.StatusCode.INVALID_ARGUMENT:
        "The request was rejected by the proxy whitelist or by OpenSearch; the details say where.",
    grpc.StatusCode.PERMISSION_DENIED:
        "This account or runtime may not do this. Writes are only allowed from a notebook, "
        "into a collection of one of its own spaces; functions can only read.",
}


def explained(api: str):
    """Re-raise a failed RPC of a Collection method as CollectionRpcError, prefixed with
    `Collection.<api> on <collection id>` and a hint when the status has a known cause."""

    def wrap(fn):
        @functools.wraps(fn)
        def run(self, *args, **kwargs):
            try:
                return fn(self, *args, **kwargs)
            except CollectionRpcError:
                raise
            except grpc.RpcError as e:
                code = e.code() if hasattr(e, "code") else None
                details = e.details() if hasattr(e, "details") else str(e)
                name = code.name if code is not None else "UNKNOWN"
                msg = f"Collection.{api} on {self.collection_id}: {name}: {details}"
                hint = _HINTS.get(code)
                if hint:
                    msg += "\n  " + hint
                raise CollectionRpcError(msg, e) from e

        return run

    return wrap
