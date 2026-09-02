"""Internal securenvar gRPC client.

The generated pb2 modules under _pb/ import each other by bare name (protoc default),
so that directory alone is put on sys.path here — same as blockdb-py / blockx-py / leafage-py.
"""
import os as _os
import sys as _sys

_PB = _os.path.join(_os.path.dirname(__file__), "_pb")
if _PB not in _sys.path:
    _sys.path.insert(0, _PB)
