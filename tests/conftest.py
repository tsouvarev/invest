from pytest import fixture

from .factories import TickerFactory


@fixture
def ticker():
    return TickerFactory.build()
