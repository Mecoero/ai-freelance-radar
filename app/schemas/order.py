from datetime import datetime
from pydantic import BaseModel, ConfigDict


class OrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    external_id: str
    source: str
    title: str
    description: str
    url: str
    budget: str | None = None
    ai_score: int | None = None
    ai_reason: str | None = None
    draft_bid: str | None = None
    status: str
    created_at: datetime
    bids_count: int | None = None
