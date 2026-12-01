# chaintable-py
chaintable components python sdk

## Collection（OpenSearch）

```python
from chaintable.opensearch import Collection, C

coll = Collection("demo.tokens")

# 读：filter 只过滤、不影响相关度；search 按相关度排序。条件用 & | ~ 组合
rows = (coll.search(C.name.match_prefix("ether") | C.symbol.match("eth"))
            .filter(C.price > 1)
            .query(order_by="price DESC", limit=20, offset=0))
total = coll.filter(C.chain.in_(["eth", "base"])).count()

# 写：每行必须有 id（str 或 int），同 id 整行覆盖；每行 JSON 不超过 16KB
coll.write([{"id": "eth", "name": "Ethereum", "price": 2000}])  # 约 1 秒后可搜到
coll.write([{"id": "btc", "name": "Bitcoin"}], wait=True)       # 等到能搜到再返回
coll.delete(["eth"])

coll.raw({"query": {"multi_match": {"query": "ether", "fields": ["name", "symbol"]}}})
coll.schema()
```

- SDK 把链式写法翻成 OpenSearch JSON，经 proxy（`PROXY_SOCKET_PATH`）发出；proxy 按白名单检查后转发。`Query.search_body()` / `count_body()` 可打印实际发送的 JSON。
- `query()` 的 `limit` 默认 10，必须大于 0；翻页最深到第 1 万条，总数用 `count()`。
- `order_by` 按字符串字段排序时，SDK 会读一次 collection 的结构（mapping）并缓存。
- 写入按每次请求 10MB 自动分批；有行失败时抛 `CollectionWriteError`，列出失败的行和原因。
- 写入后约 1 秒才能搜到。`write()` / `delete()` 传 `wait=True` 会等到能搜到再返回，最多多等 1 秒；分成多次请求时只有最后一次等。写完马上要查才需要开。
- Function 中只能读，`write()` / `delete()` 会被拒绝。
