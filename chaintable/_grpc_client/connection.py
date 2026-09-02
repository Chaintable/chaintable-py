"""securenvar gRPC channel / stub factory.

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
