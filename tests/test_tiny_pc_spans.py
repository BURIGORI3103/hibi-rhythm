"""2026-12-02 全体レビュー #13：数秒だけの PC 区間・稼働を、丸めで長さ0や「0分」にしない。合成データだけを使う。"""
import unittest
from datetime import date

from pipeline.merge import build_pc, build_record, pc_segments, validate
from test_pipeline import pc


class TinyPcSpanTests(unittest.TestCase):
    def test_few_second_span_keeps_a_visible_length(self):
        segments = pc_segments([[36000.0, 36002.0]])
        self.assertEqual(segments, [[600.0, 600.1, 0.1]])

    def test_span_at_the_end_of_the_day_stays_inside_the_day(self):
        [[start, end, active]] = pc_segments([[86398.0, 86400.0]])
        self.assertLess(start, end)
        self.assertLessEqual(end, 1440)
        self.assertEqual(active, 0.1)

    def test_sub_second_activity_is_not_zero(self):
        export = pc(active_seconds=0.4, not_afk_seconds=0.4, afk_seconds=0.0, unknown_seconds=86399.6,
                    window_seconds=0.4, longest_not_afk_seconds=0.4,
                    apps=[{"name": "synthetic.exe", "seconds": 0.4}],
                    hours=[0.0] * 10 + [0.4] + [0.0] * 13, spans=[[36000.0, 36000.4]])
        result = build_pc(export)
        self.assertEqual(result["active"], 1)
        self.assertEqual(result["apps"][0]["seconds"], 1)
        self.assertEqual(result["segments"], [[600.0, 600.1, 0.1]])
        validate(build_record(date(2026, 11, 10), export, None, []))   # 保存前の検証も通る


if __name__ == "__main__":
    unittest.main()
