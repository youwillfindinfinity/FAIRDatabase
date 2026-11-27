"""Functions for applying local differential privacy noise to data columns."""

import math
import numpy as np


def add_randomized_response(value, categories, epsilon):
    """
    Apply randomized response satisfying ε-Local Differential Privacy.

    Retention probability: p = e^ε / (e^ε + k - 1), where k = len(categories).
    When randomising, the replacement is drawn uniformly from the remaining
    k-1 categories (excluding the original value) so that the empirical
    retention rate equals p exactly.
    """
    k = len(categories)
    p = math.exp(epsilon) / (math.exp(epsilon) + k - 1)
    if np.random.random() < p:
        return value
    others = [c for c in categories if c != value]
    return np.random.choice(others) if others else value


def add_laplace_noise(column, sensitivity, epsilon):
    """
    Add Laplace noise to a numerical column (ε-differential privacy).

    :raises ValueError: if epsilon <= 0.
    """
    if epsilon <= 0:
        raise ValueError(f"epsilon must be positive, got {epsilon}")
    scale = sensitivity / epsilon
    noise = np.random.laplace(loc=0, scale=scale, size=column.shape)
    return column + noise


def add_noise_to_df(df, categorical_columns, numerical_columns, epsilon, bounds=None):
    """
    Add noise to a DataFrame based on local differential privacy.

    Numerical columns receive Laplace noise; categorical columns receive
    randomized response. Both mechanisms use the provided epsilon value, for EACH column: the total privacy
    loss of a record is epsilon times the number of columns (basic composition; Dwork and Roth 2014, Corollary 3.15).

    ``bounds`` maps a numerical column to PUBLIC ``(low, high)`` bounds: the values are clipped to them and the
    sensitivity is ``high - low``, which does not depend on the data, so the guarantee holds. Without bounds for a
    column the sensitivity is taken from the data itself (``max - min``), the behaviour this function always had; that
    range is not public, so the result is NOT differentially private in the formal sense. The dataset page
    (``/gdpr/<id>/noise``) always uses public bounds.
    """
    noisy_df = df.copy()
    bounds = bounds or {}

    for column in numerical_columns:
        if column in bounds:
            low, high = bounds[column]
            values = df[column].clip(lower=low, upper=high)
            noisy_df[column] = add_laplace_noise(values, high - low, epsilon)
            continue
        sensitivity = df[column].max() - df[column].min()
        noisy_df[column] = add_laplace_noise(df[column], sensitivity, epsilon)

    for column in categorical_columns:
        categories = df[column].unique().tolist()
        noisy_df[column] = df[column].apply(
            lambda x: add_randomized_response(x, categories, epsilon)
        )

    return noisy_df


def validate_column_selection(columns, categorical_cols, numerical_cols):
    """
    Validate that the selected categorical and numerical columns are correct.

    Returns True if selection is valid: all selected columns exist in the
    dataset and no column appears in both lists.
    """
    selected_cols = categorical_cols + numerical_cols
    return set(selected_cols).issubset(set(columns)) and (
        len(set(categorical_cols).intersection(numerical_cols)) == 0
    )


def clip_gradients(weights: np.ndarray, clip_norm: float) -> np.ndarray:
    """
    Clip weight/gradient vector to L2 norm (sensitivity bounding for DP).

    Required before adding Gaussian noise — without clipping, sensitivity is
    unbounded and the DP guarantee is mathematically invalid.
    """
    norm = np.linalg.norm(weights)
    if norm == 0.0:
        return weights
    return weights * min(1.0, clip_norm / norm)


def add_gaussian_noise_dp(
    weights: np.ndarray, noise_mult: float, clip_norm: float
) -> np.ndarray:
    """
    Add calibrated Gaussian noise for (ε,δ)-DP after clipping.

    σ = noise_mult * clip_norm, where noise_mult is pre-computed by the RDP
    accountant (see kernel.privacy / kernel.rdp_accountant) to satisfy the
    ε,δ budget across all FL rounds.
    """
    sigma = noise_mult * clip_norm
    return weights + np.random.normal(0.0, sigma, size=weights.shape)
