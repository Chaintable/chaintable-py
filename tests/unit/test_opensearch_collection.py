"""Collection against a fake proxy: what each call sends and how answers and failures come back."""

import json

import grpc
import pytest

from chaintable.opensearch import (
    C,
    Collection,
    CollectionRpcError,
    CollectionWriteError,
    _collection,
    _transport,
)

MAPPING = {"demo.tokens": {"mappings": {"properties": {
    "id": {"type": "text", "fields": {"keyword": {"type": "keyword", "ignore_above": 16384}}},
    "name": {"type": "text", "fields": {"keyword": {"type": "keyword", "ignore_above": 16384}}},
    "price": {"type": "double"},
    "fdv_usd": {"type": "double"},
    "meta": {"properties": {"chain": {"type": "text", "fields": {"keyword": {"type": "keyword"}}}}},
}}}}


class FakeProxy:
    def __init__(self, monkeypatch):
        self.calls = []
        self.mapping = MAPPING
        self.search_resp = {"hits": {"total": {"value": 1}, "hits": [
            {"_id": "eth", "_score": 3.2, "_source": {"id": "eth", "name": "Ethereum"}}]}}
        self.bulk_resp = None
        for name in ("search", "count", "bulk", "get_mapping"):
            monkeypatch.setattr(_transport, name, getattr(self, name))

    def search(self, cid, body):
        self.calls.append(("search", cid, json.loads(body)))
        return json.dumps(self.search_resp).encode()

    def count(self, cid, body):
        self.calls.append(("count", cid, json.loads(body)))
        return b'{"count": 128, "_shards": {}}'

    def bulk(self, cid, body, wait):
        self.calls.append(("bulk", cid, body, wait))
        if self.bulk_resp is not None:
            return json.dumps(self.bulk_resp(body)).encode()
        return b'{"errors": false, "items": []}'

    def get_mapping(self, cid):
        self.calls.append(("get_mapping", cid))
        return json.dumps(self.mapping).encode()


@pytest.fixture
def proxy(monkeypatch):
    return FakeProxy(monkeypatch)


@pytest.fixture
def coll():
    return Collection("demo.tokens")


def test_filter_example_from_doc(proxy, coll):
    rows = (coll.filter(C.chain.in_(["eth", "base"]) & (C.price > 1))
            .query(order_by="fdv_usd DESC", limit=20, offset=0))
    assert rows == [{"id": "eth", "name": "Ethereum"}]
    assert proxy.calls[-1] == ("search", "demo.tokens", {
        "query": {"bool": {"filter": [
            {"terms": {"chain.keyword": ["eth", "base"]}},
            {"range": {"price": {"gt": 1}}},
        ]}},
        "sort": [{"fdv_usd": {"order": "desc"}}],
        "from": 0,
        "size": 20,
    })


def test_search_example_from_doc(proxy, coll):
    coll.search(C.name.match_prefix("ether") | C.symbol.match("eth")).filter(C.price > 1).query(limit=20)
    assert proxy.calls == [("search", "demo.tokens", {
        "query": {"bool": {
            "must": [{"bool": {"should": [
                {"match_bool_prefix": {"name": {"query": "ether"}}},
                {"match": {"symbol": {"query": "eth"}}},
            ], "minimum_should_match": 1}}],
            "filter": [{"range": {"price": {"gt": 1}}}],
        }},
        "from": 0,
        "size": 20,
    })]


def test_count(proxy, coll):
    assert coll.search(C.name.match_prefix("ether")).count() == 128
    assert proxy.calls == [("count", "demo.tokens", {
        "query": {"bool": {"must": [{"match_bool_prefix": {"name": {"query": "ether"}}}]}}})]
    assert coll.count() == 128
    assert proxy.calls[-1] == ("count", "demo.tokens", {})


def test_repeated_calls_are_anded_and_branches_do_not_leak(proxy, coll):
    base = coll.filter(C.a == 1)
    left = base.filter(C.b == 2)
    right = base.search(C.c.match("x"))
    assert left.search_body()["query"] == {"bool": {"filter": [{"term": {"a": 1}}, {"term": {"b": 2}}]}}
    assert right.search_body()["query"] == {"bool": {
        "must": [{"match": {"c": {"query": "x"}}}], "filter": [{"term": {"a": 1}}]}}


def test_query_without_conditions_sends_no_query(proxy, coll):
    coll.query()
    assert proxy.calls == [("search", "demo.tokens", {"from": 0, "size": 10})]


def test_order_by_reads_mapping_once(proxy, coll):
    body = coll.filter(C.price > 1).search_body(order_by="name ASC, price DESC, _score desc, meta.chain")
    assert body["sort"] == [
        {"name.keyword": {"order": "asc"}},
        {"price": {"order": "desc"}},
        {"_score": {"order": "desc"}},
        {"meta.chain.keyword": {"order": "asc"}},
    ]
    coll.query(order_by="fdv_usd")
    assert [c[0] for c in proxy.calls] == ["get_mapping", "search"]


def test_order_by_rereads_mapping_for_a_new_field(proxy, coll):
    with pytest.raises(ValueError, match="no field 'volume'"):
        coll.filter(C.a == 1).search_body(order_by="volume DESC")
    assert [c[0] for c in proxy.calls] == ["get_mapping"]
    proxy.mapping = {"demo.tokens": {"mappings": {"properties": {"volume": {"type": "double"}}}}}
    assert coll.filter(C.a == 1).search_body(order_by="volume DESC")["sort"] == [
        {"volume": {"order": "desc"}}]


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"limit": -1}, {"limit": True},
                                    {"offset": -1}, {"order_by": "price sideways"}])
def test_bad_paging(proxy, coll, kwargs):
    with pytest.raises((ValueError, TypeError)):
        coll.filter(C.a == 1).search_body(**kwargs)


@pytest.mark.parametrize("cid", ["tokens", "Demo.tokens", "demo-x.tokens", "demo.", ".tokens", 1])
def test_bad_collection_id(cid):
    with pytest.raises(ValueError):
        Collection(cid)


def test_raw_and_schema(proxy, coll):
    body = {"query": {"multi_match": {"query": "ether", "fields": ["name", "symbol"],
                                      "type": "bool_prefix"}}, "size": 20}
    assert coll.raw(body) == proxy.search_resp
    assert proxy.calls[-1] == ("search", "demo.tokens", body)
    assert coll.schema() == {"id": "text", "name": "text", "price": "double",
                             "fdv_usd": "double", "meta.chain": "text"}


def ndjson(body):
    return [json.loads(line) for line in body.decode().splitlines()]


def test_write_sends_action_and_row(proxy, coll):
    coll.write([{"id": "eth", "name": "Ethereum", "price": 2000}, {"id": 7, "name": "Seven"}],
               wait=True)
    (_, cid, body, wait), = proxy.calls
    assert (cid, wait) == ("demo.tokens", True)
    assert body.endswith(b"\n")
    assert ndjson(body) == [
        {"index": {"_id": "eth"}}, {"id": "eth", "name": "Ethereum", "price": 2000},
        {"index": {"_id": "7"}}, {"id": "7", "name": "Seven"},
    ]


def test_write_accepts_numpy_like_scalars(proxy, coll):
    np = pytest.importorskip("numpy")
    coll.write([{"id": "a", "n": np.int64(3), "x": np.float64(1.5)}])
    assert ndjson(proxy.calls[0][2])[1] == {"id": "a", "n": 3, "x": 1.5}


@pytest.mark.parametrize("rows, exc, match", [
    ([{"name": "x"}], ValueError, r"rows\[0\]: every row needs an 'id'"),
    ([{"id": "a"}, {"id": None}], ValueError, r"rows\[1\]"),
    ([{"id": True}], TypeError, "str or int"),
    ([{"id": ""}], ValueError, "empty"),
    ([{"id": "x" * 513}], ValueError, "512"),
    (["not a dict"], TypeError, "dict"),
    ([{"id": "a", "v": float("nan")}], TypeError, r"rows\[0\] \(id='a'\)"),
    ([{"id": "a", "v": object()}], TypeError, "not JSON-serializable"),
])
def test_write_rejects_bad_rows_before_sending(proxy, coll, rows, exc, match):
    with pytest.raises(exc, match=match):
        coll.write(rows)
    assert proxy.calls == []


def test_row_size_limit(proxy, coll):
    overhead = len(b'{"id":"a","v":""}')
    coll.write([{"id": "a", "v": "x" * (_collection.MAX_ROW_BYTES - overhead)}])
    with pytest.raises(ValueError, match=r"rows\[1\] \(id='b'\) is 16,385 bytes"):
        coll.write([{"id": "a"}, {"id": "b", "v": "x" * (_collection.MAX_ROW_BYTES - overhead + 1)}])
    assert len(proxy.calls) == 1
    # Multi-byte characters count by their UTF-8 size.
    with pytest.raises(ValueError, match="bytes as JSON"):
        coll.write([{"id": "a", "v": "币" * 6000}])


def test_write_batches_by_request_size(proxy, coll, monkeypatch):
    monkeypatch.setattr(_collection, "MAX_REQUEST_BYTES", 100)
    rows = [{"id": str(i), "v": "x" * 20} for i in range(7)]
    coll.write(rows)
    bodies = [c[2] for c in proxy.calls]
    assert len(bodies) > 1
    assert all(len(b) <= 100 for b in bodies)
    sent = [doc for b in bodies for doc in ndjson(b)]
    assert [d["id"] for d in sent[1::2]] == [str(i) for i in range(7)]


@pytest.mark.parametrize("wait", [True, False])
def test_only_the_last_request_waits(proxy, coll, monkeypatch, wait):
    monkeypatch.setattr(_collection, "MAX_REQUEST_BYTES", 100)
    coll.write([{"id": str(i), "v": "x" * 20} for i in range(7)], wait=wait)
    waits = [c[3] for c in proxy.calls]
    assert len(waits) > 1
    assert waits == [False] * (len(waits) - 1) + [wait]


def test_write_reports_failed_rows(proxy, coll, monkeypatch):
    monkeypatch.setattr(_collection, "MAX_REQUEST_BYTES", 120)

    def resp(body):
        items = []
        for action in ndjson(body)[::2]:
            _id = action["index"]["_id"]
            if _id == "3":
                items.append({"index": {"_id": _id, "status": 400, "error": {
                    "type": "mapper_parsing_exception", "reason": "failed to parse field [v]"}}})
            else:
                items.append({"index": {"_id": _id, "status": 201}})
        return {"errors": any("error" in i["index"] for i in items), "items": items}

    proxy.bulk_resp = resp
    rows = [{"id": str(i), "v": "x" * 20} for i in range(8)]
    with pytest.raises(CollectionWriteError) as ei:
        coll.write(rows)
    assert ei.value.failures == [(3, "3", "mapper_parsing_exception: failed to parse field [v]")]
    msg = str(ei.value)
    assert "rows[3] (id='3')" in msg and "were not sent" in msg
    sent_ids = [d["_id"] for c in proxy.calls for d in
                (x["index"] for x in ndjson(c[2])[::2])]
    assert "7" not in sent_ids


def test_delete(proxy, coll):
    proxy.bulk_resp = lambda body: {"errors": False, "items": [
        {"delete": {"_id": "eth", "status": 200, "result": "deleted"}},
        {"delete": {"_id": "nope", "status": 404, "result": "not_found"}}]}
    coll.delete(["eth", "nope"])
    assert ndjson(proxy.calls[0][2]) == [{"delete": {"_id": "eth"}}, {"delete": {"_id": "nope"}}]
    with pytest.raises(TypeError):
        coll.delete("eth")


class FakeRpcError(grpc.RpcError):
    def __init__(self, code, details):
        self._code, self._details = code, details

    def code(self):
        return self._code

    def details(self):
        return self._details


@pytest.mark.parametrize("code, hint", [
    (grpc.StatusCode.NOT_FOUND, "Collections page"),
    (grpc.StatusCode.INVALID_ARGUMENT, "whitelist"),
    (grpc.StatusCode.PERMISSION_DENIED, "functions can only read"),
])
def test_rpc_errors_name_the_call(monkeypatch, coll, code, hint):
    def fail(*a, **k):
        raise FakeRpcError(code, "proxy said no")

    monkeypatch.setattr(_transport, "search", fail)
    with pytest.raises(CollectionRpcError) as ei:
        coll.filter(C.a == 1).query()
    err = ei.value
    assert str(err).startswith(f"Collection.query on demo.tokens: {code.name}: proxy said no")
    assert hint in str(err)
    assert err.code() == code and isinstance(err, grpc.RpcError)
    assert isinstance(err.__cause__, FakeRpcError)


def test_proxy_socket_required(monkeypatch, coll):
    monkeypatch.delenv("PROXY_SOCKET_PATH", raising=False)
    with pytest.raises(RuntimeError, match="PROXY_SOCKET_PATH"):
        coll.count()
