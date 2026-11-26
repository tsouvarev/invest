from datetime import date, datetime
from decimal import Decimal
from functools import cached_property

from dateutil.relativedelta import relativedelta
from isodate import parse_duration
from pydantic import (
    AwareDatetime,
    BaseModel,
    FieldSerializationInfo,
    PastDate,
    computed_field,
    field_serializer,
)

from clients import BondType, Frequency, Grade, Prediction, Sector
from utils import get_env, localize_date, localize_digits, localize_percents, now, today

OUTDATED_PREDICTION_CUTOFF = get_env(
    "OUTDATED_PREDICTION_CUTOFF", cast_to=parse_duration, default="P100D"
)
OUTDATED_CUTOFF = get_env("OUTDATED_CUTOFF", cast_to=parse_duration, default="PT2H")

type Db = dict[str, Ticker | None]
type Value = (
    int
    | str
    | date
    | datetime
    | Decimal
    | Prediction
    | Grade
    | BondType
    | Sector
    | Frequency
)


class Ticker(BaseModel):
    ts: AwareDatetime
    isin: str
    type: BondType
    company: str
    series: str
    inn: str
    grade: Grade
    frequency: Frequency | None = None
    nominal: Decimal
    maturity_date: date  # most of the time it's in the future, but sometime it's today
    sector: Sector
    profitability: Decimal | None = None
    coupon: Decimal
    quote: Decimal
    prediction: Prediction
    prediction_date: PastDate

    @field_serializer(
        "coupon", "corrected_coupon", "quote", "profitability", mode="plain"
    )
    @classmethod
    def serialize_percents(cls, v, info: FieldSerializationInfo):
        if info.mode_is_json():
            return v
        return localize_percents(v)

    @field_serializer("nominal", mode="plain")
    @classmethod
    def serialize_digits(cls, v, info: FieldSerializationInfo):
        if info.mode_is_json():
            return v
        return localize_digits(v)

    @field_serializer("maturity_date", "prediction_date", mode="plain")
    @classmethod
    def serialize_date(cls, v, info: FieldSerializationInfo):
        if info.mode_is_json():
            return v
        return localize_date(v)

    @field_serializer("type", mode="plain")
    @classmethod
    def serialize_type(cls, v, info: FieldSerializationInfo):
        if info.mode_is_json():
            return v

        match v:
            case (
                BondType.FIX_KNOWN
                | BondType.FIX_UNKNOWN
                | BondType.AMORTIZED
                | BondType.LINKER
                | BondType.CONVERTIBLE
            ):
                return "Фикс"
            case BondType.FLOATER:
                return "Флоат"
            case _:
                msg = f"{v=}"
                raise ValueError(msg)

    @field_serializer("prediction", mode="plain")
    @classmethod
    def serialize_prediction(cls, v, info: FieldSerializationInfo):
        if info.mode_is_json():
            return v

        match v:
            case Prediction.STABLE:
                return "Стабильный"
            case Prediction.UNKNOWN:
                return "Неопределенный"
            case Prediction.NEGATIVE:
                return "Негативный"
            case Prediction.POSITIVE:
                return "Позитивный"
            case Prediction.WITHDRAWN | None:
                return "Отозван"
            case _:
                msg = f"{v=}"
                raise ValueError(msg)

    @computed_field
    @property
    def corrected_coupon(self) -> Decimal:
        delta = relativedelta(today(), self.maturity_date)
        months_left = abs(delta.years * 12 + delta.months) + 1
        return self.coupon + (100 - self.quote) / months_left

    @computed_field
    @property
    def name(self) -> str:
        return f"{self.company} {self.series}"

    @cached_property
    def _company(self) -> str:
        company = self.company.lower()

        redundant_prefixes = ["гк ", "группа "]
        for prefix in redundant_prefixes:
            company = company.removeprefix(prefix)

        return company

    @cached_property
    def _isin(self):
        return self.isin.lower()

    @property
    def has_outdated_prediction(self) -> bool:
        return self.is_outdated and (
            today() - self.prediction_date > OUTDATED_PREDICTION_CUTOFF
        )

    @property
    def is_outdated(self) -> bool:
        return now() - self.ts > OUTDATED_CUTOFF

    @property
    def is_floater(self) -> bool:
        return self.type == BondType.FLOATER


# updates forward refs
Ticker.model_rebuild(force=True)
