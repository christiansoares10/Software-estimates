"""Trade plug-ins. A trade supplies scope vocabulary, default assemblies and
obligation parsing hints. Add a module and register it in TRADES."""
from . import siding_trim

TRADES = {siding_trim.CODE: siding_trim}


def get_trade(code: str):
    return TRADES[code]
