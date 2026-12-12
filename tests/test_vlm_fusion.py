from types import SimpleNamespace

import numpy as np
import pytest

from plugins.vlm import fusion


def _dense_fusion(board, persistence):
    board = board.astype(np.float32)
    bg = np.percentile(board, 30, axis=0).astype(np.float32)
    diff = np.pad(np.abs(np.diff(board, axis=0)), ((1, 0), (0, 0), (0, 0)), mode="edge")
    padded = np.pad(diff, ((2, 2), (0, 0), (0, 0)), mode="edge")
    activity = sum(padded[i : i + len(board)] for i in range(5)) / 5.0
    gy = np.pad(np.abs(np.diff(board, axis=1)), ((0, 0), (1, 0), (0, 0)))
    gx = np.pad(np.abs(np.diff(board, axis=2)), ((0, 0), (0, 0), (1, 0)))
    chalk = (board - bg > 22.0) & (gx + gy > 14.0) & (activity < 12.0)
    counts = np.sum(chalk, axis=0)
    valid = (
        (counts >= persistence) | np.all(chalk[:3], axis=0) | np.all(chalk[-3:], axis=0)
    )
    selected = valid & (counts > 0)
    values = board[:, selected].copy()
    values[~chalk[:, selected]] = np.nan
    bg[selected] = np.maximum(bg[selected], np.nanmedian(values, axis=0))
    return bg.astype(np.uint8), fusion.extract_chalk_grid_features(
        valid, is_binary_mask=True
    )


@pytest.mark.parametrize(
    "count,persistence", [(3, 5), (4, 0), (5, 3), (8, 5), (12, 5), (17, 5)]
)
def test_tiled_fusion_matches_dense(count, persistence):
    rng = np.random.default_rng(73)
    height, width = 67, 701
    base = rng.integers(30, 85, size=(height, width), dtype=np.uint8)
    board = np.repeat(base[None], count, axis=0)
    board += rng.integers(0, 3, size=board.shape, dtype=np.uint8)
    board[: count // 2, ::2, 1::3] += 40
    board[-3:, 1::2, 2::3] += 40
    board[1:-1, ::3, ::5] += 40
    frames = [SimpleNamespace(data=frame) for frame in board]
    actual, features = fusion.fuse_frames_with_features(
        frames, align=False, min_persistence=persistence
    )
    expected, expected_features = _dense_fusion(board, persistence)
    np.testing.assert_array_equal(actual, expected)
    np.testing.assert_array_equal(features, expected_features)


@pytest.mark.parametrize("dtype", [np.uint8, np.float32])
@pytest.mark.parametrize("estimate_width", [640, 31])
def test_alignment_preserves_shifted_frames(dtype, estimate_width):
    rng = np.random.default_rng(91)
    base = rng.integers(0, 256, size=(80, 96), dtype=np.uint8).astype(dtype)
    shifts = [(-4, 8), (0, 0), (8, -4)]
    board = np.stack([np.roll(base, shift, (0, 1)) for shift in shifts])
    result = fusion._fft_align(board, estimate_width=estimate_width)
    np.testing.assert_array_equal(result, np.broadcast_to(base, board.shape))
    np.testing.assert_array_equal(board[0], np.roll(base, shifts[0], (0, 1)))
    assert result.dtype == dtype
