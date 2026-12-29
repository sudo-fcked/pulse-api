### Pulse Model Delivery Report

All numbers below come from the MLflow export in `mlflow_runs.csv` (copied from the Project 1 `pulse` repo). An earlier version of this report carried placeholder numbers from the Nov 3 autograder fixes; those are replaced here with the actual runs.

## 1. Data
* DVC data versions (md5), as logged in every run:
  - train: `2af23255df1bacc3c6c40d5c2ee9e6a6`
  - validation: `1e17fa5d90ad6f1818f99cc2e7c702ca`
  - test: `36e6c3b1baf1ea94317ee09b596fad3f`

## 2. Baselines (validation)
* Majority class (`baseline_majority_class`, run `45dab83e`): accuracy 0.5077, AUC-ROC 0.5000, PR-AUC 0.4923.
* Logistic regression (`baseline_logistic_regression`, run `2fb2d15a`, C=1.0, lbfgs, max_iter=300): accuracy 0.6481, AUC-ROC 0.7041, PR-AUC 0.6762.
* Baseline insight: scheduled time, route, stop, and point type carry real signal — logistic regression lifts AUC 0.20 over the majority baseline before any embeddings.

## 3. Model Development
LateNet runs (all batch 256, git commit `6c41c2c8`):

| Run | Config | Val AUC | Val PR-AUC | Val loss | Params |
|---|---|---|---|---|---|
| latenet_dropout04 | hidden 128, emb 16, dropout 0.4, lr 0.001, 2 layers | 0.7519 | 0.7390 | 0.5948 | 35,377 |
| latenet_lr0005 | hidden 128, emb 16, dropout 0.2, lr 0.0005, 2 layers | 0.7548 | 0.7424 | 0.5917 | 35,377 |
| latenet_deep | hidden 128, emb 16, dropout 0.2, lr 0.001, 3 layers | 0.7565 | 0.7439 | 0.5882 | 39,665 |
| latenet_emb32 | hidden 128, emb 32, dropout 0.2, lr 0.001, 2 layers | 0.7592 | 0.7473 | 0.5868 | 60,641 |
| latenet_wide | hidden 256, emb 16, dropout 0.2, lr 0.001, 2 layers | 0.7606 | 0.7493 | 0.5860 | 65,969 |
| **latenet_final** | **hidden 256, emb 32, dropout 0.2, lr 0.001, 2 layers, 25 epochs, patience 4** | **0.7638** (best 0.7639) | **0.7530** | **0.5848** | **95,329** |

* What improved results: widening the hidden layer (128→256) and the embeddings (16→32) each helped, and combining both in `latenet_final` was best. Extra dropout (0.4) and halving the learning rate both hurt. A third layer helped slightly over the shallow variants but not over width.
* Final architecture: route and stop embeddings (32d each, index 0 reserved for unseen values) concatenated with numeric schedule features, then a 2-layer MLP (256 → 128) with batch norm, ReLU, dropout 0.2, single logit output. 95,329 parameters. This is the checkpoint served by the API (`models/latenet.pt`).
* High-cardinality features: route/stop IDs are learned embeddings, not one-hot; unknown values map to index 0.

## 4. Final Evaluation (held-out test set)
* Validation (from MLflow, `latenet_final`): AUC-ROC 0.7638, PR-AUC 0.7530, val loss 0.5848.
* Test set (served checkpoint `models/latenet.pt`, 95,329 params, evaluated with `evaluate_test.py`): 1,172,789 rows, late-rate 0.4332, **AUC-ROC 0.7349, PR-AUC 0.6721**. Test AUC sits below validation (0.7638) — schedule-only features generalize a bit worse to the held-out period than to validation, which is the honest ceiling of static schedule features without real-time signals.

## 5. Threshold Recommendation
* Chosen operating threshold: 0.42 (`PULSE_THRESHOLD` default in the API). False "reliable" notifications erode rider trust more than false alarms, so the operating point sits below 0.50 to favor recall on late buses.
* Threshold trade-offs on the test set (1,172,789 rows):

  | Threshold | Accuracy | Precision | Recall | Flagged late | TN | FP | FN | TP |
  |---|---|---|---|---|---|---|---|---|
  | 0.38 | 0.6449 | 0.5644 | 0.7894 | 60.6% | 355,186 | 309,517 | 106,982 | 401,104 |
  | **0.42** | **0.6608** | **0.5868** | **0.7332** | **54.1%** | **402,384** | **262,319** | **135,544** | **372,542** |
  | 0.50 | 0.6785 | 0.6358 | 0.6037 | 41.1% | 488,976 | 175,727 | 201,373 | 306,713 |

  At 0.42 the model catches 73.3% of actually-late buses while flagging 54.1% of trips; dropping to 0.38 buys recall (78.9%) at the cost of flagging 60.6% of everything, and 0.50 trades recall down to 60.4% for precision. 0.42 is the balance point for rider-facing alerts.

## 6. Reproducibility
* Training git commit: `6c41c2c8ca04ca85d43368409573a398124f7e80` (LateNet runs); baselines `5192f8213a1ec7d2f3a8de4777fda29f64a45a47`.
* MLflow run IDs and full parameters: `mlflow_runs.csv`. Final run: `d3a8218d40654ffb861d7504a12f8b9c`, config `configs/final.yaml`.
* Exact reproduction command: `dvc pull && python src/train.py --config configs/final.yaml`
* Measured serving latency: 13.85 ms median round-trip, p95 15.05 ms (container, T420).

## 7. Limitations & Next Steps
* Limitations: static schedules only — no real-time GPS or weather. Validation AUC 0.764 is the ceiling of schedule-only features.
* Next steps: real-time headway variance and weather signals.
