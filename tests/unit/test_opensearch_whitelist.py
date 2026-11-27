"""Every body the SDK builds passes the proxy whitelist.

whitelist.schema.json lives in the proxy repository and is not shipped with the SDK. Point
COLLECTION_WHITELIST_SCHEMA at a copy to run these tests; CI fetches it from the proxy
repository. Without it they skip.
"""

import json
import os

import pytest

from chaintable.opensearch import C, Collection, _collection, _transport

jsonschema = pytest.importorskip("jsonschema")

_PATH = os.environ.get("COLLECTION_WHITELIST_SCHEMA")
pytestmark = pytest.mark.skipif(not _PATH, reason="COLLECTION_WHITELIST_SCHEMA not set")


@pytest.fixture(scope="module")
def schema():
    with open(_PATH) as f:
        return json.load(f)


def validator(schema, name):
    return jsonschema.Draft7Validator({"$ref": f"#/definitions/{name}",
                                       "definitions": schema["definitions"]})


def check(schema, name, body):
    errors = sorted(validator(schema, name).iter_errors(body), key=str)
    assert not errors, "\n".join(f"{list(e.absolute_path)}: {e.message}" for e in errors)


ALL_LEAVES = [
    C.f == "eth", C.f == 1, C.f != "eth", C.f > 1, C.t <= "2026", C.f.in_(["a"]),
    C.f.not_in([1]), C.f.exists(), C.f.match("a b"), C.f.match("a b", operator="and"),
    C.f.match_phrase("a b"), C.f.match_prefix("a"), C.f.prefix("0x"), C.f.wildcard("0x*"),
    C.f.regexp("0x.+"), C.f.fuzzy("etherum"),
]


@pytest.fixture
def coll(monkeypatch):
    mapping = {"demo.tokens": {"mappings": {"properties": {
        "name": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
        "price": {"type": "double"}}}}}
    monkeypatch.setattr(_transport, "get_mapping", lambda cid: json.dumps(mapping).encode())
    return Collection("demo.tokens")


def test_search_bodies(schema, coll):
    combined = ALL_LEAVES[0]
    for leaf in ALL_LEAVES[1:]:
        combined = (combined | leaf) & ~leaf
    queries = [coll.filter(leaf) for leaf in ALL_LEAVES] + [
        coll.search(combined).filter(combined),
        coll.search(C.name.match("x")),
    ]
    for q in queries:
        check(schema, "search_body", q.search_body(order_by="name DESC, price, _score", limit=50,
                                                   offset=10))
        check(schema, "count_body", q.count_body())
    check(schema, "search_body", coll.filter(C.a == 1).search_body())


def test_bulk_lines(schema, monkeypatch):
    bodies = []
    monkeypatch.setattr(_transport, "bulk",
                        lambda cid, body, wait: bodies.append(body) or b'{"errors":false}')
    coll = Collection("demo.tokens")
    coll.write([{"id": "eth", "name": "Ethereum", "nested": {"a": [1, 2]}}, {"id": 7}])
    coll.delete(["eth", 7])
    for body in bodies:
        lines = [json.loads(line) for line in body.decode().splitlines()]
        i = 0
        while i < len(lines):
            check(schema, "bulk_action", lines[i])
            if "index" in lines[i]:
                i += 1
                check(schema, "bulk_doc", lines[i])
            i += 1


def test_row_limit_matches_the_file(schema):
    assert _collection.MAX_ROW_BYTES == schema["limits"]["bulk_doc_max_bytes"]
