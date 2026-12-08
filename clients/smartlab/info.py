from asyncio import Semaphore
from datetime import date
from decimal import Decimal
from enum import StrEnum, auto

from asyncstdlib import zip as azip
from funcy import curry, lsplit
from httpx2 import AsyncClient
from pydantic import (
    BaseModel,
    ConfigDict,
    computed_field,
    field_validator,
)

from clients.web import Request, get_batch
from utils import (
    ReverseOrderedEnum,
    keys_dict,
    parse_currency,
    parse_date,
    select_text_list_from_response,
    select_values_from_response,
    str_percent_to_decimal,
)


def _table_path(*, column: int, row: int) -> str:
    return (
        f"article.quotes-info-list__item:nth-child({column}) > div:nth-child(1) > "
        f"div:nth-child({row}) > div:nth-child(2)"
    )


CONFIG = {
    "smartlab": {
        "url": "https://smart-lab.ru/q/bonds/{isin}/",
        "concurrency": 15,
        "selectors": {
            "grade": ".linear-progress-bar__text",
            "quote": _table_path(column=1, row=1),
            "profitability": _table_path(column=1, row=2),
            "maturity_date": _table_path(column=1, row=9),
            "offer_date": _table_path(column=1, row=10),
            "offer_type": _table_path(column=1, row=11),
            "nominal": _table_path(column=1, row=13),
            "type": _table_path(column=2, row=1),
            "coupon": _table_path(column=2, row=3),
            "coupon_rubles": _table_path(column=2, row=4),
            "frequency": _table_path(column=2, row=12),
            "sector": _table_path(column=5, row=3),
            "paid_coupons": "tr.paid > td:nth-child(3)",
        },
    },
}


class Frequency(StrEnum):
    MONTHLY = auto()
    QUARTERLY = auto()
    SEMIYEARLY = auto()
    YEARLY = auto()

    @classmethod
    def from_value(cls, v) -> Frequency | None:
        if v is None:
            return v

        coupon_period = int(v)
        if coupon_period > 300:
            return Frequency.YEARLY
        elif coupon_period > 150:
            return Frequency.SEMIYEARLY
        elif coupon_period > 70:
            return Frequency.QUARTERLY
        else:
            return Frequency.MONTHLY

    def get_paids_per_year(self) -> int:
        match self:
            case self.MONTHLY:
                return 12
            case self.QUARTERLY:
                return 4
            case self.SEMIYEARLY:
                return 2
            case self.YEARLY:
                return 1
            case _:
                raise ValueError(self)


class BondType(StrEnum):
    AMORTIZED = auto()
    FIX_KNOWN = auto()
    FIX_UNKNOWN = auto()
    FLOATER = auto()
    LINKER = auto()
    CONVERTIBLE = auto()

    @classmethod
    def from_value(cls, v) -> BondType:
        return {
            "Амортизируемая облигация": cls.AMORTIZED,
            "Облигация с фиксированным (известным) купоном": cls.FIX_KNOWN,
            "Облигация с фиксированным (неизвестным) купоном": cls.FIX_UNKNOWN,
            "Линкер/облигация с индексируемым номиналом": cls.LINKER,
            "Облигация с плавающим купоном": cls.FLOATER,
            "Конвертируемая облигация": cls.CONVERTIBLE,
        }[v]

    @classmethod
    def humanize(cls, v: BondType) -> str:
        match v:
            case (
                cls.FIX_KNOWN
                | cls.FIX_UNKNOWN
                | cls.AMORTIZED
                | cls.LINKER
                | cls.CONVERTIBLE
            ):
                return "Фикс"
            case cls.FLOATER:
                return "Флоат"
            case _:
                msg = f"{v=}"
                raise ValueError(msg)


class Sector(StrEnum):
    BANKING = "Банки"
    GOV = "Гос"
    FOOD = "Еда"
    LEASING = "Лизинг"
    INDUSTRY = "Производство"
    OTHER = "Прочее"
    RESOURCES = "Ресурсы"
    DEVELOPMENT = "Строительство"
    TRADING = "Торговля"
    TRANSPORT = "Транспорт"
    SERVICES = "Услуги"
    FARMA = "Фармацевтика"

    @classmethod
    def from_value(cls, v: str) -> Sector:
        return {
            "Машиностроение": Sector.INDUSTRY,
            "МФО": Sector.SERVICES,
            "Другие услуг": Sector.SERVICES,
            "Электроэнергетика": Sector.INDUSTRY,
            "Нефтегазовая отрасль": Sector.RESOURCES,
            "Горнодобывающие": Sector.RESOURCES,
            "Ломбарды": Sector.SERVICES,
            "Недвижимость": Sector.SERVICES,
            "Хим.пром": Sector.INDUSTRY,
            "Пищевая пром.": Sector.FOOD,
            "Сельское хозяйство": Sector.FOOD,
            "Черная металлургия": Sector.INDUSTRY,
            "Оборонная промышленность": Sector.INDUSTRY,
            "Потреб.услуги": Sector.SERVICES,
            "Телекомы": Sector.SERVICES,
            "IT компании": Sector.OTHER,
            "Высокие технологии": Sector.OTHER,
            "Другая промышленность": Sector.INDUSTRY,
            "Финансы прочие": Sector.BANKING,
            "Цветная Металлургия": Sector.INDUSTRY,
            "Холдинг": Sector.OTHER,
            "Субфедеральные": Sector.GOV,
            "Медицина": Sector.FARMA,
            "Структурные продукты": Sector.OTHER,
            "Ипотечные агенты": Sector.BANKING,
        }.get(v, v)


class Grade(ReverseOrderedEnum, StrEnum):
    AAA = "AAA"
    AA_PLUS = "AA+"
    AA = "AA"
    AA_MINUS = "AA-"
    A_PLUS = "A+"
    A = "A"
    A_MINUS = "A-"
    BBB_PLUS = "BBB+"
    BBB = "BBB"
    BBB_MINUS = "BBB-"
    BB_PLUS = "BB+"
    BB = "BB"
    BB_MINUS = "BB-"
    B_PLUS = "B+"
    B = "B"
    B_MINUS = "B-"
    CCC_PLUS = "CCC+"
    CCC = "CCC"
    CCC_MINUS = "CCC-"
    CC_PLUS = "CC+"
    CC = "CC"
    CC_MINUS = "CC-"
    C_PLUS = "C+"
    C = "C"
    C_MINUS = "C-"
    D_PLUS = "D+"
    D = "D"


class SmartlabInfo(BaseModel):
    grade: Grade
    type: BondType
    frequency: Frequency | None
    coupon: Decimal
    profitability: Decimal | None
    quote: Decimal
    nominal: Decimal
    maturity_date: date
    sector: Sector

    model_config = ConfigDict(extra="ignore")

    @field_validator("maturity_date", mode="before")
    @classmethod
    def parse_dt(cls, v):
        if isinstance(v, date):
            return v
        return parse_date(v, "%d.%m.%Y", "%d-%m-%Y", "%Y-%m-%d")

    @field_validator("sector", mode="before")
    @classmethod
    def parse_sector(cls, v):
        if v in Sector:
            return v
        return Sector.from_value(v)

    @field_validator("type", mode="before")
    @classmethod
    def parse_type(cls, v):
        if v in BondType:
            return v
        return BondType.from_value(v)

    @field_validator("quote", "profitability", mode="before")
    @classmethod
    def parse_percents(cls, v):
        if isinstance(v, Decimal | None):
            return v
        return str_percent_to_decimal(v)


class CouponInfo(BaseModel):
    frequency: Frequency
    nominal: Decimal
    coupon_rubles: Decimal
    paid_coupons: list[Decimal]

    model_config = ConfigDict(extra="ignore")

    @field_validator("frequency", mode="before")
    @classmethod
    def parse_frequency(cls, v):
        return Frequency.from_value(v)

    @field_validator("coupon_rubles", mode="before")
    @classmethod
    def parse_coupon_rubles(cls, v):
        return parse_currency(v)

    @field_validator("paid_coupons", mode="before")
    @classmethod
    def parse_coupons(cls, raw_coupons):
        return [parse_currency(v) for v in raw_coupons]

    @computed_field
    @property
    def coupon(self) -> Decimal:
        return self._get_year_yield() / self.nominal * 100

    def _get_year_yield(self) -> Decimal:
        if self.coupon_rubles:
            coupon = self.coupon_rubles
        elif self.paid_coupons:
            coupon = self.paid_coupons[-1]
        else:
            raise ValueError

        return coupon * self.frequency.get_paids_per_year()


async def get_smartlab_info(
    client: AsyncClient, *, db: dict, isins: list[str], update: bool = False
) -> dict[str, SmartlabInfo]:
    if update:
        outdated_isins, cached_isins = isins, []
    else:
        outdated_isins, cached_isins = lsplit(_is_outdated(db), isins)

    pages = await _get_pages(client, outdated_isins)
    infos = {
        isin: SmartlabInfo(**_parse_page(response))
        async for isin, response in azip(outdated_isins, pages)
    }
    return infos | keys_dict(db, cached_isins, cast_to=SmartlabInfo)


async def _get_pages(client, isins):  # ruff: ignore[unused-async]
    config = CONFIG["smartlab"]

    sem = Semaphore(config["concurrency"])
    reqs = [Request(sem=sem, url=config["url"].format(isin=isin)) for isin in isins]

    caption = "Getting full info from smartlab"
    return get_batch(caption, client, reqs)


def _parse_page(response):
    selectors = CONFIG["smartlab"]["selectors"]
    values = dict(
        zip(selectors, select_values_from_response(response, *selectors.values()))
    )
    values["paid_coupons"] = select_text_list_from_response(
        response, selectors["paid_coupons"]
    )

    if values["offer_type"].startswith("Call") and values["offer_date"]:
        values["maturity_date"] = values["offer_date"]

    coupon_fields = ["frequency", "nominal", "coupon"]
    return values | CouponInfo(**values).model_dump(include=coupon_fields)


@curry
def _is_outdated(db: dict, isin: list[str]) -> bool:
    ticker = db.get(isin)

    if ticker is None:
        return False

    return ticker.is_outdated
