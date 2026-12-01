"""Collection and the query chain built from it.

    coll = Collection("demo.tokens")
    rows = coll.filter(C.chain == "eth").search(C.name.match_prefix("ether")).query(limit=20)
    total = coll.filter(C.chain == "eth").count()
    coll.write([{"id": "eth", "name": "Ethereum", "price": 2000}])
    coll.delete(["eth"])

Nothing is sent until query() / count() / write() / delete() / raw() / schema(). `filter()` and
`search()` return a new query, so a shared prefix can branch without the branches leaking into
each other.
"""

import json
import numbers
import re

from chaintable.opensearch import _transport
from chaintable.opensearch._cond import _And, _require_cond
from chaintable.opensearch._transport import explained

# The proxy checks each document line against the same limit; checking here first names the row.
MAX_ROW_BYTES = 16 * 1024
# One bulk request stays under this. The proxy accepts 16MB; 10MB also fits the request cap of
# the smaller AWS OpenSearch instance types.
MAX_REQUEST_BYTES = 10 * 1024 * 1024
# OpenSearch's own limit on _id.
MAX_ID_BYTES = 512

_COLLECTION_ID = re.compile(r"^[a-z][a-z0-9_]*\.[a-z0-9_.]+$")
_ORDER_ITEM = re.compile(r"^\s*([A-Za-z0-9_.@-]+)(?:\s+(ASC|DESC))?\s*$", re.IGNORECASE)


class CollectionWriteError(Exception):
    """Some rows of a write() / delete() were refused by OpenSearch. `failures` lists
    (row index, id, reason); rows not listed in the failing request were applied."""

    def __init__(self, message: str, failures):
        super().__init__(message)
        self.failures = failures


def _json_default(o):
    # numpy / pandas scalars are not JSON-serializable but are registered as numbers.
    if isinstance(o, numbers.Integral):
        return int(o)
    if isinstance(o, numbers.Real):
        return float(o)
    raise TypeError(f"{type(o).__name__} is not JSON-serializable")


def _dumps(obj) -> bytes:
    # Compact UTF-8, the same form the proxy re-serializes and measures. NaN / Infinity are
    # refused: they are not JSON, and OpenSearch would reject them.
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
                      default=_json_default).encode("utf-8")


def _flatten_mapping(mapping_json: dict) -> dict:
    """{"<index>": {"mappings": {"properties": ...}}} -> {"a": {...}, "a.b": {...}}, one entry
    per leaf field, keyed by its dotted path."""
    out = {}
    for index in mapping_json.values():
        props = (index.get("mappings") or {}).get("properties") or {}
        _walk(props, "", out)
    return out


def _walk(props: dict, prefix: str, out: dict):
    for name, spec in props.items():
        path = prefix + name
        if "properties" in spec:
            _walk(spec["properties"], path + ".", out)
        else:
            out[path] = spec


class Collection:
    """A collection: `Collection("<space>.<name>")`. Created on the Collections page."""

    __slots__ = ("collection_id", "_fields")

    def __init__(self, collection_id: str):
        if not isinstance(collection_id, str) or not _COLLECTION_ID.match(collection_id):
            raise ValueError(
                f"a collection id is '<space>.<name>' in lowercase letters, digits and '_', "
                f"got {collection_id!r}")
        self.collection_id = collection_id
        # Field specs from the mapping, read on the first order_by that needs them.
        self._fields = None

    # The query chain

    def filter(self, cond) -> "Query":
        """Rows must match; does not affect relevance. Repeated calls are joined with AND."""
        return Query(self).filter(cond)

    def search(self, cond) -> "Query":
        """Rows must match, ranked by relevance. Repeated calls are joined with AND."""
        return Query(self).search(cond)

    def query(self, order_by: str = "", limit: int = 10, offset: int = 0) -> list:
        """Every row, one page of it. See Query.query()."""
        return Query(self).query(order_by=order_by, limit=limit, offset=offset)

    def count(self) -> int:
        """How many rows the collection has."""
        return Query(self).count()

    # Writes

    @explained("write")
    def write(self, rows, wait: bool = False) -> None:
        """Write rows, each a dict with an `id` (str or int). A row whose id already exists
        replaces it whole. Rows become searchable within about a second; `wait=True` returns
        only once they are, which takes up to a second longer."""
        pairs = []
        for i, row in enumerate(rows):
            if not isinstance(row, dict):
                raise TypeError(f"rows[{i}]: each row must be a dict, got {type(row).__name__}")
            if row.get("id") is None:
                raise ValueError(f"rows[{i}]: every row needs an 'id'")
            doc_id = _doc_id(row["id"], f"rows[{i}]")
            source = dict(row)
            # Stored as a string too, so `id` gets one field type however callers pass it.
            source["id"] = doc_id
            try:
                doc = _dumps(source)
            except (TypeError, ValueError) as e:
                raise TypeError(f"rows[{i}] (id={doc_id!r}): {e}") from None
            if len(doc) > MAX_ROW_BYTES:
                raise ValueError(
                    f"rows[{i}] (id={doc_id!r}) is {len(doc):,} bytes as JSON; a row may be at "
                    f"most {MAX_ROW_BYTES:,} bytes")
            pairs.append((doc_id, _dumps({"index": {"_id": doc_id}}) + b"\n" + doc + b"\n"))
        self._send_bulk(pairs, wait, "write")

    @explained("delete")
    def delete(self, ids, wait: bool = False) -> None:
        """Delete rows by id. Ids that do not exist are ignored. `wait` is as for write()."""
        if isinstance(ids, (str, bytes, int)):
            raise TypeError("delete() takes a list of ids, e.g. delete(['eth'])")
        pairs = []
        for i, raw_id in enumerate(ids):
            doc_id = _doc_id(raw_id, f"ids[{i}]")
            pairs.append((doc_id, _dumps({"delete": {"_id": doc_id}}) + b"\n"))
        self._send_bulk(pairs, wait, "delete")

    def _send_bulk(self, pairs, wait, api):
        # Everything was validated and encoded before the first request, so a bad row never
        # leaves the collection half-written.
        start = 0
        while start < len(pairs):
            end, size = start, 0
            while end < len(pairs):
                n = len(pairs[end][1])
                if end > start and size + n > MAX_REQUEST_BYTES:
                    break
                size += n
                end += 1
            body = b"".join(p for _, p in pairs[start:end])
            # Only the last request waits: a collection has one shard, so the refresh that
            # shows the last request's rows shows the earlier requests' rows too.
            last = end == len(pairs)
            resp = json.loads(_transport.bulk(self.collection_id, body, bool(wait) and last))
            if resp.get("errors"):
                self._raise_bulk_failures(resp, pairs, start, end, api)
            start = end

    def _raise_bulk_failures(self, resp, pairs, start, end, api):
        what = "rows" if api == "write" else "ids"
        failures = []
        for offset, item in enumerate(resp.get("items") or []):
            result = next(iter(item.values()), {})
            err = result.get("error")
            if err is None:
                continue
            if isinstance(err, dict):
                reason = ": ".join(x for x in (err.get("type"), err.get("reason")) if x)
            else:
                reason = str(err)
            failures.append((start + offset, pairs[start + offset][0], reason))
        shown = "\n".join(f"  {what}[{i}] (id={doc_id!r}): {reason}"
                          for i, doc_id, reason in failures[:20])
        more = f"\n  ... and {len(failures) - 20} more" if len(failures) > 20 else ""
        not_sent = (f" {what}[{end}:] were not sent." if end < len(pairs) else "")
        raise CollectionWriteError(
            f"Collection.{api} on {self.collection_id}: {len(failures)} of {end - start} "
            f"{what} in {what}[{start}:{end}] failed; the rest of that request was applied."
            f"{not_sent}\n{shown}{more}", failures)

    # Raw access

    @explained("raw")
    def raw(self, body: dict) -> dict:
        """Send a search body as is and return OpenSearch's response as is. For what the chain
        does not cover (e.g. multi_match); checked against the same proxy whitelist."""
        if not isinstance(body, dict):
            raise TypeError(f"raw() takes a dict, got {type(body).__name__}")
        return json.loads(_transport.search(self.collection_id, _dumps(body)))

    @explained("schema")
    def schema(self) -> dict:
        """Field name -> OpenSearch type, nested fields as dotted paths."""
        self._fields = _flatten_mapping(json.loads(_transport.get_mapping(self.collection_id)))
        return {name: spec.get("type", "object") for name, spec in self._fields.items()}

    def _sort_field(self, name: str) -> str:
        """The field to sort `name` by: `name.keyword` for a text field, `name` otherwise. The
        mapping is read once and read again only for a field it does not have yet, since fields
        appear as rows are written."""
        if self._fields is None or name not in self._fields:
            self.schema()
        spec = self._fields.get(name)
        if spec is None:
            raise ValueError(f"order_by: {self.collection_id} has no field {name!r}")
        if spec.get("type") == "text":
            if "keyword" not in (spec.get("fields") or {}):
                raise ValueError(f"order_by: {name!r} is a text field without a keyword copy, "
                                 f"so it cannot be sorted")
            return name + ".keyword"
        return name

    def __repr__(self):
        return f"Collection({self.collection_id!r})"


def _doc_id(value, where: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{where}: an id must be a str or int, got {type(value).__name__}")
    doc_id = str(value)
    if not doc_id:
        raise ValueError(f"{where}: an id cannot be empty")
    if len(doc_id.encode("utf-8")) > MAX_ID_BYTES:
        raise ValueError(f"{where}: an id may be at most {MAX_ID_BYTES} bytes")
    return doc_id


class Query:
    """A collection plus the conditions collected so far. Built by `coll.filter()` /
    `coll.search()`, not directly."""

    __slots__ = ("_coll", "_filters", "_searches")

    def __init__(self, coll: Collection, filters=(), searches=()):
        self._coll = coll
        self._filters = tuple(filters)
        self._searches = tuple(searches)

    @property
    def collection_id(self) -> str:
        return self._coll.collection_id

    def filter(self, cond) -> "Query":
        """Rows must match; does not affect relevance. Repeated calls are joined with AND."""
        return Query(self._coll, self._filters + (_require_cond(cond),), self._searches)

    def search(self, cond) -> "Query":
        """Rows must match, ranked by relevance. Repeated calls are joined with AND."""
        return Query(self._coll, self._filters, self._searches + (_require_cond(cond),))

    def _query_json(self):
        if not self._filters and not self._searches:
            return None
        clauses = {}
        if self._searches:
            clauses["must"] = [c.to_query(True) for c in _flat(self._searches)]
        if self._filters:
            clauses["filter"] = [c.to_query(False) for c in _flat(self._filters)]
        return {"bool": clauses}

    def search_body(self, order_by: str = "", limit: int = 10, offset: int = 0) -> dict:
        """The JSON query() sends. Worth printing when a query answers something unexpected."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError(f"limit must be a positive int, got {limit!r}")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError(f"offset must be a non-negative int, got {offset!r}")
        body = {}
        q = self._query_json()
        if q is not None:
            body["query"] = q
        sort = self._sort(order_by)
        if sort:
            body["sort"] = sort
        body["from"] = offset
        body["size"] = limit
        return body

    def count_body(self) -> dict:
        """The JSON count() sends."""
        q = self._query_json()
        return {} if q is None else {"query": q}

    @explained("query")
    def query(self, order_by: str = "", limit: int = 10, offset: int = 0) -> list:
        """Return one page of matching rows as list[dict].

        `order_by` is SQL (`"price DESC, id ASC"`); without it rows come by relevance when
        search() was used. `limit` (default 10) must be positive -- it never means "no limit".
        OpenSearch pages at most 10,000 rows deep. Use count() for the total.
        """
        body = self.search_body(order_by=order_by, limit=limit, offset=offset)
        resp = json.loads(_transport.search(self.collection_id, _dumps(body)))
        return [hit.get("_source", {}) for hit in resp.get("hits", {}).get("hits", [])]

    @explained("count")
    def count(self) -> int:
        """The exact number of matching rows."""
        resp = json.loads(_transport.count(self.collection_id, _dumps(self.count_body())))
        return int(resp["count"])

    def _sort(self, order_by: str) -> list:
        if not order_by:
            return []
        if not isinstance(order_by, str):
            raise TypeError(f"order_by is a str such as 'price DESC, id ASC', got {order_by!r}")
        sort = []
        for item in order_by.split(","):
            m = _ORDER_ITEM.match(item)
            if not m:
                raise ValueError(f"order_by: cannot parse {item.strip()!r}; expected "
                                 f"'<field> [ASC|DESC]'")
            name, direction = m.group(1), (m.group(2) or "ASC").lower()
            field = "_score" if name == "_score" else self._coll._sort_field(name)
            sort.append({field: {"order": direction}})
        return sort

    def __repr__(self):
        q = self._query_json()
        inner = "" if q is None else ", " + json.dumps(q, ensure_ascii=False)
        return f"Query({self.collection_id!r}{inner})"


def _flat(conds):
    # Top-level ANDs join the request's own must / filter list instead of nesting a bool.
    out = []
    for c in conds:
        out.extend(c.parts if isinstance(c, _And) else [c])
    return out
