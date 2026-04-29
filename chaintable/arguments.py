import sys
from collections import OrderedDict

__all__ = ['get_arguments']


def get_arguments():
    result = OrderedDict()
    for arg in sys.argv[1:]:
        if arg.startswith('--') and '=' in arg:
            key, _, value = arg[2:].partition('=')
            result[key] = value
    return result
