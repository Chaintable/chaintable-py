"""gRPC channel / stub factory (securenvar, collection).

Path: SDK --UDS--> execution proxy --TCP--> securenvar. One socket, shared with
blockdb / blockx / leafage; the proxy routes by method path and injects account-id,
so callers send none. Raises when PROXY_SOCKET_PATH is unset.
"""
import os
from functools import lru_cache

_PROXY_ENV = "PROXY_SOCKET_PATH"


def proxy_socket_path():
    return os.environ.get(_PROXY_ENV)


@lru_cache(maxsize=None)
def _stub(target):
    import grpc

    import securenvar_pb2_grpc

    return securenvar_pb2_grpc.SecureEnvironmentVariableStub(grpc.insecure_channel(target))


def securenvar_stub():
    sock = proxy_socket_path()
    if not sock:
        raise RuntimeError(f"{_PROXY_ENV} unset; securenvar is only reachable through the execution proxy")
    return _stub(f"unix:{sock}")


# Search answers carry whole rows (up to 16KB each), so the 4MB gRPC default is too small for a
# large page; requests are capped well below this by the SDK's own 10MB batching.
_COLLECTION_MAX_MSG_BYTES = 256 * 1024 * 1024
_COLLECTION_CHANNEL_OPTIONS = [
    ("grpc.max_receive_message_length", _COLLECTION_MAX_MSG_BYTES),
    ("grpc.max_send_message_length", _COLLECTION_MAX_MSG_BYTES),
]


@lru_cache(maxsize=None)
def _collection_stub(target):
    import grpc

    import collection_pb2_grpc

    channel = grpc.insecure_channel(target, options=_COLLECTION_CHANNEL_OPTIONS)
    return collection_pb2_grpc.CollectionServiceStub(channel)


def collection_stub():
    sock = proxy_socket_path()
    if not sock:
        raise RuntimeError(
            f"{_PROXY_ENV} unset; collections are only reachable through the execution proxy "
            f"(a notebook, or a function running in sync-invoker)")
    return _collection_stub(f"unix:{sock}")
