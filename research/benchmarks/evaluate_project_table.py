"""
Project Table Benchmark Runner
MULTI-AGENT SUPPLY CHAIN ORCHESTRATOR
Evaluates the exact models from the research table:
1. Seasonal Naive (Baseline)
2. SARIMAX (Statistical)
3. LSTM (From scratch)
4. TFT (From scratch)
5. PatchTST (From scratch)
6. N-HiTS (From scratch)
"""

import os
import sys
import json
import numpy as np
import pandas as pd
import torch

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
from research.data.dataset_loaders import DatasetLoader, TemporalSplitter
from research.models.baseline_models import SeasonalNaiveForecaster, SARIMAXForecaster, LSTMForecaster
from research.models.deep_scratch_models import TFTForecaster, PatchTSTForecaster, NHiTSForecaster
from research.benchmarks.evaluate_forecasting import calculate_metrics

def run_project_table_benchmark():
    torch.manual_seed(42)
    np.random.seed(42)

    df = DatasetLoader.load_ghana_tema_dataset()
    splitter = TemporalSplitter(forecast_horizons=[1, 3, 7, 14], purge_window=7)
    splits = splitter.generate_splits(df, target_col='demand_units', n_splits=4)

    target_models = [
        ("Seasonal Naive", "Baseline", lambda: SeasonalNaiveForecaster(season_length=7)),
        ("SARIMAX", "Statistical", lambda: SARIMAXForecaster(order=(1,1,1), seasonal_order=(1,0,1,7))),
        ("LSTM", "From scratch", lambda: LSTMForecaster(seq_len=14, epochs=20)),
        ("TFT", "From scratch", lambda: TFTForecaster(seq_len=14, epochs=25)),
        ("PatchTST", "From scratch", lambda: PatchTSTForecaster(seq_len=16, epochs=25)),
        ("N-HiTS", "From scratch", lambda: NHiTSForecaster(seq_len=16, epochs=25))
    ]

    h1_results = []
    multi_horizon_results = []

    for name, setup, constructor in target_models:
        print(f"Running benchmark for {name} ({setup})...")
        h1_metrics = []
        all_h_metrics = []

        for fold in splits:
            train_y = fold['train']['demand_units'].values
            model = constructor()
            model.fit(train_y)

            # H=1 evaluation
            test_y_h1 = fold['tests'][1]['demand_units'].values
            pred_h1 = model.predict(1)
            h1_metrics.append(calculate_metrics(test_y_h1, pred_h1))

            # Multi-horizon evaluation
            for h in [1, 3, 7, 14]:
                test_y_h = fold['tests'][h]['demand_units'].values
                pred_h = model.predict(h)
                all_h_metrics.append(calculate_metrics(test_y_h, pred_h))

        # Average for H=1
        h1_results.append({
            "Model": name,
            "Training setup": setup,
            "MAE": round(float(np.mean([m['MAE'] for m in h1_metrics])), 3),
            "RMSE": round(float(np.mean([m['RMSE'] for m in h1_metrics])), 3),
            "sMAPE": f"{float(np.mean([m['sMAPE'] for m in h1_metrics])):.2f}%"
        })

        # Average for Multi-Horizon
        multi_horizon_results.append({
            "Model": name,
            "Training setup": setup,
            "MAE": round(float(np.mean([m['MAE'] for m in all_h_metrics])), 3),
            "RMSE": round(float(np.mean([m['RMSE'] for m in all_h_metrics])), 3),
            "sMAPE": f"{float(np.mean([m['sMAPE'] for m in all_h_metrics])):.2f}%"
        })

    results_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'results')
    os.makedirs(results_dir, exist_ok=True)

    with open(os.path.join(results_dir, 'project_table_h1.json'), 'w') as f:
        json.dump(h1_results, f, indent=2)

    with open(os.path.join(results_dir, 'project_table_multi_horizon.json'), 'w') as f:
        json.dump(multi_horizon_results, f, indent=2)

    return h1_results, multi_horizon_results

if __name__ == '__main__':
    h1_res, multi_res = run_project_table_benchmark()
    print("\n--- Horizon H=1 Table ---")
    print(pd.DataFrame(h1_res).to_string(index=False))
    print("\n--- Multi-Horizon Average Table ---")
    print(pd.DataFrame(multi_res).to_string(index=False))

