"""Read account-level environment variables at runtime.

Each call reads the value from securenvar through the execution proxy — live, not
cached. The proxy resolves the account, so code cannot reach another account's variables.

    from chaintable import variables

    api_key  = variables.get('MY_API_KEY')
    endpoint = variables.get('ENDPOINT_URL', 'https://default.example.com')

grpcio / protobuf are imported lazily inside ``get()``; the rest of ``chaintable``
stays stdlib-only.
"""
from ._grpc_client import connection

__all__ = ['get', 'VariableError']

_TIMEOUT = 5  # seconds; bound the call so an unreachable proxy can't hang the caller


class VariableError(Exception):
    """securenvar lookup failed (transport / proxy). A missing key is not an error."""


def get(name: str, default: str | None = None) -> str | None:
    """Return the value of variable ``name``, or ``default`` if it is not set.

    Needs the execution proxy: raises ``RuntimeError`` when ``PROXY_SOCKET_PATH`` is unset.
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
