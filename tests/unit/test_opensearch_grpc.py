"""The real stub over a Unix socket, against an in-process CollectionService."""

import json
from concurrent import futures

import grpc
import pytest

import chaintable._grpc_client  # noqa: F401  puts the generated modules on sys.path
import collection_pb2
import collection_pb2_grpc
from chaintable._grpc_client import connection
from chaintable.opensearch import C, Collection, CollectionRpcError


class Service(collection_pb2_grpc.CollectionServiceServicer):
    def __init__(self):
        self.requests = []

    def Search(self, request, context):
        self.requests.append(("Search", request.collection_id, json.loads(request.body)))
        return collection_pb2.JsonResponse(body=json.dumps(
            {"hits": {"hits": [{"_source": {"id": "eth"}}]}}).encode())

    def Count(self, request, context):
        context.abort(grpc.StatusCode.NOT_FOUND, "collection demo.missing not found")

    def Bulk(self, request, context):
        self.requests.append(("Bulk", request.collection_id, request.body, request.wait))
        return collection_pb2.JsonResponse(body=b'{"errors": false, "items": []}')

    def GetMapping(self, request, context):
        return collection_pb2.JsonResponse(body=json.dumps(
            {"x": {"mappings": {"properties": {"price": {"type": "double"}}}}}).encode())


@pytest.fixture
def service(tmp_path, monkeypatch):
    sock = tmp_path / "proxy.sock"
    svc = Service()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    collection_pb2_grpc.add_CollectionServiceServicer_to_server(svc, server)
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

    coll.write([{"id": "eth"}], wait=True)
    assert service.requests[-1] == ("Bulk", "demo.tokens",
                                    b'{"index":{"_id":"eth"}}\n{"id":"eth"}\n', True)


def test_status_comes_back_explained(service):
    with pytest.raises(CollectionRpcError) as ei:
        Collection("demo.missing").count()
    assert ei.value.code() == grpc.StatusCode.NOT_FOUND
    assert str(ei.value).startswith("Collection.count on demo.missing: NOT_FOUND")
