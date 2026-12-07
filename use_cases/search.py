from math import ceil
from operator import attrgetter
from types import SimpleNamespace

from funcy import any_fn, autocurry, group_by, lremove
from isodate import parse_duration
from whatever import that

from clients import search_isins
from utils import get_env, print_table, today

from .base import Prediction, Ticker
from .blacklist import Blacklist, is_in_blacklist
from .load import load_from_db

EARLY_MATURITY_CUTOFF = get_env(
    "EARLY_MATURITY_CUTOFF", cast_to=parse_duration, default="P90D"
)
ZERO_TICKER = SimpleNamespace(coupon=0, maturity_date=today())


async def search_tickers(
    client,
    *,
    used_isins: list[str],
    blacklist: Blacklist,
    min_yield: float,
    min_floater_yield: float,
    min_rating: int,
    min_quote: int,
    profitable_months: int,
    exclude_duplicates: bool,
    show_better_duplicates: bool,
    with_vdo: bool,
    with_put_offer: bool,
    with_call_offer: bool,
    with_floaters: bool,
    with_structures: bool,
    with_mortgage: bool,
    with_amortized: bool,
    with_perpetual: bool,
    with_subordered: bool,
    with_indexed: bool,
    with_discount: bool,
    with_convertible: bool,
) -> list[Ticker]:
    search_conditions = [
        ("Число выплат в год", 12),
        ("Месяцев в плюс", profitable_months),
        ("Минимальный купон", min_yield),
        ("Минимальный купон флоатера", min_floater_yield),
        ("Минимальный рейтинг", min_rating),
        ("Минимальная котировка", min_quote),
        ("Исключить дубли компаний", exclude_duplicates),
        ("Показать более выгодные дубли", show_better_duplicates),
        ("Включить высокодоходные", with_vdo),
        ("Включить put-оферты", with_put_offer),
        ("Включить call-оферты", with_call_offer),
        ("Включить флоатеры", with_floaters),
        ("Включить структурные", with_structures),
        ("Включить ипотечные", with_mortgage),
        ("Включить амортизированные", with_amortized),
        ("Включить бессрочные", with_perpetual),
        ("Включить субординированные", with_subordered),
        ("Включить линкеры", with_indexed),
        ("Включить дисконтные", with_discount),
        ("Включить конвертируемые", with_convertible),
    ]
    print_table(search_conditions, title="Условия поиска")

    isins = await search_isins(
        client,
        min_rating=min_rating,
        with_vdo=with_vdo,
        with_put_offer=with_put_offer,
        with_call_offer=with_call_offer,
        with_floaters=with_floaters,
        with_structures=with_structures,
        with_mortgage=with_mortgage,
        with_amortized=with_amortized,
        with_perpetual=with_perpetual,
        with_subordered=with_subordered,
        with_indexed=with_indexed,
        with_discount=with_discount,
        with_convertible=with_convertible,
    )

    new_db = await load_from_db(client, isins=isins, skip_empty=True)
    used_db = await load_from_db(client, isins=used_isins, skip_empty=True)

    new_tickers_by_company = group_by(that._company, new_db.values())
    used_tickers_by_company = group_by(that._company, used_db.values())
    found_tickers = []

    for company, tickers in new_tickers_by_company.items():
        used_tickers = used_tickers_by_company.get(company) or []
        some_tickers = lremove(
            any_fn(
                _has_blacklisted_company_or_isin(blacklist),
                _is_used(used_isins),
                _has_bad_prediction(),
                _has_bad_quote(min_quote),
                _has_too_little_yield(min_yield, min_floater_yield),
                _has_too_little_profitable_months(profitable_months),
                _is_worse_duplicate(show_better_duplicates, used_tickers),
            ),
            tickers,
        )

        if exclude_duplicates:
            some_tickers = some_tickers[:1]

        found_tickers.extend(some_tickers)

    return sorted(found_tickers, key=that.coupon, reverse=True)


@autocurry
def _has_blacklisted_company_or_isin(blacklist: Blacklist, ticker: Ticker) -> bool:
    has_blacklisted = is_in_blacklist(blacklist)
    return has_blacklisted(ticker._company, ticker._isin)


@autocurry
def _is_used(used_isins: list[str], ticker: Ticker) -> bool:
    return ticker.isin in used_isins


@autocurry
def _has_bad_prediction(ticker: Ticker) -> bool:
    return not ticker.prediction or ticker.prediction == Prediction.WITHDRAWN


@autocurry
def _has_bad_quote(min_quote: int, ticker: Ticker) -> bool:
    return not ticker.quote or ticker.quote <= min_quote


@autocurry
def _has_too_little_yield(
    min_yield: float, min_floater_yield: float, ticker: Ticker
) -> bool:
    threshold = min_floater_yield if ticker.is_floater else min_yield
    return ticker.coupon <= threshold


@autocurry
def _has_too_little_profitable_months(profitable_months: int, ticker: Ticker) -> bool:
    if ticker.quote < 95:
        return False

    days_until_mature = (ticker.maturity_date - today()).days
    percents_per_day = ticker.coupon / 365
    days_until_profitable = ceil((ticker.quote - 100) / percents_per_day)

    return (days_until_mature - days_until_profitable) / 30 <= profitable_months


@autocurry
def _is_worse_duplicate(
    show_better_duplicates: bool,  # ruff: ignore[boolean-type-hint-positional-argument]
    used_tickers: list[Ticker],
    ticker: Ticker,
) -> bool:
    if not show_better_duplicates:
        return False

    if used_tickers:
        used_tickers_by_coupon = sorted(
            used_tickers, key=attrgetter("coupon", "maturity_date"), reverse=True
        )
        best_used_ticker = used_tickers_by_coupon[0]
        worst_used_ticker = used_tickers_by_coupon[-1]
    else:
        best_used_ticker, worst_used_ticker = ZERO_TICKER, ZERO_TICKER

    has_better_coupon = ticker.coupon > best_used_ticker.coupon
    has_same_coupon_but_better_maturity = (
        ticker.coupon == best_used_ticker.coupon
        and ticker.maturity_date > best_used_ticker.maturity_date
    )
    max_coupon_ends_early = (
        best_used_ticker.maturity_date - today() < EARLY_MATURITY_CUTOFF
    )
    better_than_min_used_coupon = ticker.coupon > worst_used_ticker.coupon or (
        ticker.coupon == worst_used_ticker.coupon
        and ticker.maturity_date > worst_used_ticker.maturity_date
    )
    return not any(
        [
            has_better_coupon,
            has_same_coupon_but_better_maturity,
            max_coupon_ends_early and better_than_min_used_coupon,
        ]
    )
