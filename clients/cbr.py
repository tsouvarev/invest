from datetime import date, timedelta
from enum import StrEnum, auto
from itertools import count
from typing import Annotated

from funcy import curry, lsplit
from httpx2 import AsyncClient
from pydantic import BaseModel, ConfigDict, Field, field_validator
from tqdm import tqdm
from whatever import that

from utils import (
    ReverseOrderedEnum,
    has_prefixes,
    indicate_work,
    keys_dict,
    now,
    parse_date,
)

from .moex import MoexInfo

CONFIG = {
    "cbr": {
        "url": "https://ratings.cbr.ru/bitrix/services/main/ajax.php",
        "concurrency": 15,
        "method": "POST",
    },
}
UNKNOWN_PREDICTION_DATE = (now() - timedelta(days=365)).date()


class PredictionsUpdateMode(StrEnum):
    SKIP = auto()
    OUTDATED = auto()
    ALL = auto()


class Prediction(ReverseOrderedEnum, StrEnum):
    POSITIVE = auto()
    STABLE = auto()
    UNKNOWN = auto()
    NEGATIVE = auto()
    WITHDRAWN = auto()

    @classmethod
    def humanize(cls, v: Prediction) -> str:
        match v:
            case cls.STABLE:
                return "Стабильный"
            case cls.UNKNOWN:
                return "Неопределенный"
            case cls.NEGATIVE:
                return "Негативный"
            case cls.POSITIVE:
                return "Позитивный"
            case cls.WITHDRAWN | None:
                return "Отозван"
            case _:
                msg = f"{v=}"
                raise ValueError(msg)


class CbrInfo(BaseModel):
    prediction: Prediction
    prediction_date: date

    model_config = ConfigDict(extra="ignore")


class CbrData(BaseModel):
    item_list: Annotated[list[CbrItem], Field(alias="itemList")]
    page_count: Annotated[int, Field(alias="pageCount")]
    item_count: Annotated[int, Field(alias="itemCount")]


class CbrItem(BaseModel):
    isin: str
    kra_name: Annotated[str, Field(alias="kraName")]
    object_id: Annotated[str, Field(alias="objectId")]
    object_type: Annotated[str, Field(alias="objectType")]
    object_name: Annotated[str, Field(alias="objectName")]
    prediction: str
    rating_action: Annotated[str, Field(alias="ratingAction")]
    release_date: Annotated[date | None, Field(alias="releaseDate")]

    @field_validator("release_date", mode="before")
    @classmethod
    def parse_release_date(cls, v):
        return parse_date(v, "%d.%m.%Y")


async def get_cbr_info(
    client: AsyncClient,
    db: dict,
    inns_db: dict[str, MoexInfo],
    isins: list[str],
    *,
    update_predictions: PredictionsUpdateMode,
) -> dict[str, CbrInfo]:
    if update_predictions == PredictionsUpdateMode.OUTDATED:
        missing_isins, cached_isins = lsplit(_needs_update(db), isins)
    elif update_predictions == PredictionsUpdateMode.SKIP:
        missing_isins, cached_isins = [], isins
    else:
        missing_isins, cached_isins = isins, []

    if not missing_isins:
        return keys_dict(db, cached_isins, cast_to=CbrInfo)

    infos = {}
    csrf_token = await get_cbr_csrf(client)

    if csrf_token is None:
        print("CBR not available, skipping ratings update")
        return keys_dict(db, isins, cast_to=CbrInfo)

    caption = "Loading ratings from CBR"
    for isin in tqdm(missing_isins, caption):
        ticker = inns_db[isin]
        if not ticker:
            continue

        items = await get_predictions(client, csrf_token=csrf_token, inn=ticker.inn)
        company_items = get_company_predictions(items)
        isin_items = [item for item in items if item.isin == isin]

        infos[isin] = _get_last_prediction(company_items or isin_items)

    return infos | keys_dict(db, cached_isins, cast_to=CbrInfo)


async def get_predictions(client, *, csrf_token, inn: str) -> list[CbrItem]:
    items = await _get_cbr_items(client, csrf_token, inn)
    return sorted(items, key=that.release_date, reverse=True)


def get_company_predictions(items: list[CbrItem]) -> list[CbrItem]:
    return [
        item for item in items if not has_prefixes(item.object_type, ("TBND", "TMNB"))
    ]


def _get_last_prediction(predictions: list[CbrItem]) -> CbrInfo:
    withdrawn_kra = set()
    withdrawn_date = UNKNOWN_PREDICTION_DATE

    if not predictions:
        return CbrInfo(
            prediction=Prediction.UNKNOWN, prediction_date=UNKNOWN_PREDICTION_DATE
        )

    for data in predictions:
        kra = data.kra_name
        if kra in withdrawn_kra:
            continue

        if data.rating_action.startswith("WD"):
            withdrawn_kra.add(kra)
            withdrawn_date = data.release_date
        else:
            return CbrInfo(
                prediction=_parse_prediction(data.prediction),
                prediction_date=data.release_date,
            )

    return CbrInfo(prediction=Prediction.WITHDRAWN, prediction_date=withdrawn_date)


def _parse_prediction(s: str) -> Prediction:
    if has_prefixes(s, ("STA", "NA")):
        return Prediction.STABLE

    if has_prefixes(s, ("UN", "DEV", "UNW")) or not s:
        return Prediction.UNKNOWN

    if has_prefixes(s, ("NEG", "OP")):
        return Prediction.NEGATIVE

    if has_prefixes(s, ("POS",)):
        return Prediction.POSITIVE

    msg = f"{s=}"
    raise ValueError(msg)


async def _get_cbr_items(client: AsyncClient, csrf_token, inn: str) -> list[CbrData]:
    config = CONFIG["cbr"]
    predictions = []
    expected_count = 0

    for page in count(1):
        data = {
            "fields[pageNumber]": str(page),
            "fields[pageSize]": "25",
            "fields[sortingField]": "releaseDate",
            "fields[sortingDirection]": "ascending",
        }

        if page > 1:
            action = "searchRatingNavigation"
        else:
            action = "searchRating"
            data["fields[inn]"] = inn

        response = await client.request(
            method=config["method"],
            url=config["url"],
            headers={"X-Bitrix-Csrf-Token": csrf_token},
            params={"mode": "ajax", "c": "prr.form", "action": action},
            data=data,
        )

        if not response.json()["data"]:
            break

        cbr_data = CbrData(**response.json()["data"])
        expected_count = cbr_data.item_count
        predictions.extend(cbr_data.item_list)

        if cbr_data.page_count == page:
            break

    if len(predictions) != expected_count:
        raise ValueError

    return predictions


async def get_cbr_csrf(client: AsyncClient) -> str | None:
    with indicate_work("Getting CSRF token for CBR"):
        response = await client.post(
            CONFIG["cbr"]["url"],
            params={"mode": "ajax", "c": "prr.form", "action": "searchRating"},
            data={"fields[ratingName]": "RU000A10B2D2"},
        )
        if response.is_success:
            return response.json()["errors"][0]["customData"]["csrf"]

        return None


@curry
def _needs_update(db: dict, isin: list[str]) -> bool:
    # skip update only if entry is None or is outdated
    if isin not in db:
        return True

    ticker = db[isin]
    if ticker is None:
        return False

    return not ticker.prediction or ticker.has_outdated_prediction
