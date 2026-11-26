from asyncio import Semaphore
from datetime import date
from decimal import Decimal
from enum import StrEnum, auto

from asyncstdlib import zip as azip
from funcy import curry, lsplit
from httpx2 import AsyncClient
from pydantic import BaseModel, ConfigDict, field_validator

from clients.web import Request, get_batch
from utils import (
    ReverseOrderedEnum,
    keys_dict,
    parse_date,
    select_one_from_response,
    str_percent_to_decimal,
)

CONFIG = {
    "smartlab": {
        "url": "https://smart-lab.ru/q/bonds/{isin}/",
        "concurrency": 15,
        "selectors": {
            "grade": ".linear-progress-bar__text",
            "type": (
                "article.quotes-info-list__item:nth-child(2) > div:nth-child(1) > "
                "div:nth-child(1) > div:nth-child(2)"
            ),
            "frequency": (
                "article.quotes-info-list__item:nth-child(2) > div:nth-child(1) > "
                "div:nth-child(12) > div:nth-child(2)"
            ),
            "profitability": (
                "article.quotes-info-list__item:nth-child(1) > div:nth-child(1) > "
                "div:nth-child(2) > div:nth-child(2)"
            ),
            "coupon": (
                "article.quotes-info-list__item:nth-child(2) > div:nth-child(1) > "
                "div:nth-child(13) > div:nth-child(2)"
            ),
            "quote": (
                "article.quotes-info-list__item:nth-child(1) > div:nth-child(1) > "
                "div:nth-child(1) > div:nth-child(2)"
            ),
            "nominal": (
                "div.quotes-simple-table__row:nth-child(12) > div:nth-child(2)"
            ),
            "maturity_date": (
                "article.quotes-info-list__item:nth-child(1) > div:nth-child(1) > "
                "div:nth-child(8) > div:nth-child(2)"
            ),
            "offer_date": (
                "article.quotes-info-list__item:nth-child(1) > div:nth-child(1) > "
                "div:nth-child(9) > div:nth-child(2)"
            ),
            "offer_type": (
                "article.quotes-info-list__item:nth-child(1) > div:nth-child(1) > "
                "div:nth-child(10) > div:nth-child(2)"
            ),
            "sector": (
                "article.quotes-info-list__item:nth-child(5) > div:nth-child(1) > "
                "div:nth-child(3) > div:nth-child(2)"
            ),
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
        if coupon_period > 150:
            return Frequency.SEMIYEARLY
        if coupon_period > 70:
            return Frequency.QUARTERLY
        if coupon_period > 25:
            return Frequency.MONTHLY

        raise ValueError(coupon_period)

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

    @field_validator("frequency", mode="before")
    @classmethod
    def parse_frequency(cls, v):
        if v in Frequency:
            return v
        return Frequency.from_value(v)

    @field_validator("type", mode="before")
    @classmethod
    def parse_type(cls, v):
        if v in BondType:
            return v
        return BondType.from_value(v)

    @field_validator("coupon", "quote", "profitability", mode="before")
    @classmethod
    def parse_percents(cls, v):
        if isinstance(v, Decimal | None):
            return v
        return str_percent_to_decimal(v)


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
    values = {
        str(sel): select_one_from_response(response, path)
        for sel, path in selectors.items()
    }

    if values["offer_type"].startswith("Call") and values["offer_date"]:
        values["maturity_date"] = values["offer_date"]

    values["coupon"] = values["coupon"] or values["profitability"]

    return values


@curry
def _is_outdated(db: dict, isin: list[str]) -> bool:
    ticker = db.get(isin)

    if ticker is None:
        return False

    return ticker.is_outdated
