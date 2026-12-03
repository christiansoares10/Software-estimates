"""Trade plug-ins. A trade supplies scope vocabulary, default assemblies and
obligation parsing hints. Add a module and register it in TRADES."""
from . import finish_carpentry, siding_trim

TRADES = {siding_trim.CODE: siding_trim, finish_carpentry.CODE: finish_carpentry}


def get_trade(code: str):
    return TRADES[code]
