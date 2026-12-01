"""Each condition translates to the JSON the design doc lists for it."""

import pytest

from chaintable.opensearch import C, Collection


def q(cond, scoring=False):
    return cond.to_query(scoring)


@pytest.mark.parametrize("cond, expected", [
    (C.f == "eth", {"term": {"f.keyword": "eth"}}),
    (C.f == 1, {"term": {"f": 1}}),
    (C.f == 1.5, {"term": {"f": 1.5}}),
    (C.f == True, {"term": {"f": True}}),  # noqa: E712
    (C.f != "eth", {"bool": {"must_not": [{"term": {"f.keyword": "eth"}}]}}),
    (C.f > 1, {"range": {"f": {"gt": 1}}}),
    (C.f >= 1, {"range": {"f": {"gte": 1}}}),
    (C.f < 1, {"range": {"f": {"lt": 1}}}),
    (C.f <= 1, {"range": {"f": {"lte": 1}}}),
    (C.t >= "2026-11-25T00:00:00Z", {"range": {"t.keyword": {"gte": "2026-11-25T00:00:00Z"}}}),
    (C.f.in_(["a", "b"]), {"terms": {"f.keyword": ["a", "b"]}}),
    (C.f.in_([1, 2]), {"terms": {"f": [1, 2]}}),
    (C.f.not_in(["a", "b"]), {"bool": {"must_not": [{"terms": {"f.keyword": ["a", "b"]}}]}}),
    (C.f.exists(), {"exists": {"field": "f"}}),
    (C.f.match("eth usd"), {"match": {"f": {"query": "eth usd"}}}),
    (C.f.match("eth usd", operator="and"), {"match": {"f": {"query": "eth usd", "operator": "and"}}}),
    (C.f.match_phrase("eth usd"), {"match_phrase": {"f": {"query": "eth usd"}}}),
    (C.f.match_prefix("ether"), {"match_bool_prefix": {"f": {"query": "ether"}}}),
    (C.f.prefix("0xab"), {"prefix": {"f.keyword": {"value": "0xab"}}}),
    (C.f.wildcard("0x*ab"), {"wildcard": {"f.keyword": {"value": "0x*ab"}}}),
    (C.f.regexp("0x[0-9a-f]+"), {"regexp": {"f.keyword": {"value": "0x[0-9a-f]+"}}}),
    (C.f.fuzzy("etherum"), {"match": {"f": {"query": "etherum", "fuzziness": "AUTO"}}}),
    (C["meta.chain"] == "eth", {"term": {"meta.chain.keyword": "eth"}}),
])
def test_leaf(cond, expected):
    assert q(cond) == expected


A = C.a == 1
B = C.b == 2
D = C.d == 3


def test_and_depends_on_context():
    assert q(A & B) == {"bool": {"filter": [{"term": {"a": 1}}, {"term": {"b": 2}}]}}
    assert q(A & B, scoring=True) == {"bool": {"must": [{"term": {"a": 1}}, {"term": {"b": 2}}]}}


def test_or_pins_minimum_should_match():
    assert q(A | B) == {"bool": {"should": [{"term": {"a": 1}}, {"term": {"b": 2}}],
                                 "minimum_should_match": 1}}


def test_not():
    assert q(~A) == {"bool": {"must_not": [{"term": {"a": 1}}]}}


def test_chains_flatten():
    assert len(q(A & B & D)["bool"]["filter"]) == 3
    assert len(q(A | B | D)["bool"]["should"]) == 3


def test_nested_or_inside_and_keeps_context():
    got = q((A | B) & D, scoring=True)
    assert got == {"bool": {"must": [
        {"bool": {"should": [{"term": {"a": 1}}, {"term": {"b": 2}}], "minimum_should_match": 1}},
        {"term": {"d": 3}},
    ]}}
    inner_and = q((A & B) | D)["bool"]["should"][0]
    assert inner_and == {"bool": {"filter": [{"term": {"a": 1}}, {"term": {"b": 2}}]}}


def test_python_and_or_not_are_refused():
    with pytest.raises(TypeError, match="&"):
        bool(A)
    with pytest.raises(TypeError, match="&"):
        A and B  # noqa: B015
    with pytest.raises(TypeError):
        1 < C.f < 3  # noqa: B015


def test_foreign_condition_is_refused():
    class BlockdbExpr:
        pass

    with pytest.raises(TypeError, match="blockdb"):
        A & BlockdbExpr()
    with pytest.raises(TypeError, match="blockdb"):
        Collection("demo.tokens").filter(BlockdbExpr())


@pytest.mark.parametrize("make, exc", [
    (lambda: C.f == None, TypeError),  # noqa: E711
    (lambda: C.f == [1], TypeError),
    (lambda: C.f > True, TypeError),
    (lambda: C.f.in_([]), ValueError),
    (lambda: C.f.in_("abc"), TypeError),
    (lambda: C.f.in_(["a", 1]), TypeError),
    (lambda: C.f.match(1), TypeError),
    (lambda: C.f.match("x", operator="xor"), ValueError),
    (lambda: C.f.prefix(1), TypeError),
])
def test_bad_values(make, exc):
    with pytest.raises(exc):
        make()
