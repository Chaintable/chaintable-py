"""Conditions: `C.price > 1`, `C.name.match("eth")`, combined with `&` / `|` / `~`.

A condition is only a description; it becomes OpenSearch query JSON when a request is built,
because `&` means different things there: inside `search()` it scores (bool.must), inside
`filter()` it does not (bool.filter).

Which copy of a text field a condition reads is decided here, not by the user. A text field is
stored twice (see the collection's field template): `f` is split into words, `f.keyword` keeps the
whole value. Exact comparisons on strings and the pattern queries (prefix / wildcard / regexp) read
`f.keyword`; the match family reads `f`; numbers and booleans have only `f`.
"""

import numbers

_KEYWORD = ".keyword"


class Cond:
    """A condition. Built from `C`, not directly."""

    __slots__ = ()

    def __and__(self, other):
        return _And(_parts(self, _And) + _parts(_require_cond(other), _And))

    def __or__(self, other):
        return _Or(_parts(self, _Or) + _parts(_require_cond(other), _Or))

    def __invert__(self):
        return _Not(self)

    def __bool__(self):
        raise TypeError(
            "a condition has no truth value, so Python's `and` / `or` / `not` would silently drop "
            "one side of it. Use `&` / `|` / `~` instead, and give each comparison its own "
            "parentheses because `&` binds tighter than `==`:\n"
            "    (C.a == 1) & (C.b == 2)        not  C.a == 1 and C.b == 2\n"
            "    ~(C.kind == 'Mint')            not  not (C.kind == 'Mint')")

    def to_query(self, scoring: bool) -> dict:
        """The OpenSearch query for this condition. `scoring` picks bool.must over bool.filter
        for `&`; it is True only under `search()`."""
        raise NotImplementedError

    def __repr__(self):
        import json

        return f"{type(self).__name__}({json.dumps(self.to_query(False), ensure_ascii=False)})"


def _require_cond(other):
    if isinstance(other, Cond):
        return other
    raise TypeError(
        f"expected a condition from chaintable.opensearch.C, got {type(other).__name__}. "
        f"Conditions built with blockdb's C cannot be used on a collection.")


def _parts(cond, kind):
    # Flatten a chain such as A & B & C into one list instead of nesting a bool per operator.
    return list(cond.parts) if isinstance(cond, kind) else [cond]


class _Leaf(Cond):
    __slots__ = ("query",)

    def __init__(self, query: dict):
        self.query = query

    def to_query(self, scoring):
        return self.query


class _And(Cond):
    __slots__ = ("parts",)

    def __init__(self, parts):
        self.parts = tuple(parts)

    def to_query(self, scoring):
        slot = "must" if scoring else "filter"
        return {"bool": {slot: [p.to_query(scoring) for p in self.parts]}}


class _Or(Cond):
    __slots__ = ("parts",)

    def __init__(self, parts):
        self.parts = tuple(parts)

    def to_query(self, scoring):
        # minimum_should_match pins `|` to "at least one": next to must/filter a bare should
        # would turn into an optional clause that only adds to the score.
        return {"bool": {"should": [p.to_query(scoring) for p in self.parts],
                         "minimum_should_match": 1}}


class _Not(Cond):
    __slots__ = ("part",)

    def __init__(self, part):
        self.part = part

    def to_query(self, scoring):
        # must_not never scores, so what is inside it does not need to either.
        return {"bool": {"must_not": [self.part.to_query(False)]}}


def _is_number(v) -> bool:
    return isinstance(v, numbers.Real) and not isinstance(v, bool)


def _exact_field(name: str, value, what: str) -> str:
    """The field an exact comparison reads: `f.keyword` for a string, `f` for a number or bool."""
    if isinstance(value, str):
        return name + _KEYWORD
    if isinstance(value, bool) or _is_number(value):
        return name
    if value is None:
        raise TypeError(f"{what}: cannot compare C.{name} with None; use C.{name}.exists() "
                        f"or ~C.{name}.exists()")
    raise TypeError(f"{what}: C.{name} can be compared with a str, int, float or bool, "
                    f"got {type(value).__name__}")


def _require_str(name: str, value, what: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"C.{name}.{what}() takes a str, got {type(value).__name__}")
    return value


class Field:
    """One field of a collection: `C.price`, or `C["meta.chain"]` for a nested field."""

    __slots__ = ("name",)
    __hash__ = None

    def __init__(self, name: str):
        if not isinstance(name, str) or not name:
            raise TypeError(f"a field name must be a non-empty str, got {name!r}")
        self.name = name

    # Exact comparisons

    def __eq__(self, value):
        return _Leaf({"term": {_exact_field(self.name, value, "=="): value}})

    def __ne__(self, value):
        return ~(self == value)

    def _range(self, op, value, symbol):
        if isinstance(value, bool):
            raise TypeError(f"{symbol}: C.{self.name} cannot be ordered against a bool")
        return _Leaf({"range": {_exact_field(self.name, value, symbol): {op: value}}})

    def __gt__(self, value):
        return self._range("gt", value, ">")

    def __ge__(self, value):
        return self._range("gte", value, ">=")

    def __lt__(self, value):
        return self._range("lt", value, "<")

    def __le__(self, value):
        return self._range("lte", value, "<=")

    def in_(self, values):
        if isinstance(values, (str, bytes)) or not hasattr(values, "__iter__"):
            raise TypeError(f"C.{self.name}.in_() takes a list of values, got "
                            f"{type(values).__name__}")
        values = list(values)
        if not values:
            raise ValueError(f"C.{self.name}.in_() needs at least one value")
        fields = {_exact_field(self.name, v, "in_()") for v in values}
        if len(fields) > 1:
            raise TypeError(f"C.{self.name}.in_() values must be all strings or all numbers/bools")
        return _Leaf({"terms": {fields.pop(): values}})

    def not_in(self, values):
        return ~self.in_(values)

    def exists(self):
        return _Leaf({"exists": {"field": self.name}})

    # Word matching, on the split copy

    def match(self, query: str, operator: str = None):
        """Any word of `query` matches; `operator="and"` requires every word."""
        body = {"query": _require_str(self.name, query, "match")}
        if operator is not None:
            if operator not in ("and", "or"):
                raise ValueError(f"C.{self.name}.match(): operator must be 'and' or 'or', "
                                 f"got {operator!r}")
            body["operator"] = operator
        return _Leaf({"match": {self.name: body}})

    def match_phrase(self, query: str):
        """The words of `query`, next to each other and in this order."""
        return _Leaf({"match_phrase": {self.name: {
            "query": _require_str(self.name, query, "match_phrase")}}})

    def match_prefix(self, query: str):
        """Like match(), but the last word may be unfinished -- for search-as-you-type."""
        return _Leaf({"match_bool_prefix": {self.name: {
            "query": _require_str(self.name, query, "match_prefix")}}})

    def fuzzy(self, query: str):
        """Like match(), tolerating typos."""
        return _Leaf({"match": {self.name: {
            "query": _require_str(self.name, query, "fuzzy"), "fuzziness": "AUTO"}}})

    # Patterns over the whole value, on the keyword copy; case-sensitive

    def prefix(self, value: str):
        return _Leaf({"prefix": {self.name + _KEYWORD: {
            "value": _require_str(self.name, value, "prefix")}}})

    def wildcard(self, pattern: str):
        return _Leaf({"wildcard": {self.name + _KEYWORD: {
            "value": _require_str(self.name, pattern, "wildcard")}}})

    def regexp(self, pattern: str):
        return _Leaf({"regexp": {self.name + _KEYWORD: {
            "value": _require_str(self.name, pattern, "regexp")}}})

    def __bool__(self):
        raise TypeError(f"C.{self.name} is a field, not a condition; compare it, e.g. "
                        f"C.{self.name} == 'x' or C.{self.name}.exists()")

    def __repr__(self):
        return f"C.{self.name}"


class _FieldNamespace:
    """The `C` singleton: every attribute (or item) is the field of that name."""

    __slots__ = ()

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            # copy/pickle and repr() probe for dunders; answering them with a Field would make
            # this object behave very strangely.
            raise AttributeError(name)
        return Field(name)

    def __getitem__(self, name):
        return Field(name)

    def __repr__(self):
        return "C"


C = _FieldNamespace()
