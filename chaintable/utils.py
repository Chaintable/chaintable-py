import re
import itertools


__all__ = ['hash_md5', 'chunked', 'is_hexstr', 'is_digitstr', 'is_address']

_LOWER_HEX_ADDRESS_REGEXP = re.compile(r'0x[0-9a-f]{40}')


def hash_md5(*strings: str):
    if any(not isinstance(s, (str, type(None))) for s in strings):
        raise TypeError(f'{strings} should be all strings')
    joined_bytes = b''.join((s.encode() if s is not None else b'') for s in strings)
    import hashlib
    return hashlib.md5(joined_bytes).hexdigest()  # len 32 hexStr


def chunked(iterable, size):
    if size < 1:
        raise ValueError(f'size should be >= 1, got {size}')

    it = iter(iterable)
    while True:
        chunk = tuple(itertools.islice(it, size))
        if not chunk:
            break
        yield chunk


def is_hexstr(s: str, bytes_len=None):
    if isinstance(bytes_len, int) and bytes_len > 0:
        hex_len = bytes_len * 2
        return isinstance(s, str) and bool(re.compile(rf'0x[\da-fA-F]{{{hex_len}}}').fullmatch(s))
    else:
        return isinstance(s, str) and bool(re.compile(r'0x[\da-fA-F]*').fullmatch(s))


def is_digitstr(s: str):
    try:
        int(s)
        return True
    except:
        return False


def is_address(value):
    if not isinstance(value, str):
        return False
    return _LOWER_HEX_ADDRESS_REGEXP.fullmatch(value) is not None
