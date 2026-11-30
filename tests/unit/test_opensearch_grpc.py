"""The real stub over a Unix socket, against an in-process Search service."""

import json
from concurrent import futures

import grpc
import pytest

import chaintable._grpc_client  # noqa: F401  puts the generated modules on sys.path
import search_pb2
import search_pb2_grpc
from chaintable._grpc_client import connection
from chaintable.opensearch import C, Collection, CollectionRpcError


class Service(search_pb2_grpc.SearchServicer):
    def __init__(self):
        self.requests = []

    def Search(self, request, context):
        self.requests.append(("Search", request.collection_id, json.loads(request.json)))
        return search_pb2.SearchResponse(json=json.dumps(
            {"hits": {"hits": [{"_source": {"id": "eth"}}]}}).encode())

    def Count(self, request, context):
        context.abort(grpc.StatusCode.NOT_FOUND, "collection demo.missing not found")

    def Bulk(self, request, context):
        self.requests.append(("Bulk", request.collection_id, request.ndjson))
        return search_pb2.BulkResponse(json=b'{"errors": false, "items": []}')

    def Mapping(self, request, context):
        return search_pb2.MappingResponse(json=json.dumps(
            {"x": {"mappings": {"properties": {"price": {"type": "double"}}}}}).encode())


@pytest.fixture
def service(tmp_path, monkeypatch):
    sock = tmp_path / "proxy.sock"
    svc = Service()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    search_pb2_grpc.add_SearchServicer_to_server(svc, server)
    server.add_insecure_port(f"unix:{sock}")
    server.start()
    monkeypatch.setenv("PROXY_SOCKET_PATH", str(sock))
    connection._collection_stub.cache_clear()
    yield svc
    server.stop(None)
    connection._collection_stub.cache_clear()


def test_round_trip(service):
    coll = Collection("demo.tokens")
    assert coll.filter(C.price > 1).query(order_by="price DESC", limit=5) == [{"id": "eth"}]
    assert service.requests[-1] == ("Search", "demo.tokens", {
        "query": {"bool": {"filter": [{"range": {"price": {"gt": 1}}}]}},
        "sort": [{"price": {"order": "desc"}}], "from": 0, "size": 5})

    coll.write([{"id": "eth"}])
    assert service.requests[-1] == ("Bulk", "demo.tokens",
                                    b'{"index":{"_id":"eth"}}\n{"id":"eth"}\n')


def test_wait_is_refused_before_sending(service):
    coll = Collection("demo.tokens")
    for send in (lambda: coll.write([{"id": "eth"}], wait=True),
                 lambda: coll.delete(["eth"], wait=True)):
        with pytest.raises(NotImplementedError, match="wait=True"):
            send()
    assert not any(r[0] == "Bulk" for r in service.requests)


def test_status_comes_back_explained(service):
    with pytest.raises(CollectionRpcError) as ei:
        Collection("demo.missing").count()
    assert ei.value.code() == grpc.StatusCode.NOT_FOUND
    assert str(ei.value).startswith("Collection.count on demo.missing: NOT_FOUND")
