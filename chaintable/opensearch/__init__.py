"""Collections: rows stored in OpenSearch, searchable by text.

    from chaintable.opensearch import Collection, C

    coll = Collection("demo.tokens")
    rows = coll.search(C.name.match_prefix("ether")).filter(C.price > 1).query(limit=20)

The SDK turns the chain into OpenSearch JSON and sends it, with the collection id, through the
execution proxy; the proxy checks it against its whitelist and forwards it.
"""

from chaintable.opensearch._collection import (
    MAX_REQUEST_BYTES,
    MAX_ROW_BYTES,
    Collection,
    CollectionWriteError,
    Query,
)
from chaintable.opensearch._cond import C, Cond, Field
from chaintable.opensearch._transport import CollectionRpcError

__all__ = [
    "C",
    "Collection",
    "CollectionRpcError",
    "CollectionWriteError",
    "Cond",
    "Field",
    "MAX_REQUEST_BYTES",
    "MAX_ROW_BYTES",
    "Query",
]
