"""Train PyTorch LateNet on MBTA bus splits and log runs to MLflow."""

import argparse
import os
import subprocess
from pathlib import Path

import mlflow
import mlflow.pytorch
import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import yaml
from sklearn.metrics import average_precision_score, roc_auc_score
from torch.utils.data import DataLoader, TensorDataset

# ---------------------------------------------------------------------------
# Helpers: Git commit & DVC hashes
# ---------------------------------------------------------------------------

def get_git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], stderr=subprocess.DEVNULL
        ).decode().strip()
    except Exception:
        return "unknown"


def get_dvc_md5(dvc_path: str) -> str:
    path = Path(dvc_path)
    if not path.exists():
        return "missing"
    with open(path, "r") as f:
        meta = yaml.safe_load(f)
    return meta["outs"][0].get("md5", "unknown")


# ---------------------------------------------------------------------------
# Preprocessing & Vocabularies (Index 0 = Unknown / Unseen)
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Training & Evaluation Loops
# ---------------------------------------------------------------------------

def evaluate(model: nn.Module, loader: DataLoader, criterion: nn.Module, device: torch.device):
    model.eval()
    total_loss = 0.0
    all_probs, all_targets = [], []

    with torch.no_grad():
        for r, s, x_num, y in loader:
            r, s, x_num, y = r.to(device), s.to(device), x_num.to(device), y.to(device)
            logits = model(r, s, x_num)
            loss = criterion(logits, y)
            total_loss += loss.item() * len(y)
            all_probs.append(torch.sigmoid(logits).cpu().numpy())
            all_targets.append(y.cpu().numpy())

    probs = np.concatenate(all_probs)
    targets = np.concatenate(all_targets)
    avg_loss = total_loss / len(targets)
    auc = roc_auc_score(targets, probs)
    pr_auc = average_precision_score(targets, probs)
    return avg_loss, auc, pr_auc


def main():
    parser = argparse.ArgumentParser(description="Train LateNet from YAML config")
    parser.add_argument("--config", type=str, required=True, help="Path to YAML config")
    parser.add_argument("--register", action="store_true", help="Register model in MLflow")
    parser.add_argument("--save-model", action="store_true", help="Save models/latenet.pt")
    args = parser.parse_args()

    with open(args.config, "r") as f:
        cfg = yaml.safe_load(f)

    # Reproducibility
    seed = cfg.get("seed", 42)
    torch.manual_seed(seed)
    np.random.seed(seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    # Load splits
    train_df = pd.read_parquet("data/splits/train.parquet")
    val_df = pd.read_parquet("data/splits/val.parquet")

    # Build vocabs & features on train only
    route_vocab = build_vocab(train_df["route_id"])
    stop_vocab = build_vocab(train_df["stop_id"])

    r_train = encode_categorical(train_df["route_id"], route_vocab)
    s_train = encode_categorical(train_df["stop_id"], stop_vocab)
    x_train, num_stats = extract_numeric_features(train_df)
    y_train = train_df["late"].astype(np.float32).to_numpy()

    r_val = encode_categorical(val_df["route_id"], route_vocab)
    s_val = encode_categorical(val_df["stop_id"], stop_vocab)
    x_val, _ = extract_numeric_features(val_df, stats=num_stats)
    y_val = val_df["late"].astype(np.float32).to_numpy()

    batch_size = int(cfg.get("batch_size", 256))
    train_ds = TensorDataset(
        torch.tensor(r_train), torch.tensor(s_train), torch.tensor(x_train), torch.tensor(y_train)
    )
    val_ds = TensorDataset(
        torch.tensor(r_val), torch.tensor(s_val), torch.tensor(x_val), torch.tensor(y_val)
    )
    train_loader = DataLoader(train_ds, batch_size=batch_size, shuffle=True)
    val_loader = DataLoader(val_ds, batch_size=batch_size * 2, shuffle=False)

    # Instantiate model
    model = LateNet(
        num_routes=len(route_vocab),
        num_stops=len(stop_vocab),
        num_numeric=x_train.shape[1],
        embedding_dim=int(cfg.get("embedding_dim", 16)),
        hidden_dim=int(cfg.get("hidden_dim", 128)),
        num_layers=int(cfg.get("num_layers", 2)),
        dropout=float(cfg.get("dropout", 0.2)),
    ).to(device)

    param_count = sum(p.numel() for p in model.parameters())
    criterion = nn.BCEWithLogitsLoss()
    optimizer = torch.optim.Adam(model.parameters(), lr=float(cfg.get("lr", 0.001)))

    # MLflow setup
    mlflow.set_tracking_uri("sqlite:///mlflow.db")
    experiment_name = cfg.get("experiment_name", "pulse-latenet")
    mlflow.set_experiment(experiment_name)
    run_name = cfg.get("run_name", Path(args.config).stem)

    epochs = int(cfg.get("epochs", 20))
    patience = int(cfg.get("patience", 3))
    best_val_auc = -1.0
    best_state = None
    no_improve = 0

    with mlflow.start_run(run_name=run_name) as run:
        mlflow.log_params({
            "config_file": args.config,
            "batch_size": batch_size,
            "lr": float(cfg.get("lr", 0.001)),
            "hidden_dim": int(cfg.get("hidden_dim", 128)),
            "num_layers": int(cfg.get("num_layers", 2)),
            "dropout": float(cfg.get("dropout", 0.2)),
            "embedding_dim": int(cfg.get("embedding_dim", 16)),
            "epochs": epochs,
            "patience": patience,
            "param_count": param_count,
            "git_commit": get_git_commit(),
            "dvc_train_md5": get_dvc_md5("data/splits/train.parquet.dvc"),
            "dvc_val_md5": get_dvc_md5("data/splits/val.parquet.dvc"),
            "dvc_test_md5": get_dvc_md5("data/splits/test.parquet.dvc"),
        })

        for epoch in range(1, epochs + 1):
            model.train()
            running_loss = 0.0
            for r, s, x_num, y in train_loader:
                r, s, x_num, y = r.to(device), s.to(device), x_num.to(device), y.to(device)
                optimizer.zero_grad()
                logits = model(r, s, x_num)
                loss = criterion(logits, y)
                loss.backward()
                optimizer.step()
                running_loss += loss.item() * len(y)

            train_loss = running_loss / len(train_ds)
            val_loss, val_auc, val_pr_auc = evaluate(model, val_loader, criterion, device)

            mlflow.log_metrics(
                {
                    "train_loss": train_loss,
                    "val_loss": val_loss,
                    "val_auc": val_auc,
                    "val_pr_auc": val_pr_auc,
                },
                step=epoch,
            )
            print(
                f"Epoch {epoch:02d}/{epochs} | "
                f"train_loss={train_loss:.4f} | val_loss={val_loss:.4f} | "
                f"val_auc={val_auc:.4f} | val_pr_auc={val_pr_auc:.4f}"
            )

            if val_auc > best_val_auc:
                best_val_auc = val_auc
                best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
                no_improve = 0
            else:
                no_improve += 1
                if no_improve >= patience:
                    print(f"Early stopping at epoch {epoch} (best val_auc={best_val_auc:.4f})")
                    break

        mlflow.log_metric("best_val_auc", best_val_auc)

        if best_state is not None:
            model.load_state_dict(best_state)

        # Save checkpoint if requested or if running final.yaml
        if args.save_model or Path(args.config).stem == "final":
            os.makedirs("models", exist_ok=True)
            checkpoint = {
                "model_state_dict": model.state_dict(),
                "model_kwargs": {
                    "num_routes": len(route_vocab),
                    "num_stops": len(stop_vocab),
                    "num_numeric": x_train.shape[1],
                    "embedding_dim": int(cfg.get("embedding_dim", 16)),
                    "hidden_dim": int(cfg.get("hidden_dim", 128)),
                    "num_layers": int(cfg.get("num_layers", 2)),
                    "dropout": float(cfg.get("dropout", 0.2)),
                },
                "route_vocab": route_vocab,
                "stop_vocab": stop_vocab,
                "num_stats": num_stats,
                "param_count": param_count,
                "run_id": run.info.run_id,
            }
            torch.save(checkpoint, "models/latenet.pt")
            print(f"Saved models/latenet.pt ({param_count:,} params, run_id={run.info.run_id})")

        # Log & optionally register in MLflow Model Registry
        if args.register or Path(args.config).stem == "final":
            mlflow.pytorch.log_model(
                model,
                artifact_path="model",
                registered_model_name="pulse-latenet",
            )
            print("Registered model as 'pulse-latenet' in MLflow Model Registry.")


if __name__ == "__main__":
    main()