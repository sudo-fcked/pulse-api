"""Request/response schemas, built from the ML spec's feature list.

The seven request fields are the stop-event fields known before the bus
runs. Nothing is derived from the actual arrival time, because when the
app asks, the bus has not arrived yet.
"""

from datetime import datetime
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field


class PredictRequest(BaseModel):
    route_id: str
    stop_id: str
    direction_id: Literal["Inbound", "Outbound"]
    scheduled: datetime
    time_point_order: float = Field(gt=0, le=100)
    point_type: Literal["Startpoint", "Midpoint", "Endpoint"]
    standard_type: Literal["Schedule", "Headway"]

    def to_frame(self) -> pd.DataFrame:
        """One-row DataFrame in the shape the training encoder expects.

        Calendar features are derived from the scheduled time with the
        same rules training used (make_splits.py): day_of_week with
        Monday=0, hour, and minute_of_day = hour*60 + minute.
        """
        scheduled = self.scheduled
        return pd.DataFrame([{
            "route_id": self.route_id,
            "stop_id": self.stop_id,
            "direction_id": self.direction_id,
            "point_type": self.point_type,
            "standard_type": self.standard_type,
            "time_point_order": float(self.time_point_order),
            "day_of_week": scheduled.weekday(),
            "hour": scheduled.hour,
            "minute_of_day": scheduled.hour * 60 + scheduled.minute,
        }])


class PredictResponse(BaseModel):
    probability: float
    late_probability: float
    is_late: bool
    threshold: float
    model_version: str
    unknown_fields: list[str]
    latency_ms: float


class HealthResponse(BaseModel):
    status: str
    model_loaded: bool
    model_version: str
    loaded_at: str | None
