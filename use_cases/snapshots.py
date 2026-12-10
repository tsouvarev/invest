from collections import defaultdict
from collections.abc import Iterator
from datetime import date, datetime
from enum import IntEnum, auto
from io import StringIO
from itertools import pairwise
from operator import attrgetter
from pathlib import Path
from textwrap import shorten
from typing import IO, NamedTuple

from funcy import compact, first, group_by, lfilter
from ordered_enum import OrderedEnum
from pydantic import BaseModel
from whatever import that

from utils import (
    better,
    format_timedelta_with_sign,
    format_with_sign,
    get_model_fields,
    now,
    print_table,
    read_json,
    same,
    worse,
    write_json,
)

from .base import Db, Ticker, Value


class ReasonedSeverity(NamedTuple):
    severity: Severity
    reason: str | None


class Severity(OrderedEnum, IntEnum):
    CRITICAL = auto()
    HIGH = auto()
    MEDIUM = auto()
    LOW = auto()
    IGNORE = auto()

    @property
    def is_valuable(self) -> bool:
        return self != self.IGNORE

    @classmethod
    def humanize(cls, v: Severity) -> str:
        match v:
            case cls.CRITICAL:
                return "Крит!"
            case cls.HIGH:
                return "Важное"
            case cls.MEDIUM:
                return "Текучка"
            case cls.LOW:
                return "Фоновое"


class Change(BaseModel):
    severity: Severity
    reason: str | None = None
    isin: str
    field: str
    from_: Value
    from_ts: datetime
    to_: Value
    to_ts: datetime


def print_diff(db: Db, *snapshots: Db, rich: bool = False) -> None:
    print(stringify_diff(db, *snapshots, rich=rich))


def stringify_diff(db: Db, *snapshots: Db, rich: bool = False) -> str:
    all_changes: list[Change] = diff_snapshots(*compact(snapshots))

    if not all_changes:
        return "Nothing to report"

    with StringIO() as buffer:
        # keeps most critical changes first
        ordered_changes = sorted(all_changes, key=that.severity)
        changes_by_severity = group_by(that.severity, ordered_changes)

        table = []
        for severity, changes in changes_by_severity.items():
            if rich:
                _stringify_rich_diff(buffer, db, severity, changes)
            else:
                table += _stringify_plain_diff(db, severity, changes)

        print_table(table, rich=False, buffer=buffer)
        return buffer.getvalue()


def _stringify_plain_diff(db: Db, severity: Severity, changes: list[Change]) -> list:
    table = [
        (
            "",
            f"\n[underline]{Severity.humanize(severity).upper()}[/underline]\n",
        )
    ]

    for change in sorted(changes, key=attrgetter("field", "to_")):
        ticker = db[change.isin]

        name = ticker.name
        if ticker.is_floater and change.field == "coupon":
            name += " (флоатер)"

        if change.from_ < change.to_:
            colored = better
        elif change.from_ > change.to_:
            colored = worse
        else:
            colored = same

        table.append(
            (name, change.field, change.from_, colored(change.to_), change.reason)
        )
    return table


def _stringify_rich_diff(
    buffer: IO, db: Db, severity: Severity, changes: list[Change]
) -> list[tuple]:
    header = f"<i><b>--- {Severity.humanize(severity)} ---</b></i>"
    table = [(header,)]

    for change in sorted(changes, key=attrgetter("field", "to_")):
        ticker = db[change.isin]

        company = shorten(ticker.company, width=15, break_long_words=False)
        name = f"{company} <sup>{ticker.series}</sup>"
        if ticker.is_floater and change.field == "coupon":
            name = f"(ф) {name}"

        table.append((name, change.field, change.from_, change.to_, change.reason))

    return print_table(
        table,
        fields=["Бумага", "Поле", "Было", "Стало", "Причина"],
        title=Severity.humanize(severity),
        rich=True,
        buffer=buffer,
    )


def write_snapshot(data: Db) -> None:
    dt = now()
    day = dt.date().isoformat()
    ts = dt.time().isoformat()

    path = Path("snapshots") / day
    path.mkdir(exist_ok=True, parents=True)

    write_json(path / f"{ts}.json", data)


def load_snapshot(dt: datetime) -> dict[str, Db]:
    snapshot = {}

    path = Path("snapshots") / dt.date().isoformat()
    for filepath in path.iterdir():
        snapshot |= read_json(filepath, cast_to=Db)

    return snapshot


def iter_snapshots(
    *, exclude_today: bool = False, reverse: bool = False
) -> Iterator[tuple[date, Db]]:
    path = Path("snapshots")

    for day_path in sorted(path.iterdir(), reverse=reverse):
        day = datetime.fromisoformat(day_path.name)
        if exclude_today and day.date() == now().date():
            continue
        yield day, load_snapshot(day)


def diff_snapshots(*snapshots: Db) -> list[Change]:
    isin_snapshots = defaultdict(list)

    for snapshot in snapshots:
        for isin, ticker in snapshot.items():
            isin_snapshots[isin].append(ticker)

    return [
        *_diff_for_isin(isin, isin_snaps)
        for isin, isin_snaps in isin_snapshots.items()
        if len(isin_snaps) > 1
    ]


def _diff_for_isin(isin: str, isin_snapshots: list[Ticker]) -> list[Change]:
    diff = []

    for field in get_model_fields(isin_snapshots[0]):
        if field in {"isin", "ts", "company", "series", "inn", "type"}:
            continue

        diff.extend(_diff_for_field(isin, field, isin_snapshots))

    return diff


def _diff_for_field(
    isin: str, field: str, isin_snapshots: list[Ticker]
) -> Iterator[Change]:
    for snap_former, snap_latter in pairwise(isin_snapshots):
        former, latter = getattr(snap_former, field), getattr(snap_latter, field)

        has_nulls = former is None or latter is None
        is_equal = former == latter
        if has_nulls or (is_equal and field != "quote"):
            continue

        match field:
            case "grade" | "prediction":
                reasoned_severities = _get_severities_for_ordered_enums(former, latter)
            case "sector" | "frequency":
                reasoned_severities = _get_default_severities(Severity.HIGH)
            case "coupon" | "corrected_coupon":
                reasoned_severities = _get_severities_for_coupon(
                    former, latter, snap_former.is_floater
                )
            case "maturity_date":
                reasoned_severities = _get_default_severities(
                    Severity.LOW, format_timedelta_with_sign(latter - former)
                )
            case "quote":
                reasoned_severities = _get_severities_for_quote(former, latter)
            case "nominal":
                reasoned_severities = _get_severities_for_nominal(former, latter)
            case "profitability":
                reasoned_severities = _get_default_severities(
                    Severity.IGNORE, format_with_sign(latter - former)
                )
            case "prediction_date":
                reasoned_severities = _get_default_severities(
                    Severity.IGNORE, format_timedelta_with_sign(latter - former)
                )
            case _:
                raise ValueError(field)

        valuable_severities = lfilter(that.severity.is_valuable, reasoned_severities)
        if not valuable_severities:
            continue

        severities, reasons = zip(*sorted(valuable_severities))
        yield Change(
            severity=first(severities),
            reason=", ".join(compact(reasons)),
            isin=isin,
            field=field,
            from_ts=snap_former.ts.date(),
            from_=former,
            to_ts=snap_latter.ts.date(),
            to_=latter,
        )


def _get_default_severities(
    severity: Severity, reason: str | None = None
) -> Iterator[ReasonedSeverity]:
    yield ReasonedSeverity(severity, reason)


def _get_severities_for_quote(former, latter) -> Iterator[ReasonedSeverity]:
    if latter < 60:
        yield ReasonedSeverity(Severity.CRITICAL, "<60")
    elif former < 70 or latter < 70:
        yield ReasonedSeverity(Severity.HIGH, "<70")
    elif former < 80 or latter < 80:
        yield ReasonedSeverity(Severity.MEDIUM, "<80")

    delta = latter - former
    match abs(delta):
        case v if v > 10:
            severity = Severity.CRITICAL
        case v if v > 8:
            severity = Severity.HIGH
        case v if v > 5:
            severity = Severity.LOW
        case _:
            severity = Severity.IGNORE

    yield ReasonedSeverity(severity, format_with_sign(delta))


def _get_severities_for_coupon(
    former, latter, is_floater
) -> Iterator[ReasonedSeverity]:
    if not is_floater and (former < 15 or latter < 15):
        yield ReasonedSeverity(Severity.HIGH, "<15")

    delta = latter - former
    match abs(delta):
        case v if v < 3:
            severity = Severity.IGNORE
        case v if not is_floater and v > 5:
            severity = Severity.HIGH
        case 0:
            severity = Severity.IGNORE
        case _:
            severity = Severity.LOW

    yield ReasonedSeverity(severity, format_with_sign(delta))


def _get_severities_for_nominal(former, latter) -> Iterator[ReasonedSeverity]:
    delta = (latter - former) / former * 100
    yield ReasonedSeverity(Severity.LOW, f"{format_with_sign(delta, precision=0)}%")


def _get_severities_for_ordered_enums(former, latter) -> Iterator[ReasonedSeverity]:
    severity = Severity.CRITICAL if latter < former else Severity.HIGH
    delta = former.index() - latter.index()
    yield ReasonedSeverity(severity, format_with_sign(delta, precision=0))
