from typing import Annotated

from fastapi import APIRouter
from pydantic import Field

from ..auth import Editor, Viewer
from ..deps import Amount, Body, Currency, Day, Guid, Read, RequestId, Text, Write

router = APIRouter(prefix="/investments")

Ratio = Annotated[int, Field(ge=1, le=10000)]


class Entry(Body):
    request_id: RequestId | None = None
    account_id: Guid
    date: Day
    description: Text = ""
    notes: Text = ""


class Buy(Entry):
    """Either `price` or `amount`, the total before fees."""

    shares: Amount
    price: Amount | None = None
    amount: Amount | None = None
    cash_account_id: Guid
    fee: Amount | None = None
    fee_account_id: Guid | None = None


class Sell(Buy):
    gain_account_id: Guid


class Dividend(Entry):
    amount: Amount
    cash_account_id: Guid
    income_account_id: Guid


class StockSplit(Entry):
    new_shares: Ratio
    old_shares: Ratio
    price: Amount | None = None
    currency: Currency | None = None


class WorkOutGains(Body):
    account_id: Guid
    gain_account_id: Guid


@router.get("/holdings")
async def holdings(user: Viewer, read: Read):
    return await read("investments.holdings")


@router.get("/gains")
async def gains(
    user: Viewer, read: Read, account_id: Guid | None = None, date_from: Day | None = None, date_to: Day | None = None
):
    return await read("investments.gains", account_id=account_id, date_from=date_from, date_to=date_to)


@router.post("/buy", status_code=201)
async def buy(user: Editor, write: Write, body: Buy):
    return await write(user, "investments.buy", body.model_dump(exclude_unset=True))


@router.post("/sell", status_code=201)
async def sell(user: Editor, write: Write, body: Sell):
    return await write(user, "investments.sell", body.model_dump(exclude_unset=True))


@router.post("/dividend", status_code=201)
async def dividend(user: Editor, write: Write, body: Dividend):
    return await write(user, "investments.dividend", body.model_dump(exclude_unset=True))


@router.post("/split", status_code=201)
async def split(user: Editor, write: Write, body: StockSplit):
    return await write(user, "investments.split", body.model_dump(exclude_unset=True))


@router.post("/work-out-gains")
async def work_out_gains(user: Editor, write: Write, body: WorkOutGains):
    """For sales that were entered without a gain, for example in an imported book."""
    return await write(user, "investments.work_out_gains", body.model_dump())
