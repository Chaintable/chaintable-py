"""securenvar gRPC channel / stub factory.

Path: SDK --UDS--> notebook execution proxy --TCP--> securenvar. The proxy is a single
gRPC server on one socket shared with blockdb / blockx / leafage; it dispatches by method
path, so no routing metadata is needed. account-id is injected by the proxy and cannot be
set by SDK callers.

Proxy-only: raises when PROXY_SOCKET_PATH is unset (same as blockdb-py / blockx-py / leafage-py).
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
