"""Read account-level environment variables at runtime.

Replaces ``chaintable.secrets`` (a process-env snapshot): values are fetched live from
securenvar through the execution proxy on every call, never cached, and the account is
resolved by the proxy so instance code cannot read another account's variables.
``secrets`` stays for now and is removed once this is stable.

    from chaintable import variables

    api_key  = variables.get('MY_API_KEY')
    endpoint = variables.get('ENDPOINT_URL', 'https://default.example.com')

Needs grpcio / protobuf (installed with the package), imported only inside ``get()`` —
the rest of ``chaintable`` stays stdlib-only.
"""
from ._grpc_client import connection

__all__ = ['get', 'VariableError']

_TIMEOUT = 5  # seconds; bound the call so an unreachable proxy can't hang the notebook


class VariableError(Exception):
    """securenvar lookup failed (transport / proxy). A missing key is not an error."""


def get(name: str, default: str | None = None) -> str | None:
    """Return the value of variable ``name``, or ``default`` if it is not set.

    Only works inside a notebook / function instance; raises ``RuntimeError`` when
    ``PROXY_SOCKET_PATH`` is unset.
    """
    import grpc

    import securenvar_pb2

    try:
        resp = connection.securenvar_stub().GetEnv(
            securenvar_pb2.GetEnvRequest(key=name), timeout=_TIMEOUT
        )
    except grpc.RpcError as e:
        if e.code() == grpc.StatusCode.NOT_FOUND:
            return default
        raise VariableError(f'securenvar GetEnv({name!r}) failed: {e.code().name}') from e
    return resp.value
