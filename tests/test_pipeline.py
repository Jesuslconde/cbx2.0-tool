"""Unit tests for the ported Chika panel pipeline.

These mirror the cases in chika/shared/src/commonTest (PanelOrderingTest,
PanelGapFillerTest, PanelPlannerTest, PanelPipelineTest) so the standalone tool
cannot silently drift from the app's behaviour.
"""

from __future__ import annotations

import json
import unittest
from argparse import Namespace
from pathlib import Path

from cbx2_tool import (
    Panel,
    PanelGapFiller,
    PanelOrdering,
    PanelPipeline,
    PanelPlanner,
    PlannerConfig,
    _page_document,
    cbxy_entry_name,
    is_image_entry,
    is_metadata_entry,
    output_path_for,
)


class PanelOrderingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.top_left = Panel(0.0, 0.0, 0.45, 0.4)
        self.top_right = Panel(0.55, 0.0, 1.0, 0.4)
        self.bottom_left = Panel(0.0, 0.5, 0.45, 1.0)
        self.bottom_right = Panel(0.55, 0.5, 1.0, 1.0)

    def test_rows_top_down_then_left_to_right(self) -> None:
        shuffled = [
            self.bottom_right,
            self.top_right,
            self.bottom_left,
            self.top_left,
        ]
        self.assertEqual(
            [self.top_left, self.top_right, self.bottom_left, self.bottom_right],
            PanelOrdering.order(shuffled),
        )

    def test_right_to_left_reverses_within_rows_only(self) -> None:
        shuffled = [
            self.bottom_right,
            self.top_right,
            self.bottom_left,
            self.top_left,
        ]
        self.assertEqual(
            [self.top_right, self.top_left, self.bottom_right, self.bottom_left],
            PanelOrdering.order(shuffled, right_to_left=True),
        )

    def test_slightly_misaligned_panels_share_a_row(self) -> None:
        left = Panel(0.0, 0.10, 0.45, 0.45)
        right = Panel(0.55, 0.05, 1.0, 0.40)
        self.assertEqual(
            [left, right], PanelOrdering.order([right, left])
        )

    def test_barely_overlapping_panels_form_separate_rows(self) -> None:
        upper = Panel(0.5, 0.0, 1.0, 0.32)
        lower = Panel(0.0, 0.3, 0.45, 0.7)
        self.assertEqual(
            [upper, lower], PanelOrdering.order([lower, upper])
        )

    def test_staggered_bottom_row_under_overlapping_panel(self) -> None:
        huge = Panel(0.0, 0.01, 1.0, 0.84)
        bottom_right_higher = Panel(0.48, 0.77, 0.89, 0.98)
        bottom_left_lower = Panel(0.0, 0.84, 0.48, 1.0)
        self.assertEqual(
            [huge, bottom_left_lower, bottom_right_higher],
            PanelOrdering.order([bottom_right_higher, huge, bottom_left_lower]),
        )

    def test_empty_and_single_pass_through(self) -> None:
        self.assertEqual([], PanelOrdering.order([]))
        self.assertEqual([self.top_left], PanelOrdering.order([self.top_left]))


class PanelGapFillerTest(unittest.TestCase):
    def test_empty_input_is_unchanged(self) -> None:
        self.assertEqual([], PanelGapFiller.fill([]))

    def test_big_leftover_becomes_a_panel(self) -> None:
        top = Panel(0.0, 0.0, 1.0, 0.40)
        result = PanelGapFiller.fill([top])
        self.assertEqual(2, len(result))
        gap = result[-1]
        self.assertGreaterEqual(gap.top, 0.35)
        self.assertLessEqual(gap.top, 0.45)
        self.assertGreaterEqual(gap.bottom, 0.95)
        self.assertGreaterEqual(gap.width, 0.95)

    def test_missed_panel_surrounded_by_margins(self) -> None:
        detected_top = Panel(0.04, 0.04, 0.96, 0.46)
        result = PanelGapFiller.fill([detected_top])
        self.assertEqual(2, len(result))
        gap = result[-1]
        self.assertGreaterEqual(gap.top, 0.40)
        self.assertLessEqual(gap.top, 0.55)
        self.assertGreaterEqual(gap.bottom, 0.95)
        self.assertGreaterEqual(gap.width, 0.90)

    def test_small_leftover_below_threshold_is_ignored(self) -> None:
        panel = Panel(0.0, 0.0, 1.0, 0.97)
        self.assertEqual(1, len(PanelGapFiller.fill([panel])))

    def test_thin_margin_frame_is_ignored(self) -> None:
        panel = Panel(0.04, 0.04, 0.96, 0.96)
        self.assertEqual(1, len(PanelGapFiller.fill([panel])))


class PanelPlannerTest(unittest.TestCase):
    page_w = 1000
    page_h = 1500

    def plan(
        self,
        panels,
        bubbles=None,
        right_to_left=False,
        page_w=None,
        page_h=None,
    ):
        return PanelPlanner.plan(
            panels,
            bubbles or [],
            page_w or self.page_w,
            page_h or self.page_h,
            right_to_left,
            PlannerConfig(),
        )

    def test_empty_input_passes_through(self) -> None:
        self.assertEqual([], self.plan([]))

    def test_normal_panels_are_left_as_is(self) -> None:
        a = Panel(0.0, 0.0, 0.5, 0.4)
        b = Panel(0.5, 0.0, 1.0, 0.4)
        self.assertEqual([a, b], self.plan([a, b]))

    def test_adjacent_small_panels_merge(self) -> None:
        p1 = Panel(0.00, 0.0, 0.15, 0.2)
        p2 = Panel(0.17, 0.0, 0.32, 0.2)
        p3 = Panel(0.34, 0.0, 0.49, 0.2)
        result = self.plan([p1, p2, p3])
        self.assertEqual(1, len(result))
        self.assertEqual(Panel(0.00, 0.0, 0.49, 0.2), result[0])

    def test_merge_stops_at_max_merge_count(self) -> None:
        panels = [
            Panel(i * 0.12, 0.0, i * 0.12 + 0.10, 0.2) for i in range(4)
        ]
        result = self.plan(panels)
        self.assertEqual(2, len(result))
        self.assertEqual(panels[0].left, result[0].left)
        self.assertEqual(panels[2].right, result[0].right)
        self.assertEqual(panels[3], result[1])

    def test_distant_small_panels_do_not_merge(self) -> None:
        p1 = Panel(0.0, 0.0, 0.15, 0.2)
        p2 = Panel(0.5, 0.0, 0.65, 0.2)
        self.assertEqual([p1, p2], self.plan([p1, p2]))

    def test_big_wide_panel_is_divided(self) -> None:
        wide = Panel(0.0, 0.0, 0.95, 0.4)
        result = self.plan([wide])
        self.assertEqual(2, len(result))
        first, second = result
        self.assertEqual(wide.left, first.left)
        self.assertEqual(wide.right, second.right)
        self.assertEqual(first.right, second.left)
        self.assertEqual(wide.top, first.top)
        self.assertEqual(wide.bottom, first.bottom)

    def test_right_to_left_division_emits_right_first(self) -> None:
        wide = Panel(0.0, 0.0, 0.95, 0.4)
        result = self.plan([wide], right_to_left=True)
        self.assertEqual(2, len(result))
        self.assertGreater(result[0].left, result[1].left)

    def test_big_square_panel_is_kept(self) -> None:
        splash = Panel(0.1, 0.2, 0.85, 0.7)
        self.assertEqual([splash], self.plan([splash]))

    def test_cut_avoids_bubbles(self) -> None:
        wide = Panel(0.0, 0.0, 0.95, 0.4)
        bubbles = [
            Panel(0.05, 0.1, 0.30, 0.3),
            Panel(0.65, 0.1, 0.90, 0.3),
        ]
        result = self.plan([wide], bubbles=bubbles)
        self.assertEqual(2, len(result))
        cut = result[0].right
        self.assertAlmostEqual(0.475, cut, delta=0.01)
        for bubble in bubbles:
            self.assertTrue(cut <= bubble.left or cut >= bubble.right)

    def test_full_width_broad_splits_into_four(self) -> None:
        panel = Panel(0.0, 0.10, 0.96, 0.85)
        result = self.plan([panel])
        self.assertEqual(4, len(result))
        self.assertEqual(panel.left, result[0].left)
        self.assertEqual(panel.top, result[0].top)
        self.assertEqual(panel.right, result[1].right)
        self.assertEqual(panel.top, result[1].top)
        self.assertEqual(panel.left, result[2].left)
        self.assertEqual(panel.bottom, result[2].bottom)
        self.assertEqual(panel.right, result[3].right)
        self.assertEqual(panel.bottom, result[3].bottom)
        self.assertEqual(result[0].right, result[1].left)
        self.assertEqual(result[0].bottom, result[2].top)
        self.assertEqual(result[1].bottom, result[3].top)

    def test_full_width_short_splits_into_two(self) -> None:
        panel = Panel(0.0, 0.0, 0.95, 0.30)
        result = self.plan([panel])
        self.assertEqual(2, len(result))
        self.assertEqual(result[0].right, result[1].left)

    def test_double_page_broad_reads_across(self) -> None:
        spread = Panel(0.0, 0.10, 1.0, 0.85)
        result = self.plan([spread], page_w=2200)
        self.assertEqual(8, len(result))
        mid = (0.10 + 0.85) / 2.0
        self.assertTrue(all(p.bottom <= mid + 1e-3 for p in result[:4]))
        self.assertTrue(all(p.top >= mid - 1e-3 for p in result[4:]))
        self.assertTrue(
            result[0].left < result[1].left < result[2].left < result[3].left
        )
        self.assertLessEqual(result[0].right, 0.5 + 1e-3)
        self.assertGreaterEqual(result[3].left, 0.5 - 1e-3)

    def test_double_page_short_splits_into_four(self) -> None:
        spread = Panel(0.0, 0.30, 1.0, 0.60)
        result = self.plan([spread], page_w=2200)
        self.assertEqual(4, len(result))
        self.assertTrue(
            result[0].left < result[1].left < result[2].left < result[3].left
        )

    def test_double_page_rtl_reads_rightmost_first(self) -> None:
        spread = Panel(0.0, 0.30, 1.0, 0.60)
        result = self.plan([spread], right_to_left=True, page_w=2200)
        self.assertEqual(4, len(result))
        self.assertTrue(
            result[0].left > result[1].left > result[2].left
        )
        self.assertGreaterEqual(result[0].right, 1.0 - 1e-3)

    def test_spread_per_page_panels_are_each_broken_up(self) -> None:
        left_page = Panel(0.02, 0.10, 0.48, 0.90)
        right_page = Panel(0.52, 0.10, 0.98, 0.90)
        result = self.plan([left_page, right_page], page_w=2200)
        self.assertEqual(8, len(result))

    def test_modestly_wide_spread_is_still_a_spread(self) -> None:
        spread = Panel(0.0, 0.0, 1.0, 1.0)
        result = self.plan([spread], page_w=3974, page_h=3056)
        self.assertEqual(8, len(result))
        self.assertTrue(all(p.bottom <= 0.5 + 1e-3 for p in result[:4]))
        self.assertTrue(all(p.top >= 0.5 - 1e-3 for p in result[4:]))

    def test_per_page_width_rule_only_on_spreads(self) -> None:
        panel = Panel(0.04, 0.35, 0.50, 0.65)
        self.assertEqual(1, len(self.plan([panel])))
        self.assertEqual(2, len(self.plan([panel], page_w=2200)))


class PanelPipelineTest(unittest.TestCase):
    def test_no_detection_falls_back_to_split_full_page(self) -> None:
        regions = PanelPipeline.regions([], [], 1000, 1500, False)
        self.assertGreaterEqual(len(regions), 2)

    def test_metadata_regions_are_not_padded(self) -> None:
        # Four quadrants cover the page, so gap filling adds nothing and the planner keeps them.
        # The tool must emit these boxes unchanged; presentation margins are reader-specific.
        panels = [
            Panel(0.0, 0.0, 0.5, 0.5),
            Panel(0.5, 0.0, 1.0, 0.5),
            Panel(0.0, 0.5, 0.5, 1.0),
            Panel(0.5, 0.5, 1.0, 1.0),
        ]
        regions = PanelPipeline.regions(panels, [], 1000, 1500, False)
        self.assertEqual(panels, regions)


class ArchiveNamingTest(unittest.TestCase):
    def test_cbxy_entry_names(self) -> None:
        self.assertEqual("cbxy/page-001.json", cbxy_entry_name("page-001.jpg"))
        self.assertEqual(
            "cbxy/Art/page-003.json", cbxy_entry_name("Art/page-003.png")
        )
        self.assertEqual(
            "cbxy/Art/page-003.json", cbxy_entry_name("Art\\page-003.png")
        )
        self.assertEqual(
            "cbxy/file.name/001.json", cbxy_entry_name("./file.name/001.jpg")
        )

    def test_image_and_metadata_detection(self) -> None:
        self.assertTrue(is_image_entry("page-001.JPG"))
        self.assertFalse(is_image_entry("ComicInfo.xml"))
        self.assertFalse(is_image_entry("__MACOSX.jpg"))
        self.assertTrue(is_image_entry("__MACOSX/page.jpg"))  # filters basenames only
        self.assertTrue(is_metadata_entry("cbxy/page-001.json"))
        self.assertTrue(is_metadata_entry("cbxy\\Art\\page-001.JSON"))
        self.assertFalse(is_metadata_entry("page-001.json"))


class PageDocumentTest(unittest.TestCase):
    def test_writes_reading_direction(self) -> None:
        document = json.loads(
            _page_document("page-001.jpg", 100, 200, [Panel(0.1, 0.2, 0.4, 0.5)], "rtl")
        )
        self.assertEqual("page-001.jpg", document["page"])
        self.assertEqual("rtl", document["readingDirection"])
        self.assertEqual(
            [{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.3}], document["panels"]
        )

    def test_omits_unknown_reading_direction(self) -> None:
        document = json.loads(_page_document("page-001.jpg", 100, 200, [], "sideways"))
        self.assertNotIn("readingDirection", document)


class OutputPathTest(unittest.TestCase):
    def args(self, *, in_place: bool = False, output: Path | None = None):
        return Namespace(in_place=in_place, output=output)

    def test_cbz_defaults_to_copy(self) -> None:
        self.assertEqual(
            Path("comic.cbxy.cbz"),
            output_path_for(Path("comic.cbz"), self.args()),
        )

    def test_cbz_in_place(self) -> None:
        self.assertEqual(
            Path("comic.cbz"),
            output_path_for(Path("comic.cbz"), self.args(in_place=True)),
        )

    def test_cbr_converts_to_same_stem_cbz(self) -> None:
        self.assertEqual(
            Path("comic.cbz"),
            output_path_for(Path("comic.cbr"), self.args()),
        )
        self.assertEqual(
            Path("comic.cbz"),
            output_path_for(Path("comic.cbr"), self.args(in_place=True)),
        )

    def test_pdf_converts_to_same_stem_cbz(self) -> None:
        self.assertEqual(
            Path("comic.cbz"),
            output_path_for(Path("comic.pdf"), self.args()),
        )
        self.assertEqual(
            Path("comic.cbz"),
            output_path_for(Path("comic.pdf"), self.args(in_place=True)),
        )

    def test_explicit_output_wins(self) -> None:
        self.assertEqual(
            Path("custom.cbz"),
            output_path_for(Path("comic.cbz"), self.args(output=Path("custom.cbz"))),
        )


if __name__ == "__main__":
    unittest.main()
