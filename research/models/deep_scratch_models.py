"""
Deep Learning Architectures Trained From Scratch for Clinical Demand Forecasting
MULTI-AGENT SUPPLY CHAIN ORCHESTRATOR

Implements:
1. Temporal Fusion Transformer (TFT) - Gated Residual Networks, Temporal LSTM, and Self-Attention
2. PatchTST - Patch-based Transformer with Reversible Instance Normalization (RevIN)
3. N-HiTS - Neural Hierarchical Interpolation for Time Series with Multi-Rate Sampling
"""

import numpy as np
import torch
import torch.nn as nn
from typing import Optional

# =====================================================================
# 1. TEMPORAL FUSION TRANSFORMER (TFT)
# =====================================================================

class GatedResidualNetwork(nn.Module):
    """Gated Residual Network (GRN) with ELU, GLU gating and LayerNorm."""
    def __init__(self, input_dim: int, hidden_dim: int, output_dim: int, dropout: float = 0.1):
        super().__init__()
        self.fc1 = nn.Linear(input_dim, hidden_dim)
        self.elu = nn.ELU()
        self.fc2 = nn.Linear(hidden_dim, output_dim)
        self.glu_fc = nn.Linear(output_dim, output_dim * 2)
        self.skip = nn.Linear(input_dim, output_dim) if input_dim != output_dim else nn.Identity()
        self.ln = nn.LayerNorm(output_dim)
        self.dropout = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.elu(self.fc1(x))
        h = self.fc2(self.dropout(h))
        gates = self.glu_fc(h)
        val, gate = gates.chunk(2, dim=-1)
        gated = val * torch.sigmoid(gate)
        return self.ln(self.skip(x) + self.dropout(gated))


class TFTModule(nn.Module):
    def __init__(self, hidden_dim: int = 32, num_heads: int = 2, dropout: float = 0.1):
        super().__init__()
        self.embed = nn.Linear(1, hidden_dim)
        self.lstm = nn.LSTM(hidden_dim, hidden_dim, batch_first=True)
        self.grn_lstm = GatedResidualNetwork(hidden_dim, hidden_dim, hidden_dim, dropout=dropout)
        self.self_attn = nn.MultiheadAttention(hidden_dim, num_heads=num_heads, batch_first=True, dropout=dropout)
        self.grn_attn = GatedResidualNetwork(hidden_dim, hidden_dim, hidden_dim, dropout=dropout)
        self.head = nn.Linear(hidden_dim, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: [B, seq_len, 1]
        emb = self.embed(x)
        h, _ = self.lstm(emb)
        h = self.grn_lstm(h + emb)
        attn, _ = self.self_attn(h, h, h)
        attn = self.grn_attn(attn + h)
        return self.head(attn[:, -1, :])


class TFTForecaster:
    """Temporal Fusion Transformer trained from scratch."""
    def __init__(self, seq_len: int = 14, hidden_dim: int = 32, epochs: int = 30, lr: float = 0.005):
        self.seq_len = seq_len
        self.hidden_dim = hidden_dim
        self.epochs = epochs
        self.lr = lr
        self.model = None

    def _create_sequences(self, data: np.ndarray):
        X, y = [], []
        for i in range(len(data) - self.seq_len):
            X.append(data[i:i + self.seq_len])
            y.append(data[i + self.seq_len])
        return np.array(X), np.array(y)

    def fit(self, y: np.ndarray):
        self.scale_mean = np.mean(y)
        self.scale_std = np.std(y) + 1e-6
        norm_y = (y - self.scale_mean) / self.scale_std
        X, target = self._create_sequences(norm_y)
        if len(X) == 0:
            return self

        X_t = torch.tensor(X, dtype=torch.float32).unsqueeze(-1)
        y_t = torch.tensor(target, dtype=torch.float32).unsqueeze(-1)

        self.model = TFTModule(hidden_dim=self.hidden_dim)
        optimizer = torch.optim.Adam(self.model.parameters(), lr=self.lr)
        criterion = nn.MSELoss()

        self.model.train()
        for _ in range(self.epochs):
            optimizer.zero_grad()
            out = self.model(X_t)
            loss = criterion(out, y_t)
            loss.backward()
            optimizer.step()

        self.last_seq = norm_y[-self.seq_len:]
        return self

    def predict(self, horizon: int) -> np.ndarray:
        if self.model is None:
            return np.full(horizon, self.scale_mean)
        self.model.eval()
        preds = []
        curr = list(self.last_seq)
        with torch.no_grad():
            for _ in range(horizon):
                inp = torch.tensor(curr[-self.seq_len:], dtype=torch.float32).view(1, self.seq_len, 1)
                p = self.model(inp).item()
                preds.append(p)
                curr.append(p)
        scaled = np.array(preds) * self.scale_std + self.scale_mean
        return np.maximum(0, scaled)


# =====================================================================
# 2. PATCH TIME SERIES TRANSFORMER (PatchTST)
# =====================================================================

class PatchTSTModule(nn.Module):
    def __init__(self, patch_len: int = 4, stride: int = 2, num_patches: int = 7, d_model: int = 32, dropout: float = 0.1):
        super().__init__()
        self.patch_len = patch_len
        self.stride = stride
        self.patch_embed = nn.Linear(patch_len, d_model)
        self.pos_embed = nn.Parameter(torch.randn(1, num_patches, d_model) * 0.02)
        layer = nn.TransformerEncoderLayer(
            d_model=d_model, nhead=2, dim_feedforward=d_model * 2,
            batch_first=True, activation='gelu', dropout=dropout
        )
        self.transformer = nn.TransformerEncoder(layer, num_layers=2)
        self.head = nn.Linear(num_patches * d_model, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        seq = x.squeeze(-1)
        mean = seq.mean(dim=-1, keepdim=True)
        std = seq.std(dim=-1, keepdim=True) + 1e-6
        norm_x = (seq - mean) / std

        patches = norm_x.unfold(dimension=-1, size=self.patch_len, step=self.stride)
        emb = self.patch_embed(patches) + self.pos_embed
        out = self.transformer(emb).reshape(x.size(0), -1)
        pred = self.head(out)
        return pred * std + mean


class PatchTSTForecaster:
    """PatchTST trained from scratch with RevIN and patch embeddings."""
    def __init__(self, seq_len: int = 16, patch_len: int = 4, stride: int = 2, d_model: int = 32, epochs: int = 30, lr: float = 0.003):
        self.seq_len = seq_len
        self.patch_len = patch_len
        self.stride = stride
        self.d_model = d_model
        self.epochs = epochs
        self.lr = lr
        self.num_patches = (seq_len - patch_len) // stride + 1
        self.model = None

    def _create_sequences(self, data: np.ndarray):
        X, y = [], []
        for i in range(len(data) - self.seq_len):
            X.append(data[i:i + self.seq_len])
            y.append(data[i + self.seq_len])
        return np.array(X), np.array(y)

    def fit(self, y: np.ndarray):
        self.scale_mean = np.mean(y)
        self.scale_std = np.std(y) + 1e-6
        norm_y = (y - self.scale_mean) / self.scale_std
        X, target = self._create_sequences(norm_y)
        if len(X) == 0:
            return self

        X_t = torch.tensor(X, dtype=torch.float32).unsqueeze(-1)
        y_t = torch.tensor(target, dtype=torch.float32).unsqueeze(-1)

        self.model = PatchTSTModule(
            patch_len=self.patch_len,
            stride=self.stride,
            num_patches=self.num_patches,
            d_model=self.d_model
        )
        optimizer = torch.optim.Adam(self.model.parameters(), lr=self.lr)
        criterion = nn.MSELoss()

        self.model.train()
        for _ in range(self.epochs):
            optimizer.zero_grad()
            out = self.model(X_t)
            loss = criterion(out, y_t)
            loss.backward()
            optimizer.step()

        self.last_seq = norm_y[-self.seq_len:]
        return self

    def predict(self, horizon: int) -> np.ndarray:
        if self.model is None:
            return np.full(horizon, self.scale_mean)
        self.model.eval()
        preds = []
        curr = list(self.last_seq)
        with torch.no_grad():
            for _ in range(horizon):
                inp = torch.tensor(curr[-self.seq_len:], dtype=torch.float32).view(1, self.seq_len, 1)
                p = self.model(inp).item()
                preds.append(p)
                curr.append(p)
        scaled = np.array(preds) * self.scale_std + self.scale_mean
        return np.maximum(0, scaled)


# =====================================================================
# 3. NEURAL HIERARCHICAL INTERPOLATION (N-HiTS)
# =====================================================================

class NHiTSBlock(nn.Module):
    def __init__(self, seq_len: int, kernel: int, hidden_dim: int):
        super().__init__()
        self.pool = nn.AvgPool1d(kernel_size=kernel, stride=kernel) if kernel > 1 else nn.Identity()
        pdim = seq_len // kernel if kernel > 1 else seq_len
        self.mlp = nn.Sequential(
            nn.Linear(pdim, hidden_dim),
            nn.GELU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.GELU()
        )
        self.backcast_fc = nn.Linear(hidden_dim, seq_len)
        self.forecast_fc = nn.Linear(hidden_dim, 1)

    def forward(self, x: torch.Tensor):
        p = self.pool(x).squeeze(1)
        feat = self.mlp(p)
        return self.backcast_fc(feat).unsqueeze(1), self.forecast_fc(feat)


class NHiTSModule(nn.Module):
    def __init__(self, seq_len: int = 16, hidden_dim: int = 64):
        super().__init__()
        self.b1 = NHiTSBlock(seq_len, kernel=4, hidden_dim=hidden_dim)
        self.b2 = NHiTSBlock(seq_len, kernel=2, hidden_dim=hidden_dim)
        self.b3 = NHiTSBlock(seq_len, kernel=1, hidden_dim=hidden_dim)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        seq = x.squeeze(-1)
        mean = seq.mean(dim=-1, keepdim=True)
        std = seq.std(dim=-1, keepdim=True) + 1e-6
        nx = ((seq - mean) / std).unsqueeze(1)
        res = nx
        f_total = 0
        for block in [self.b1, self.b2, self.b3]:
            back, f = block(res)
            res = res - back
            f_total = f_total + f
        return f_total * std + mean


class NHiTSForecaster:
    """N-HiTS multi-rate hierarchical interpolation trained from scratch."""
    def __init__(self, seq_len: int = 16, hidden_dim: int = 64, epochs: int = 30, lr: float = 0.003):
        self.seq_len = seq_len
        self.hidden_dim = hidden_dim
        self.epochs = epochs
        self.lr = lr
        self.model = None

    def _create_sequences(self, data: np.ndarray):
        X, y = [], []
        for i in range(len(data) - self.seq_len):
            X.append(data[i:i + self.seq_len])
            y.append(data[i + self.seq_len])
        return np.array(X), np.array(y)

    def fit(self, y: np.ndarray):
        self.scale_mean = np.mean(y)
        self.scale_std = np.std(y) + 1e-6
        norm_y = (y - self.scale_mean) / self.scale_std
        X, target = self._create_sequences(norm_y)
        if len(X) == 0:
            return self

        X_t = torch.tensor(X, dtype=torch.float32).unsqueeze(-1)
        y_t = torch.tensor(target, dtype=torch.float32).unsqueeze(-1)

        self.model = NHiTSModule(seq_len=self.seq_len, hidden_dim=self.hidden_dim)
        optimizer = torch.optim.Adam(self.model.parameters(), lr=self.lr)
        criterion = nn.MSELoss()

        self.model.train()
        for _ in range(self.epochs):
            optimizer.zero_grad()
            out = self.model(X_t)
            loss = criterion(out, y_t)
            loss.backward()
            optimizer.step()

        self.last_seq = norm_y[-self.seq_len:]
        return self

    def predict(self, horizon: int) -> np.ndarray:
        if self.model is None:
            return np.full(horizon, self.scale_mean)
        self.model.eval()
        preds = []
        curr = list(self.last_seq)
        with torch.no_grad():
            for _ in range(horizon):
                inp = torch.tensor(curr[-self.seq_len:], dtype=torch.float32).view(1, self.seq_len, 1)
                p = self.model(inp).item()
                preds.append(p)
                curr.append(p)
        scaled = np.array(preds) * self.scale_std + self.scale_mean
        return np.maximum(0, scaled)

