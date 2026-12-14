"""LateNet model class and feature encoder.

Copied exactly from Project 1 training code (src/train.py) so serving
encodes a stop event the same way training did. Do not rewrite these;
if they change, change them in training and copy again.
"""

import numpy as np
import pandas as pd
import torch
import torch.nn as nn


POINT_TYPES = {"Startpoint": 0, "Midpoint": 1, "Endpoint": 2}
STANDARD_TYPES = {"Schedule": 0, "Headway": 1}


def build_vocab(series: pd.Series) -> dict[str, int]:
    """Map unique string IDs to 1..N; reserve 0 for unseen values."""
    uniques = sorted(series.astype(str).dropna().unique())
    return {val: idx + 1 for idx, val in enumerate(uniques)}


def encode_categorical(series: pd.Series, vocab: dict[str, int]) -> np.ndarray:
    return series.astype(str).map(vocab).fillna(0).astype(np.int64).to_numpy()


def extract_numeric_features(
    df: pd.DataFrame, stats: dict | None = None
) -> tuple[np.ndarray, dict]:
    """Build dense tabular features and standardize continuous columns."""
    out = pd.DataFrame(index=df.index)

    out["direction_num"] = (
        df["direction_id"].astype(str).str.lower().isin(["inbound", "1", "true"])
    ).astype(np.float32)

    out["point_type_num"] = (
        df["point_type"].astype(str).map(POINT_TYPES).fillna(-1).astype(np.float32)
    )
    out["standard_type_num"] = (
        df["standard_type"].astype(str).map(STANDARD_TYPES).fillna(-1).astype(np.float32)
    )

    hour = pd.to_numeric(df["hour"], errors="coerce").fillna(12.0)
    dow = pd.to_numeric(df["day_of_week"], errors="coerce").fillna(0.0)
    out["hour_sin"] = np.sin(2 * np.pi * hour / 24.0)
    out["hour_cos"] = np.cos(2 * np.pi * hour / 24.0)
    out["dow_sin"] = np.sin(2 * np.pi * dow / 7.0)
    out["dow_cos"] = np.cos(2 * np.pi * dow / 7.0)

    cont_cols = ["minute_of_day", "scheduled_headway", "time_point_order"]
    if stats is None:
        stats = {}
        for col in cont_cols:
            vals = pd.to_numeric(df[col], errors="coerce") if col in df else pd.Series(0.0, index=df.index)
            median = float(vals.median()) if not vals.isna().all() else 0.0
            vals = vals.fillna(median)
            mean = float(vals.mean())
            std = float(vals.std()) or 1.0
            stats[col] = {"median": median, "mean": mean, "std": std}
            out[col] = (vals - mean) / std
    else:
        for col in cont_cols:
            s = stats[col]
            vals = pd.to_numeric(df[col], errors="coerce") if col in df else pd.Series(s["median"], index=df.index)
            vals = vals.fillna(s["median"])
            out[col] = (vals - s["mean"]) / s["std"]

    return out.to_numpy(dtype=np.float32), stats


# ---------------------------------------------------------------------------
# Model: LateNet
# ---------------------------------------------------------------------------

class LateNet(nn.Module):
    def __init__(
        self,
        num_routes: int,
        num_stops: int,
        num_numeric: int,
        embedding_dim: int = 32,
        hidden_dim: int = 256,
        num_layers: int = 2,
        dropout: float = 0.2,
    ):
        super().__init__()
        self.route_emb = nn.Embedding(num_routes + 1, embedding_dim, padding_idx=0)
        self.stop_emb = nn.Embedding(num_stops + 1, embedding_dim, padding_idx=0)

        in_dim = embedding_dim * 2 + num_numeric
        layers: list[nn.Module] = []
        curr_dim = in_dim

        for layer_idx in range(num_layers):
            next_dim = hidden_dim if layer_idx == 0 else max(64, curr_dim // 2)
            layers.extend([
                nn.Linear(curr_dim, next_dim),
                nn.BatchNorm1d(next_dim),
                nn.ReLU(),
                nn.Dropout(dropout),
            ])
            curr_dim = next_dim

        layers.append(nn.Linear(curr_dim, 1))
        self.mlp = nn.Sequential(*layers)

    def forward(
        self, route_idx: torch.Tensor, stop_idx: torch.Tensor, x_num: torch.Tensor
    ) -> torch.Tensor:
        r = self.route_emb(route_idx)
        s = self.stop_emb(stop_idx)
        x = torch.cat([r, s, x_num], dim=1)
        return self.mlp(x).squeeze(1)
