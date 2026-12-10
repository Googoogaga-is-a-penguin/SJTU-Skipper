from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image, UnidentifiedImageError

from plugins.vlm.fusion import fuse_frames
from plugins.vlm.plugin import VideoFrame
from plugins.vlm.prompts import (
    collapse_repetitions,
    is_trivial_board_text,
)

JPEG_QUALITY = 95
WIDTH = 640
HEIGHT = 360


def _synthetic_frame(lines: bool = True, black: bool = False) -> np.ndarray:
    if black:
        return np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
    arr = np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
    if lines:
        arr[100, 50:200] = 220
        arr[200, 100:300] = 200
        for i in range(50):
            y = 150 + i
            x = 400 + i
            if y < HEIGHT and x < WIDTH:
                arr[y, x] = 255
    return arr


def _to_jpeg(arr: np.ndarray) -> bytes:
    img = Image.fromarray(arr)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=JPEG_QUALITY)
    return buf.getvalue()


def _make_video_frame(data: bytes, start: float, end: float) -> VideoFrame:
    return VideoFrame(data=data, timestamp=start)


def _make_frames(n: int) -> list[VideoFrame]:
    jpeg = _to_jpeg(_synthetic_frame())
    return [_make_video_frame(jpeg, float(i), float(i + 1)) for i in range(n)]


class TestFusion:
    @pytest.mark.parametrize("count", [0, 1, 2])
    def test_requires_three_frames(self, count):
        with pytest.raises(ValueError):
            fuse_frames(_make_frames(count))

    def test_crop_reduces_size(self):
        cropped = fuse_frames(_make_frames(3), crop=(0.2, 0.2, 0.8, 0.8), align=False)
        assert cropped.shape == (216, 384)

    def test_max_width_resizes(self):
        result = fuse_frames(_make_frames(3), max_width=320, align=False)
        assert result.shape == (180, 320)

    def test_max_width_zero_keeps_original(self):
        result = fuse_frames(_make_frames(3), max_width=0, align=False)
        assert result.shape == (HEIGHT, WIDTH)

    def test_black_frames_yield_dark_output(self):
        arr = _synthetic_frame(lines=False, black=True)
        jpeg = _to_jpeg(arr)
        frames = [_make_video_frame(jpeg, float(i), float(i + 1)) for i in range(3)]
        result = fuse_frames(frames, align=False)
        assert result.max() < 30

    def test_corrupt_frame_raises(self):
        """Corrupt JPEGs must surface an error, not fall back silently."""
        good_arr = _synthetic_frame()
        good_jpeg = _to_jpeg(good_arr)
        frames = [
            _make_video_frame(good_jpeg, 0.0, 1.0),
            _make_video_frame(good_jpeg, 1.0, 2.0),
            _make_video_frame(b"not-a-jpeg", 2.0, 3.0),
        ]
        with pytest.raises(UnidentifiedImageError):
            fuse_frames(frames)


class TestPrompts:
    def test_collapse_repeated_display_math(self):
        block = "$$\nT_m = \tilde{Q}_m^T A \tilde{Q}_m\n$$"
        text = "**02:28-02:46**\n\n" + "\n\n".join([block] * 8)
        out = collapse_repetitions(text)
        assert out == "**02:28-02:46**\n\n" + block

    def test_collapse_repeated_formula_group(self):
        group = "$$\nA = B\n$$\n\n$$\nB = C\n$$"
        text = "\n\n".join([group] * 5)
        out = collapse_repetitions(text)
        assert out == group

    def test_collapse_keeps_non_repeated_content(self):
        text = "$$\nA = B\n$$\n\n$$\nC = D\n$$\n\n$$\nA = B\n$$"
        assert collapse_repetitions(text) == text


class TestTrivialBoardText:
    def test_blank_marker_nontrivial(self):
        # It is handled separately (== comparison); is_trivial_board_text
        # is for hallucinated placeholder-only outputs.
        assert not is_trivial_board_text("【黑板暂无板书】")

    def test_single_placeholder_is_trivial(self):
        assert is_trivial_board_text("![手绘示意图：复平面上的积分路径与区域]()")

    def test_multiple_placeholders_are_trivial(self):
        assert is_trivial_board_text("![图1]()\n![图2]()\n![区域示意图]()")

    def test_placeholder_with_surrounding_whitespace(self):
        assert is_trivial_board_text("\n  ![示意图]()\n\n")

    def test_text_with_placeholder_nontrivial(self):
        assert not is_trivial_board_text(
            "定理 1：设 $f$ 在 $D$ 上全纯。\n![区域示意图]()"
        )

    def test_latex_with_placeholder_nontrivial(self):
        assert not is_trivial_board_text(
            "$$\n\\int_{\\gamma} f(z) dz = 0\n$$\n\n![积分路径]()"
        )

    def test_plain_text_is_not_trivial(self):
        assert not is_trivial_board_text("设 $x \\in X$ 为拓扑空间中的点。")

    def test_empty_string_is_trivial(self):
        assert is_trivial_board_text("")
        assert is_trivial_board_text("   \n  ")


@pytest.mark.parametrize(
    "response,expected",
    [
        ({"content": "A theorem", "finish_reason": "stop"}, "A theorem"),
        ({"content": "【黑板暂无板书】", "finish_reason": "stop"}, ""),
        ({"content": "Truncated", "finish_reason": "length"}, None),
        ({"error": "Provider failed"}, None),
    ],
)
def test_recognition_publishes_only_complete_nonblank_output(
    tmp_path, response, expected
):
    from core.scheduler import GroupChannel, StepContext, StepWorkspace
    from core.scheduler.models import CancellationEvent
    from plugins.vlm.board import BoardStore
    from plugins.vlm.plugin import VlmPlugin
    from tests.support import FakeLLM, FakeSettings, plugin_context

    llm = FakeLLM([response])
    plugin = VlmPlugin()
    plugin.setup(
        plugin_context(
            tmp_path,
            "vlm",
            services={"settings": FakeSettings({"vlm.fusion": False}), "llm": llm},
            llm=llm,
        )
    )
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "vlm-0000") as workspace:
            ctx = StepContext(
                "lecture",
                "prepare",
                "vlm-0000",
                "vlm-0000",
                workspace,
                GroupChannel(),
                CancellationEvent(),
            )
            frames = [VideoFrame(_to_jpeg(_synthetic_frame()), 0)]
            if expected is None:
                with pytest.raises(RuntimeError):
                    plugin._recognize(ctx, 0, 1, frames, BoardStore())
            else:
                result = plugin._recognize(ctx, 0, 1, frames, BoardStore())
                assert [row["text"] for row in result] == (
                    [expected] if expected else []
                )
                if result:
                    assert workspace.path(result[0]["image_path"]).is_file()
        assert plugin._requests == set()
    finally:
        plugin.teardown()
