"""統合・検証・暗号化・Notion行の解釈を、合成データだけで確認する。"""

from datetime import date
import json
import unittest

from pipeline import encrypt, sample
from pipeline.collect_pc import CollectError
from pipeline.collect_sleep import parse_daily, parse_sessions
from pipeline.merge import build_record, pc_segments, sleep_segments, validate

DAY = date(2026, 11, 10)


def session(start, end, verdict="採用"):
    return {"start": start, "end": end, "verdict": verdict}


def pc(**overrides):
    base = {"date": "2026-11-10", "active_seconds": 3600.4, "not_afk_seconds": 3700.0, "afk_seconds": 1000.0,
            "unknown_seconds": 81700.0, "window_seconds": 3600.4,
            "apps": [{"name": f"app{i}.exe", "seconds": 3600.4 / 15} for i in range(15)],
            "hours": [0.0] * 9 + [3600.4] + [0.0] * 14, "spans": [[32400.0, 34200.0], [34230.0, 36030.4]],
            "longest_not_afk_seconds": 3700.0, "long_not_afk": False}
    base.update(overrides)
    return base


def daily(**overrides):
    base = {"bed": "23:00", "wake": "07:00", "night": 480, "deep": 100, "light": 280, "rem": 100,
            "in_bed": 0, "lower": 60, "upper": 60, "state": "確定", "note": None, "steps": 5000}
    base.update(overrides)
    return base


class PublishStagingTests(unittest.TestCase):
    def test_replace_failure_restores_previous_generation(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from pipeline.build import publish_staging

        with tempfile.TemporaryDirectory() as folder:
            staging, target = Path(folder) / "dist.tmp", Path(folder) / "dist"
            staging.mkdir()
            target.mkdir()
            for name in ("app.js", "index.html"):
                (staging / name).write_text("new", encoding="utf-8")
                (target / name).write_text("old", encoding="utf-8")
            replace = os.replace

            def fail_second_file(source, destination):
                if source == staging / "index.html" and destination == target / "index.html":
                    raise PermissionError("合成した置き換え失敗")
                replace(source, destination)

            with patch("pipeline.build.os.replace", side_effect=fail_second_file):
                with self.assertRaises(PermissionError):
                    publish_staging(staging, target)
            self.assertEqual((target / "app.js").read_text(encoding="utf-8"), "old")
            self.assertEqual((target / "index.html").read_text(encoding="utf-8"), "old")

    def test_files_are_replaced_without_removing_the_target_folder(self):
        import tempfile
        from pathlib import Path
        from pipeline.build import publish_staging
        with tempfile.TemporaryDirectory() as folder:
            staging, target = Path(folder) / "dist.tmp", Path(folder) / "dist"
            staging.mkdir()
            target.mkdir()
            (staging / "index.html").write_text("new", encoding="utf-8")
            (target / "index.html").write_text("old", encoding="utf-8")
            (target / "stale.txt").write_text("x", encoding="utf-8")
            marker = target.stat().st_ctime_ns
            publish_staging(staging, target)
            self.assertEqual(sorted(path.name for path in target.iterdir()), ["index.html"])
            self.assertEqual((target / "index.html").read_text(encoding="utf-8"), "new")
            self.assertEqual(target.stat().st_ctime_ns, marker)
            self.assertFalse(staging.exists())

    def test_read_only_folder_can_be_removed(self):
        import os
        import stat
        import tempfile
        from pathlib import Path
        from pipeline.build import remove_tree
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "dist.tmp"
            target.mkdir()
            (target / "a.txt").write_text("x", encoding="utf-8")
            os.chmod(target / "a.txt", stat.S_IREAD)
            os.chmod(target, stat.S_IREAD)
            remove_tree(target)
            self.assertFalse(target.exists())

    def test_missing_backup_keeps_recovery_pending(self):
        import tempfile
        from pathlib import Path
        from pipeline.build import restore_previous

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            staging, target = root / "dist.tmp", root / "dist"
            (staging / ".previous").mkdir(parents=True)
            (staging / ".removed").mkdir()
            target.mkdir()
            (target / "app.js").write_text("new", encoding="utf-8")
            pending = staging / ".pending"
            pending.write_text('{"replace":["app.js"],"existing":["app.js"]}', encoding="utf-8")
            with self.assertRaisesRegex(OSError, "復元"):
                restore_previous(staging, target)
            self.assertTrue(pending.exists())

    def test_restart_recovers_after_process_exit_and_blocks_deploy_snapshot(self):
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        from pipeline.build import restore_previous
        from pipeline.config import PUBLISH_FILES
        from pipeline.deploy import copy_dist

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            staging, target = root / "dist.tmp", root / "dist"
            staging.mkdir()
            target.mkdir()
            for name in PUBLISH_FILES:
                (staging / name).write_text("new", encoding="utf-8")
                (target / name).write_text("old", encoding="utf-8")
            script = """\
import os, sys
from pathlib import Path
from unittest.mock import patch
from pipeline.build import output_lock, publish_staging
staging, target = map(Path, sys.argv[1:])
replace = os.replace
def exit_after_replace(source, destination):
    replace(source, destination)
    if destination == target / "app.js":
        os._exit(97)
with output_lock(target), patch("pipeline.build.os.replace", side_effect=exit_after_replace):
    publish_staging(staging, target)
"""
            result = subprocess.run([sys.executable, "-c", script, str(staging), str(target)], timeout=30)
            self.assertEqual(result.returncode, 97)
            self.assertEqual((target / "app.js").read_text(encoding="utf-8"), "new")
            with self.assertRaisesRegex(RuntimeError, "中断"):
                copy_dist(target, root / "snapshot")
            restore_previous(staging, target)
            restore_previous(staging, target)
            self.assertEqual((target / "app.js").read_text(encoding="utf-8"), "old")
            self.assertEqual((target / "data.enc.json").read_text(encoding="utf-8"), "old")
            copy_dist(target, root / "snapshot")
            self.assertEqual((root / "snapshot" / "app.js").read_text(encoding="utf-8"), "old")


class ActivityWatchCollectionTests(unittest.TestCase):
    def test_wrong_schema_duplicate_or_incomplete_output_stops_collection(self):
        from pathlib import Path
        from subprocess import CompletedProcess
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from pipeline.collect_pc import collect

        with TemporaryDirectory() as folder:
            root = Path(folder)
            python = root / ".venv" / "Scripts" / "python.exe"
            python.parent.mkdir(parents=True)
            python.touch()
            (root / "activitywatch_to_json.py").touch()
            payload = {"schema": 1, "timezone": "Asia/Tokyo", "days": [pc()]}
            for change in ({"schema": 2}, {"timezone": "UTC"}, {"days": [pc(), pc()]}, {"days": []}):
                result = CompletedProcess([], 0, json.dumps(payload | change), "")
                with self.subTest(change=list(change)), patch("pipeline.collect_pc.subprocess.run", return_value=result):
                    with self.assertRaises(CollectError):
                        collect([DAY], root)

    def test_window_without_any_afk_data_is_not_recorded(self):
        from pipeline.build import describe

        source = pc(active_seconds=0, not_afk_seconds=0, afk_seconds=0,
                    unknown_seconds=86400, window_seconds=1800, window_unknown_seconds=1800,
                    apps=[], hours=[0] * 24, spans=[], longest_not_afk_seconds=0)
        self.assertIsNone(build_record(DAY, source, None, []))
        record = build_record(DAY, source, daily(), [])
        self.assertNotIn("pc", record)
        self.assertIn("PC —", describe(record))


class LocalRecordRecoveryTests(unittest.TestCase):
    def test_next_collection_restores_days_after_process_exit(self):
        import subprocess
        import sys
        from datetime import timedelta
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from pipeline import build

        with TemporaryDirectory() as folder:
            root = Path(folder) / "days"
            root.mkdir()
            target = root / f"{DAY}.json"
            previous = json.dumps(build_record(DAY, pc(), None, []), ensure_ascii=False, indent=1) + "\n"
            target.write_text(previous, encoding="utf-8")
            script = """\
from datetime import date
import os
from pathlib import Path
import sys
from unittest.mock import patch
from pipeline import build

root, day = Path(sys.argv[1]), date.fromisoformat(sys.argv[2])
replace = os.replace
def terminate_after_update(source, destination):
    replace(source, destination)
    if destination.parent == root:
        os._exit(96)

with (patch.object(build, "DAYS_DIR", root),
      patch.object(build.collect_pc, "collect", return_value={}),
      patch.object(build.collect_sleep, "collect", return_value=({sys.argv[2]: {"state": "確定", "lower": 50, "upper": 50}}, [])),
      patch("pipeline.build.os.replace", side_effect=terminate_after_update)):
    build.collect_records([day], {})
"""
            result = subprocess.run([sys.executable, "-X", "utf8", "-c", script, str(root), DAY.isoformat()],
                                    timeout=30, capture_output=True)
            self.assertEqual(result.returncode, 96)
            self.assertNotEqual(target.read_text(encoding="utf-8"), previous)
            with (patch.object(build, "DAYS_DIR", root),
                  patch.object(build.collect_pc, "collect", return_value={}),
                  patch.object(build.collect_sleep, "collect", return_value=({}, []))):
                saved, rebuilt = build.collect_records([], {}, DAY + timedelta(days=1))
            self.assertEqual(saved, [json.loads(previous)])
            self.assertEqual(rebuilt, [])
            self.assertEqual(target.read_text(encoding="utf-8"), previous)

    def test_second_day_write_failure_keeps_both_previous_days(self):
        from datetime import timedelta
        import os
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from pipeline import build

        days = [DAY - timedelta(days=1), DAY]
        with TemporaryDirectory() as folder:
            root = Path(folder) / "days"
            root.mkdir()
            old_contents = {}
            for day in days:
                path = root / f"{day}.json"
                old_contents[path] = json.dumps(build_record(day, pc(), None, []), ensure_ascii=False, indent=1) + "\n"
                path.write_text(old_contents[path], encoding="utf-8")
            marker = root / "manual.txt"
            marker.write_text("別用途の合成ファイル", encoding="utf-8")
            replace = os.replace

            def fail_second(source, destination):
                if destination == root / f"{DAY}.json":
                    raise PermissionError("2日目に合成書き込み失敗")
                replace(source, destination)

            with (patch.object(build, "DAYS_DIR", root),
                  patch.object(build.collect_pc, "collect", return_value={}),
                  patch.object(build.collect_sleep, "collect", return_value=({
                      day.isoformat(): {"state": "確定", "lower": 50, "upper": 50} for day in days}, [])),
                  patch("pipeline.build.os.replace", side_effect=fail_second)):
                with self.assertRaises(PermissionError):
                    build.collect_records(days, {}, DAY + timedelta(days=1))
            for path, content in old_contents.items():
                self.assertEqual(path.read_text(encoding="utf-8"), content)
            self.assertEqual(marker.read_text(encoding="utf-8"), "別用途の合成ファイル")

    def test_days_that_cannot_be_judged_are_removed_from_saved_records(self):
        from datetime import timedelta
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from pipeline import build

        old_day, unknown_day, early_day = DAY - timedelta(days=20), DAY - timedelta(days=1), DAY - timedelta(days=40)
        legacy_pc = {**build_record(DAY, pc(), None, [])["pc"], "state": "partial", "unknown": 81700}
        with TemporaryDirectory() as folder:
            root = Path(folder) / "days"
            root.mkdir()
            legacy = {  # 旧版が保存した日：判定できない項目つき・何も分からない日・開始日より前の日
                old_day: {"date": old_day.isoformat(), "sleep": {"state": "missing", "segments": []}, "pc": legacy_pc,
                          "steps": None},
                DAY: {"date": DAY.isoformat(), "sleep": {"state": "missing", "segments": []},
                      "pc": {"state": "missing", "segments": []}, "steps": None},
                unknown_day: build_record(unknown_day, pc(), None, []),
                early_day: {"date": early_day.isoformat(), "sleep": {"state": "missing", "segments": []},
                            "pc": {"state": "missing", "segments": []}, "steps": None},
            }
            for day, record in legacy.items():
                (root / f"{day}.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            with (patch.object(build, "DAYS_DIR", root),
                  patch.object(build.collect_pc, "collect", return_value={}),
                  patch.object(build.collect_sleep, "collect", return_value=({}, []))):
                records, rebuilt = build.collect_records([unknown_day, DAY], {"START_DATE": "2026-10-02"},
                                                         DAY + timedelta(days=1))
            self.assertEqual(rebuilt, [])
            self.assertEqual([record["date"] for record in records], [old_day.isoformat()])
            self.assertEqual(sorted(path.stem for path in root.glob("*.json")),
                             [early_day.isoformat(), old_day.isoformat()])   # 開始日より前のファイルには触れない
            saved = json.loads((root / f"{old_day}.json").read_text(encoding="utf-8"))
            self.assertEqual(set(saved), {"date", "pc"})
            self.assertEqual(saved["pc"]["state"], "ok")
            self.assertNotIn("unknown", saved["pc"])

    def test_unrecognized_saved_record_outside_window_is_preserved(self):
        # 2026-11-18 レビュー指摘16: 日付は正しいが睡眠・PCの項目を識別できないファイルを、
        # 再収集期間外でも欠測扱いで消さない（原本を残して止める）
        from datetime import timedelta
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from pipeline import build

        odd_day = DAY - timedelta(days=5)
        with TemporaryDirectory() as folder:
            root = Path(folder) / "days"
            root.mkdir()
            odd = root / f"{odd_day}.json"
            odd_text = json.dumps({"date": odd_day.isoformat(), "rest": {"minutes": 420}, "screen": 3600},
                                  ensure_ascii=False)
            odd.write_text(odd_text, encoding="utf-8")
            kept = root / f"{DAY - timedelta(days=3)}.json"
            kept_text = json.dumps(build_record(DAY - timedelta(days=3), pc(), None, []), ensure_ascii=False)
            kept.write_text(kept_text, encoding="utf-8")
            with (patch.object(build, "DAYS_DIR", root),
                  patch.object(build.collect_pc, "collect", return_value={}),
                  patch.object(build.collect_sleep, "collect", return_value=({}, []))):
                with self.assertRaisesRegex(ValueError, "識別できない"):
                    build.collect_records([DAY], {"START_DATE": "2026-10-02"}, DAY + timedelta(days=1))
            self.assertEqual(odd.read_text(encoding="utf-8"), odd_text)
            self.assertEqual(kept.read_text(encoding="utf-8"), kept_text)

    def test_invalid_saved_record_is_preserved_even_when_recollected(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from pipeline import build

        with TemporaryDirectory() as folder:
            root = Path(folder)
            broken = root / f"{DAY}.json"
            broken.write_text("壊れた合成JSON", encoding="utf-8")
            with (patch.object(build, "DAYS_DIR", root),
                  patch.object(build.collect_pc, "collect", return_value={}),
                  patch.object(build.collect_sleep, "collect", return_value=({}, []))):
                with self.assertRaisesRegex(ValueError, "保存済みレコード"):
                    build.collect_records([DAY], {})
            self.assertEqual(broken.read_text(encoding="utf-8"), "壊れた合成JSON")


class NotionPaginationTests(unittest.TestCase):
    def test_repeated_cursor_stops_without_returning_partial_results(self):
        from io import StringIO
        from unittest.mock import patch
        from pipeline.collect_sleep import query_all

        page = {"results": [{"object": "page"}], "has_more": True, "next_cursor": "synthetic-cursor"}
        with patch("pipeline.collect_sleep.urlopen", side_effect=[
                StringIO(json.dumps(page)), StringIO(json.dumps(page)), AssertionError("不要な再取得")]):
            with self.assertRaisesRegex(CollectError, "ページ"):
                query_all("synthetic-source", "synthetic-placeholder")


class StartDateTests(unittest.TestCase):
    def test_records_before_the_start_date_are_dropped(self):
        from pipeline.build import start_date, within
        records = [{"date": "2026-11-05"}, {"date": "2026-11-06"}, {"date": "2026-11-07"}]
        self.assertEqual(within(records, start_date({"START_DATE": "2026-11-06"})), records[1:])
        self.assertEqual(within(records, start_date({})), records)

    def test_malformed_start_date_stops_the_build(self):
        from pipeline.build import start_date
        with self.assertRaises(CollectError):
            start_date({"START_DATE": "11/6"})


class SleepSegmentTests(unittest.TestCase):
    def test_sessions_are_clipped_to_the_calendar_day(self):
        sessions = [session("2026-11-09T23:00:00+09:00", "2026-11-10T07:00:00+09:00"),
                    session("2026-11-10T13:00:00+09:00", "2026-11-10T13:30:00+09:00", "採用（段階なし）"),
                    session("2026-11-10T22:00:00+09:00", "2026-11-11T07:00:00+09:00")]
        self.assertEqual(sleep_segments(DAY, sessions), [[0, 420, "s"], [780, 810, "u"], [1320, 1440, "s"]])

    def test_duplicates_and_unconfirmed_sessions_are_excluded(self):
        sessions = [session("2026-11-10T01:00:00+09:00", "2026-11-10T02:00:00+09:00", "重複（別記録）"),
                    session("2026-11-10T03:00:00+09:00", "2026-11-10T04:00:00+09:00", "要確認"),
                    session("2026-11-10T05:00:00+09:00", "2026-11-10T06:00:00+09:00", None)]
        self.assertEqual(sleep_segments(DAY, sessions), [])

    def test_staged_sleep_wins_where_sessions_overlap(self):
        sessions = [session("2026-11-10T01:00:00+09:00", "2026-11-10T03:00:00+09:00", "採用（段階なし）"),
                    session("2026-11-10T02:00:00+09:00", "2026-11-10T04:00:00+09:00")]
        self.assertEqual(sleep_segments(DAY, sessions), [[60, 120, "u"], [120, 240, "s"]])

    def test_timestamp_without_offset_is_read_as_japan_time(self):
        self.assertEqual(sleep_segments(DAY, [session("2026-11-10T01:00:00", "2026-11-10T02:00:00")]), [[60, 120, "s"]])


class RecordTests(unittest.TestCase):
    def daily(self, **overrides):
        return daily(**{"in_bed": 60, **overrides})

    def test_record_keeps_notion_totals_and_flags_mismatch(self):
        sessions = [session("2026-11-10T01:00:00+09:00", "2026-11-10T02:00:00+09:00")]
        record = build_record(DAY, pc(), self.daily(), sessions)
        self.assertEqual(record["sleep"]["state"], "confirmed")
        self.assertEqual((record["sleep"]["lower"], record["sleep"]["upper"]), (60, 60))
        self.assertEqual(record["steps"], 5000)
        self.assertNotIn("warnings", record)
        mismatched = build_record(DAY, pc(), self.daily(in_bed=200, upper=200), sessions)
        self.assertIn("一致しません", mismatched["warnings"][0])

    def test_day_without_any_known_value_is_not_recorded(self):
        self.assertIsNone(build_record(DAY, None, None, []))
        self.assertIsNone(build_record(DAY, None, {"state": "記録なし", "note": "元データなし", "steps": 1000}, []))
        self.assertIsNone(build_record(DAY, None, {"state": "未同期", "lower": 400, "upper": 430}, []))

    def test_unknown_side_is_left_out_instead_of_zero(self):
        no_sleep = build_record(DAY, pc(), {"state": "記録なし", "note": "元データなし", "steps": 1000}, [])
        self.assertEqual(set(no_sleep), {"date", "pc", "steps"})
        no_pc = build_record(DAY, None, daily(), [])
        self.assertEqual(set(no_pc), {"date", "sleep", "steps"})

    def test_pc_states_and_app_folding(self):
        record = build_record(DAY, pc(), None, [])["pc"]
        self.assertEqual(record["state"], "ok")
        self.assertEqual(record["active"], 3600)
        self.assertEqual(len(record["apps"]), 12)
        self.assertEqual(record["apps_other"]["count"], 3)
        self.assertEqual(record["segments"], [[540.0, 600.5, 60.0]])
        caution = build_record(DAY, pc(long_not_afk=True, longest_not_afk_seconds=30000.0), None, [])["pc"]
        self.assertEqual(caution["state"], "caution")
        # ActivityWarch は日をまたぐ連続を前後6時間広げて数えるため、最長連続は24時間を超えうる（最大36時間）
        over_day = build_record(DAY, pc(long_not_afk=True, longest_not_afk_seconds=100000.0), None, [])
        validate(over_day)
        self.assertEqual(over_day["pc"]["longest_not_afk"], 100000)
        self.assertFalse({"unknown", "window_unknown"} & set(record))
        empty = pc(active_seconds=0.0, not_afk_seconds=0.0, afk_seconds=0.0,
                   unknown_seconds=86400.0, apps=[], spans=[], hours=[0.0] * 24)
        self.assertIsNone(build_record(DAY, empty, None, []))
        away = build_record(DAY, pc(active_seconds=0.0, not_afk_seconds=0.0, afk_seconds=3600.0, unknown_seconds=82800.0,
                                    apps=[], spans=[], hours=[0.0] * 24), None, [])["pc"]
        self.assertEqual((away["state"], away["active"]), ("ok", 0))   # 起動していて離席だった日は0分として記録する

    def test_gap_longer_than_a_minute_is_kept(self):
        self.assertEqual(pc_segments([[0, 600], [661, 1200]]), [[0.0, 10.0, 10.0], [11.0, 20.0, 9.0]])

    def test_impossible_values_stop_the_build(self):
        with self.assertRaises(ValueError):
            build_record(DAY, pc(), self.daily(lower=500, upper=400, in_bed=500), [])
        with self.assertRaises(ValueError):
            build_record(DAY, pc(), self.daily(upper=1500, in_bed=1500), [])
        with self.assertRaises(ValueError):
            build_record(DAY, pc(active_seconds=90000.0, not_afk_seconds=90000.0), None, [])
        with self.assertRaises(ValueError):
            validate({"date": "2026-11-10",
                      "sleep": {"state": "confirmed", "lower": 60, "upper": 60, "segments": [[100, 50, "s"]]}})
        for unknown in ({"date": "2026-11-10"}, {"date": "2026-11-10", "steps": 100},
                        {"date": "2026-11-10", "pc": {"state": "missing", "segments": []}},
                        {"date": "2026-11-10", "sleep": {"state": "none", "segments": []}},
                        {"date": "2026-11-10", "sleep": {"state": "confirmed", "lower": None, "upper": 60, "segments": []}}):
            with self.subTest(record=unknown), self.assertRaises(ValueError):
                validate(unknown)


class EncryptionTests(unittest.TestCase):
    def test_round_trip_and_wrong_passphrase(self):
        plaintext = json.dumps({"days": [{"date": "2026-11-10", "名前": "テスト"}]}, ensure_ascii=False).encode("utf-8")
        envelope = encrypt.encrypt(plaintext, "正しい合言葉 １２３", iterations=1000)
        self.assertEqual(encrypt.decrypt(envelope, " 正しい合言葉 123 "), plaintext)
        with self.assertRaises(ValueError):
            encrypt.decrypt(envelope, "違う合言葉")
        serialized = json.dumps(envelope)
        self.assertNotIn("2026-11-10", serialized)
        self.assertNotIn("テスト", serialized)

    def test_each_encryption_uses_fresh_salt_and_iv(self):
        first = encrypt.encrypt(b"data", "passphrase", iterations=1000)
        second = encrypt.encrypt(b"data", "passphrase", iterations=1000)
        self.assertNotEqual((first["salt"], first["iv"], first["data"]), (second["salt"], second["iv"], second["data"]))


class NotionParsingTests(unittest.TestCase):
    def page(self, **props):
        return {"properties": props}

    def blank_daily(self, day=None):
        """必須列がすべてそろった、値が空の「健康記録」の行。"""
        from pipeline.collect_sleep import DAILY_COLUMNS, NUMBER, SELECT
        props = {}
        for name, kinds in DAILY_COLUMNS.items():
            kind = "number" if kinds is NUMBER else "select" if kinds is SELECT else "rich_text"
            props[name] = {"type": kind, kind: [] if kind == "rich_text" else None}
        if day:
            props["日付"] = {"type": "title", "title": [{"plain_text": day}]}
        return props

    def test_daily_rows(self):
        title = {"type": "title", "title": [{"plain_text": "2026-11-10"}]}
        rich = {"type": "rich_text", "rich_text": [{"plain_text": "23:"}, {"plain_text": "00"}]}
        pages = [self.page(**{**self.blank_daily(), "日付": title, "就寝時刻": rich,
                              "睡眠時間（暦日・下限）（分）": {"type": "number", "number": 500},
                              "睡眠時間（暦日・上限）（分）": {"type": "number", "number": 530},
                              "睡眠集計状態": {"type": "select", "select": {"name": "一部不明"}},
                              "睡眠集計メモ": {"type": "rich_text", "rich_text": []},
                              "歩数": {"type": "number", "number": None}})]
        row = parse_daily(pages)["2026-11-10"]
        self.assertEqual((row["bed"], row["lower"], row["upper"], row["state"]), ("23:00", 500, 530, "一部不明"))
        self.assertIsNone(row["note"])
        self.assertIsNone(row["steps"])
        with self.assertRaises(CollectError):
            parse_daily(pages * 2)

    def test_collects_paginated_health_and_session_rows_with_calendar_totals(self):
        from io import StringIO
        from unittest.mock import patch
        from pipeline.collect_sleep import collect

        day = date(2001, 1, 2)
        health = self.page(**{**self.blank_daily(day.isoformat()),
                             "睡眠時間（暦日・下限）（分）": {"type": "number", "number": 50},
                             "睡眠時間（暦日・上限）（分）": {"type": "number", "number": 70},
                             "睡眠集計状態": {"type": "select", "select": {"name": "一部不明"}}})
        stage = self.page(**{"開始日時": {"type": "rich_text", "rich_text": [{"plain_text": "2001-01-01T14:00:00Z"}]},
                             "終了日時": {"type": "rich_text", "rich_text": [{"plain_text": "2001-01-01T17:00:00Z"}]},
                             "判定": {"type": "select", "select": {"name": "採用"}}})
        responses = [
            {"results": [{**health, "in_trash": True}], "has_more": True, "next_cursor": "synthetic-cursor"},
            {"results": [health], "has_more": False, "next_cursor": None},
            {"results": [stage], "has_more": False, "next_cursor": None},
        ]
        with patch("pipeline.collect_sleep.urlopen", side_effect=[
                StringIO(json.dumps(response)) for response in responses]) as request:
            daily, sessions = collect("synthetic-placeholder", "synthetic-health", "synthetic-session", [day])
        requests = [call.args[0] for call in request.call_args_list]
        self.assertTrue(all(item.get_method() == "POST" and item.full_url.endswith("/query") for item in requests))
        self.assertEqual(json.loads(requests[1].data)["start_cursor"], "synthetic-cursor")
        record = build_record(day, None, daily[day.isoformat()], sessions)
        self.assertEqual((record["sleep"]["lower"], record["sleep"]["upper"]), (50, 70))
        self.assertEqual(record["sleep"]["segments"], [[0, 120, "s"]])

    def test_session_rows(self):
        def rich(value):
            return {"type": "rich_text", "rich_text": [{"plain_text": value}]}
        pages = [self.page(**{"開始日時": rich("2026-11-10T22:00:00+09:00"), "終了日時": rich("2026-11-11T07:00:00+09:00"),
                              "判定": {"type": "select", "select": {"name": "採用"}}}),
                 self.page(**{"開始日時": rich("2026-11-10T13:00:00+09:00"), "終了日時": rich("2026-11-10T13:30:00+09:00"),
                              "判定": {"type": "select", "select": None}}),
                 self.page(**{"開始日時": {"type": "rich_text", "rich_text": []}, "終了日時": rich("x"),
                              "判定": {"type": "select", "select": None}})]
        sessions, unreadable = parse_sessions(pages)
        self.assertEqual(unreadable, 0)
        self.assertEqual([item["start"][11:16] for item in sessions], ["13:00", "22:00"])
        self.assertEqual([item["verdict"] for item in sessions], [None, "採用"])


    def test_duplicates_outside_the_period_do_not_stop_the_update(self):
        pages = [self.page(**self.blank_daily("2026-10-01")), self.page(**self.blank_daily("2026-10-01")),
                 self.page(**self.blank_daily("2026-11-10"))]
        self.assertEqual(list(parse_daily(pages, [DAY])), ["2026-11-10"])
        with self.assertRaises(CollectError):
            parse_daily(pages)
        with self.assertRaises(CollectError):
            parse_daily([*pages, self.page(**self.blank_daily("2026-11-10"))], [DAY])

    def test_renamed_or_retyped_column_stops_instead_of_reading_as_empty(self):
        renamed = self.blank_daily("2026-11-10")
        renamed["睡眠（上限）"] = renamed.pop("睡眠時間（暦日・上限）（分）")
        with self.assertRaises(CollectError):
            parse_daily([self.page(**renamed)], [DAY])
        retyped = self.blank_daily("2026-11-10")
        retyped["歩数"] = {"type": "formula", "formula": {"type": "number", "number": 5000}}
        with self.assertRaises(CollectError):
            parse_daily([self.page(**retyped)], [DAY])
        without_date = self.blank_daily("2026-11-10")
        del without_date["日付"]
        with self.assertRaises(CollectError):
            parse_daily([self.page(**without_date)], [DAY])
        with self.assertRaises(CollectError):
            parse_sessions([self.page(**{"開始日時": {"type": "rich_text", "rich_text": []}})])

    def test_sessions_are_limited_to_the_period_and_unreadable_rows_are_counted(self):
        def row(start, end):
            def rich(value):
                return {"type": "rich_text", "rich_text": [{"plain_text": value}]}
            return self.page(**{"開始日時": rich(start), "終了日時": rich(end),
                                "判定": {"type": "select", "select": {"name": "採用"}}})
        pages = [row("2026-11-09T22:00:00+09:00", "2026-11-10T06:00:00+09:00"),
                 row("2026-11-10T23:00:00+09:00", "2026-11-11T06:00:00+09:00"),
                 row("2026-11-08T22:00:00+09:00", "2026-11-09T06:00:00+09:00"),
                 row("2026-11-11T00:00:00+09:00", "2026-11-11T06:00:00+09:00"),
                 row("きのうの夜", "けさ"),
                 row("2026-11-10T06:00:00+09:00", "2026-11-10T05:00:00+09:00")]
        sessions, unreadable = parse_sessions(pages, [DAY])
        self.assertEqual([item["start"][:13] for item in sessions], ["2026-11-09T22", "2026-11-10T23"])
        self.assertEqual(unreadable, 2)


class UnknownValueTests(unittest.TestCase):
    """欠測を確定値として扱わない。"""

    def test_one_sided_or_unsynced_sleep_is_unknown(self):
        from pipeline.merge import sleep_range
        self.assertEqual(sleep_range({"state": "confirmed", "lower": 400, "upper": 430}), (400, 430))
        self.assertIsNone(sleep_range({"state": "partial", "lower": None, "upper": 430}))
        self.assertIsNone(sleep_range({"state": "confirmed", "lower": 400, "upper": None}))
        self.assertIsNone(sleep_range({"state": "unsynced", "lower": 400, "upper": 430}))
        self.assertIsNone(sleep_range({"state": "missing"}))

    def test_one_sided_or_unknown_sleep_is_not_recorded(self):
        one_sided = build_record(DAY, pc(), {"state": "一部不明", "lower": None, "upper": 430, "in_bed": None}, [])
        self.assertNotIn("sleep", one_sided)
        self.assertNotIn("warnings", one_sided)
        unknown = build_record(DAY, pc(), {"state": "集計中", "lower": 400, "upper": 430}, [])
        self.assertNotIn("sleep", unknown)

    def test_only_the_recorded_pc_time_is_kept(self):
        # 2時間だけ記録でき、残りは ActivityWatch が動いていなかった日：記録できた2時間だけがその日の値
        two_hours = pc(active_seconds=7200.0, not_afk_seconds=7200.0, afk_seconds=0.0, unknown_seconds=79200.0,
                       window_unknown_seconds=0.0, apps=[{"name": "app.exe", "seconds": 7200.0}],
                       hours=[0.0] * 9 + [3600.0, 3600.0] + [0.0] * 13, spans=[[32400.0, 39600.0]],
                       longest_not_afk_seconds=7200.0)
        record = build_record(DAY, two_hours, None, [])["pc"]
        self.assertEqual((record["state"], record["active"]), ("ok", 7200))
        self.assertFalse({"unknown", "window_unknown"} & set(record))
        gap = build_record(DAY, pc(not_afk_seconds=3600.4 + 2400, window_unknown_seconds=1800.0), None, [])["pc"]
        self.assertEqual((gap["state"], gap["active"]), ("ok", 3600))
        both = build_record(DAY, pc(not_afk_seconds=30000.0, long_not_afk=True, longest_not_afk_seconds=30000.0),
                            None, [])["pc"]
        self.assertEqual(both["state"], "caution")

    def test_saved_records_drop_what_could_not_be_judged(self):
        from pipeline.merge import refresh
        known_sleep = build_record(DAY, None, daily(), [])["sleep"]
        legacy_pc = {**build_record(DAY, pc(), None, [])["pc"], "state": "partial", "unknown": 81700, "window_unknown": 900}
        upgraded = refresh({"date": "2026-11-10", "sleep": known_sleep, "pc": legacy_pc, "steps": None,
                            "warnings": ["睡眠時間の下限か上限が記録されていないため、睡眠時間を不明として扱います"]})
        self.assertEqual(set(upgraded), {"date", "sleep", "pc"})
        self.assertEqual(upgraded["pc"]["state"], "ok")
        self.assertFalse({"unknown", "window_unknown"} & set(upgraded["pc"]))
        validate(upgraded)
        sleep_only = refresh({"date": "2026-11-10", "sleep": known_sleep, "pc": {"state": "missing", "segments": []},
                              "steps": 10})
        self.assertEqual(set(sleep_only), {"date", "sleep", "steps"})
        pc_only = refresh({"date": "2026-11-10", "sleep": {"state": "none", "segments": [], "lower": None},
                           "pc": {**legacy_pc, "state": "ok"}, "warnings": ["睡眠区間の合計が一致しません"]})
        self.assertEqual(set(pc_only), {"date", "pc"})
        nothing = refresh({"date": "2026-11-10", "sleep": {"state": "unsynced", "segments": []},
                           "pc": {**legacy_pc, "state": "none", "active": 0, "not_afk": 0, "afk": 0, "unknown": 86400},
                           "steps": 300})
        self.assertIsNone(nothing)

    def test_merged_gap_is_not_counted_as_active_time(self):
        self.assertEqual(pc_segments([[0, 600], [660, 1200]]), [[0.0, 20.0, 19.0]])


class DatasetValidationTests(unittest.TestCase):
    """保存済みの日も含め、公開する全レコードを検証する。"""

    def record(self, day="2026-11-10"):
        return build_record(date.fromisoformat(day), pc(), daily(), [])

    def test_future_duplicate_and_early_records_stop_the_build(self):
        from pipeline.merge import validate_dataset
        today = date(2026, 11, 11)
        validate_dataset([self.record("2026-11-09"), self.record("2026-11-10")], today, date(2026, 11, 9))
        for records, start in (([self.record("2026-11-11")], None),
                               ([self.record("2026-11-12")], None),
                               ([self.record(), self.record()], None),
                               ([self.record("2026-11-08")], date(2026, 11, 9))):
            with self.assertRaises(ValueError):
                validate_dataset(records, today, start)

    def test_malformed_saved_records_are_rejected(self):
        def broken(change):
            record = self.record()
            change(record)
            return record
        cases = [lambda r: r.update(date="2026-11-31"), lambda r: r.update(date="11/10"),
                 lambda r: r.update(memo="x"), lambda r: (r.pop("pc"), r.pop("sleep")),
                 lambda r: r["pc"].update(title="ウィンドウの題名"), lambda r: r["pc"].update(active="3600"),
                 lambda r: r["pc"].update(state="fine"), lambda r: r["pc"]["hours"].pop(),
                 lambda r: r["pc"]["apps"][0].update(url="x"), lambda r: r["pc"].update(segments=[[10, 20, 30]]),
                 lambda r: r["sleep"].update(state="confirmed", upper=2000), lambda r: r["sleep"].update(segments="x"),
                 lambda r: r.update(steps=-1), lambda r: r.update(steps=float("nan"))]
        for index, change in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(ValueError):
                validate(broken(change))
        with self.assertRaises(ValueError):
            validate([])

    def test_saved_file_name_must_match_its_date(self):
        import tempfile
        from pathlib import Path
        from pipeline.build import load_saved
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "2026-11-10.json").write_text(json.dumps(self.record()), encoding="utf-8")
            self.assertEqual([record["date"] for record in load_saved(Path(folder))], ["2026-11-10"])
            (Path(folder) / "2026-11-09.json").write_text(json.dumps(self.record()), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_saved(Path(folder))
            (Path(folder) / "2026-11-09.json").write_text("{", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_saved(Path(folder))


class DeployInspectionTests(unittest.TestCase):
    """公開前の検査。許可した一式、所定の暗号形式、合成でないデータだけを通す。"""

    PASSPHRASE = "test-passphrase-for-inspection"
    TODAY = date(2026, 11, 11)

    def make(self, folder, is_sample=False, passphrase=None, records=None, change=None):
        from pathlib import Path
        from pipeline.config import SCHEMA_VERSION, SITE_DIR, STATIC_FILES, TIMEZONE_NAME
        folder = Path(folder)
        for name in STATIC_FILES:
            (folder / name).write_bytes((SITE_DIR / name).read_bytes())
        (folder / ".nojekyll").write_bytes(b"")
        dataset = {"schema": SCHEMA_VERSION, "timezone": TIMEZONE_NAME, "sample": is_sample,
                   "generated_at": "2026-11-11T08:00:00+09:00", "end": "2026-11-10",
                   "days": [build_record(DAY, pc(), None, [])] if records is None else records}
        for key, value in (change or {}).items():
            if value is None:
                dataset.pop(key)
            else:
                dataset[key] = value
        envelope = encrypt.encrypt(json.dumps(dataset).encode("utf-8"), passphrase or self.PASSPHRASE)
        envelope["sample"] = is_sample
        (folder / "data.enc.json").write_text(json.dumps(envelope), encoding="utf-8")
        return folder, envelope

    def rejected(self, folder):
        from pipeline.deploy import inspect
        with self.assertRaises(RuntimeError) as caught:
            inspect(folder, self.PASSPHRASE, self.TODAY)
        return str(caught.exception)

    def test_a_proper_build_passes(self):
        import tempfile
        from pipeline.deploy import inspect
        with tempfile.TemporaryDirectory() as folder:
            target, _ = self.make(folder)
            self.assertEqual(inspect(target, self.PASSPHRASE, self.TODAY), 1)

    def test_plaintext_json_is_rejected(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            target, _ = self.make(folder)
            plain = {"sample": False, "days": [build_record(DAY, pc(), None, [])]}
            (target / "data.enc.json").write_text(json.dumps(plain), encoding="utf-8")
            self.assertIn("公開できません", self.rejected(target))

    def test_unexpected_missing_and_nested_files_are_rejected(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            target, _ = self.make(folder)
            (target / "2026-11-10.json").write_text("{}", encoding="utf-8")
            self.assertIn("想定外", self.rejected(target))
        with tempfile.TemporaryDirectory() as folder:
            target, _ = self.make(folder)
            (target / "robots.txt").unlink()
            self.assertIn("不足", self.rejected(target))
        with tempfile.TemporaryDirectory() as folder:
            target, _ = self.make(folder)
            (target / "days").mkdir()
            self.assertIn("ファイル以外", self.rejected(target))

    def test_sample_data_is_rejected_even_if_the_outer_flag_is_edited(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            target, _ = self.make(folder, is_sample=True)
            self.assertIn("合成データ", self.rejected(target))
        with tempfile.TemporaryDirectory() as folder:
            target, envelope = self.make(folder, is_sample=True)
            envelope["sample"] = False
            (target / "data.enc.json").write_text(json.dumps(envelope), encoding="utf-8")
            self.assertIn("合成データ", self.rejected(target))
        with tempfile.TemporaryDirectory() as folder:
            target, envelope = self.make(folder)
            del envelope["sample"]
            (target / "data.enc.json").write_text(json.dumps(envelope), encoding="utf-8")
            self.rejected(target)

    def test_weakened_or_foreign_envelopes_are_rejected(self):
        import tempfile
        for change in ({"iterations": 1000}, {"v": 2}, {"aad": "other"}, {"salt": "AAAA"}, {"extra": 1}):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as folder:
                target, envelope = self.make(folder)
                envelope.update(change)
                (target / "data.enc.json").write_text(json.dumps(envelope), encoding="utf-8")
                self.rejected(target)

    def test_unexpected_or_malformed_top_level_items_are_rejected(self):
        import tempfile
        for change in ({"extra": 1}, {"end": None}, {"generated_at": None}, {"end": "2026-02-30"},
                       {"end": 20261110}, {"generated_at": "2026-11-11T08:00:00"},
                       {"generated_at": "2026-11-11T08:00:00+00:00"}):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as folder:
                target, _ = self.make(folder, change=change)
                self.rejected(target)

    def test_other_passphrase_modified_page_and_invalid_records_are_rejected(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            target, _ = self.make(folder, passphrase="another-passphrase-entirely")
            self.assertIn("復号できません", self.rejected(target))
        with tempfile.TemporaryDirectory() as folder:
            target, _ = self.make(folder)
            with open(target / "app.js", "ab") as stream:
                stream.write(b"\n// changed after build\n")
            self.assertIn("site/ と一致しません", self.rejected(target))
        with tempfile.TemporaryDirectory() as folder:
            future = build_record(self.TODAY, pc(), None, [])
            target, _ = self.make(folder, records=[future])
            self.assertIn("検証を通りません", self.rejected(target))


class PassphraseNormalizationTests(unittest.TestCase):
    def test_edges_are_trimmed_the_same_way_as_the_browser(self):
        self.assertEqual(encrypt.normalize("﻿ 合言葉 abc　﻿"), "合言葉 abc")
        self.assertEqual(encrypt.normalize("abc\x85 "), "abc")
        self.assertEqual(encrypt.normalize("a﻿b"), "a﻿b")

    def test_browser_uses_the_same_character_list(self):
        import re
        from pipeline.config import SITE_DIR
        source = (SITE_DIR / "app.js").read_text(encoding="utf-8")
        edge = re.search(r"const EDGE = '([^']*)';", source).group(1)
        pattern = re.compile(f"[{edge.encode('ascii').decode('unicode_escape')}]")
        browser = {chr(code) for code in range(0x110000) if pattern.fullmatch(chr(code))}
        self.assertEqual(browser, set(encrypt.EDGE_CHARS))

    def test_browser_checks_the_same_envelope_and_schema(self):
        # 画面が封筒を確かめる固定値（ENVELOPE）とスキーマが、Python 側と同じであること
        import re
        from pipeline.config import SCHEMA_VERSION, SITE_DIR
        source = (SITE_DIR / "app.js").read_text(encoding="utf-8")
        body = re.search(r"const ENVELOPE = \{([^}]*)\};", source).group(1)
        browser = {}
        for key, value in re.findall(r"(\w+): ('[^']*'|\d+)", body):
            browser[key] = value.strip("'") if value.startswith("'") else int(value)
        envelope = encrypt.encrypt(b"{}", "synthetic passphrase", iterations=1)
        envelope.update(iterations=encrypt.ITERATIONS)
        expected = {key: value for key, value in envelope.items() if key not in ("salt", "iv", "data")}
        self.assertEqual(browser, expected)
        self.assertEqual(int(re.search(r"const SCHEMA = (\d+);", source).group(1)), SCHEMA_VERSION)


class SampleTests(unittest.TestCase):
    def test_sample_is_deterministic_and_valid(self):
        first = sample.generate(date(2026, 11, 11))
        self.assertEqual(first, sample.generate(date(2026, 11, 11)))
        self.assertEqual(len(first), 29)   # 睡眠もPCも分からない1日は記録しない
        self.assertEqual(first[-1]["date"], "2026-11-10")
        self.assertEqual({record["pc"]["state"] for record in first if "pc" in record}, {"ok", "caution"})
        self.assertTrue(any("pc" not in record for record in first))
        self.assertTrue(any("sleep" not in record for record in first))


class ReviewRegressionTests(unittest.TestCase):
    """2026-11-22 のレビュー指摘の再発防止（合成データのみ）。"""

    def test_broken_activitywarch_output_is_not_taken_as_no_record(self):
        # 2026-11-29 レビュー：負の秒数を「記録なし」として None にすると、保存済みの日が消える
        zero = dict(active_seconds=0, not_afk_seconds=0, afk_seconds=0, window_seconds=0, unknown_seconds=86400,
                    longest_not_afk_seconds=0, apps=[], hours=[0.0] * 24, spans=[])
        self.assertIsNone(build_record(DAY, pc(**zero), None, []))   # 正しく0秒の日は従来どおり記録しない
        with self.assertRaises(ValueError):
            build_record(DAY, pc(**{**zero, "active_seconds": -60, "not_afk_seconds": -60}), None, [])

    def test_deploy_git_does_not_wait_for_prompt_or_forever(self):
        import subprocess
        from unittest.mock import patch
        from pipeline import deploy
        with patch.object(deploy.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 1)) as run:
            with self.assertRaises(RuntimeError):
                deploy.git("ls-remote", cwd=".")
        self.assertEqual(run.call_args.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(run.call_args.kwargs["timeout"], deploy.GIT_TIMEOUT_SECONDS)

    def test_corrupt_saved_day_is_not_mistaken_for_empty_and_is_kept(self):
        import tempfile
        from datetime import timedelta
        from pathlib import Path
        from unittest.mock import patch
        from pipeline import build
        from pipeline.merge import refresh
        corrupt = {"date": DAY.isoformat(), "pc": {**build_record(DAY, pc(), None, [])["pc"],
                                                    "active": -60, "not_afk": -60, "afk": 0}}
        with self.assertRaises(ValueError):
            refresh(corrupt)
        legacy_empty = {"date": DAY.isoformat(), "pc": {**build_record(DAY, pc(), None, [])["pc"],
                                                         "state": "partial", "active": 0, "not_afk": 0, "afk": 0,
                                                         "unknown": 86400}}
        self.assertIsNone(refresh(legacy_empty))   # 正しい形式で0秒の日は従来どおり記録しない
        with self.assertRaises(ValueError):
            refresh({"date": DAY.isoformat(), "sleep": {"state": "confirmed", "segments": [], "lower": -5}})
        # 旧版の欠測ラベルでも、外す前に値を確かめる（負の睡眠時間・壊れたPC・値の入った未取得）
        legacy_pc = {**build_record(DAY, pc(), None, [])["pc"], "unknown": 86400}
        for broken in ({"sleep": {"state": "none", "segments": [], "lower": -5}},
                       {"sleep": {"state": "unsynced", "segments": [], "in_bed": -30}},
                       {"pc": {**legacy_pc, "state": "none", "active": 0, "not_afk": -60, "afk": 0}},
                       {"pc": {**legacy_pc, "state": "none", "unknown": -1}},
                       {"pc": {"state": "missing", "segments": [], "active": -60}},
                       {"pc": {"state": "none", "segments": []}},
                       # 稼働秒数の入った旧版の「記録なし」と、空の日として消す前の項目の崩れ（2026-11-29 レビュー）
                       {"pc": {**legacy_pc, "state": "none"}},
                       {"pc": {**legacy_pc, "state": "none", "active": 0, "not_afk": 0, "afk": 0}, "steps": -1},
                       {"pc": {**legacy_pc, "state": "none", "active": 0, "not_afk": 0, "afk": 0}, "memo": "x"},
                       {"pc": {**legacy_pc, "state": "none", "active": 0, "not_afk": 0, "afk": 0}, "warnings": "x"}):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                refresh({"date": DAY.isoformat(), **broken})
        with self.assertRaises(ValueError):   # 日付の形式が崩れた空の日も消さない
            refresh({"date": "2026-1-5", "pc": {**legacy_pc, "state": "none", "active": 0, "not_afk": 0, "afk": 0}})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "days"
            root.mkdir()
            original = json.dumps(corrupt, ensure_ascii=False)
            (root / f"{DAY}.json").write_text(original, encoding="utf-8")
            later = DAY + timedelta(days=30)   # 再収集期間の外
            with (patch.object(build, "DAYS_DIR", root),
                  patch.object(build.collect_pc, "collect", return_value={}),
                  patch.object(build.collect_sleep, "collect", return_value=({}, []))):
                with self.assertRaises(ValueError):
                    build.collect_records([later - timedelta(days=1)], {}, later)
            self.assertEqual((root / f"{DAY}.json").read_text(encoding="utf-8"), original)
        # まだ終わっていない日の空のファイルも、消さずに止める（2026-11-29 レビュー）
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "days"
            root.mkdir()
            empty = json.dumps({"date": DAY.isoformat(),
                                "pc": {**legacy_pc, "state": "none", "active": 0, "not_afk": 0, "afk": 0}})
            (root / f"{DAY}.json").write_text(empty, encoding="utf-8")
            with (patch.object(build, "DAYS_DIR", root),
                  patch.object(build.collect_pc, "collect", return_value={}),
                  patch.object(build.collect_sleep, "collect", return_value=({}, []))):
                with self.assertRaises(ValueError):
                    build.collect_records([DAY - timedelta(days=1)], {}, DAY)
            self.assertEqual((root / f"{DAY}.json").read_text(encoding="utf-8"), empty)

    def test_failed_second_deletion_restores_the_first(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from pipeline.build import publish_staging, remove_tree, restore_previous
        with tempfile.TemporaryDirectory() as folder:
            staging, target = Path(folder) / "days.tmp", Path(folder) / "days"
            staging.mkdir()
            target.mkdir()
            for name in ("2026-11-09.json", "2026-11-10.json", "keep.json"):
                (target / name).write_text(name, encoding="utf-8")
            replace = os.replace

            def locked_second(source, destination):
                if Path(source).name == "2026-11-10.json" and Path(destination).parent.name == ".removed":
                    raise PermissionError("合成したファイルロック")
                replace(source, destination)

            with patch("pipeline.build.os.replace", side_effect=locked_second):
                with self.assertRaises(PermissionError):
                    publish_staging(staging, target, remove_extra=False, remove=["2026-11-09.json", "2026-11-10.json"])
            self.assertEqual(sorted(path.name for path in target.iterdir()),
                             ["2026-11-09.json", "2026-11-10.json", "keep.json"])
            self.assertFalse((staging / ".pending").exists())
            restore_previous(staging, target)   # 復旧済みなので何もしない
            remove_tree(staging)   # 次のビルドは一時フォルダを作り直してから再試行する
            staging.mkdir()
            publish_staging(staging, target, remove_extra=False, remove=["2026-11-09.json", "2026-11-10.json"])
            self.assertEqual(sorted(path.name for path in target.iterdir()), ["keep.json"])

    def test_session_verdict_column_is_checked_only_inside_the_period(self):
        def rich(value):
            return {"type": "rich_text", "rich_text": [{"plain_text": value}]}
        outside = {"properties": {"開始日時": rich("2026-10-01T22:00:00+09:00"), "終了日時": rich("2026-10-02T06:00:00+09:00")}}
        inside = {"properties": {"開始日時": rich("2026-11-09T22:00:00+09:00"), "終了日時": rich("2026-11-10T06:00:00+09:00")}}
        sessions, _ = parse_sessions([outside], [DAY])
        self.assertEqual(sessions, [])
        with self.assertRaises(CollectError):
            parse_sessions([inside], [DAY])

    def test_dataset_carries_the_last_built_day(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from pipeline import build
        today = date(2026, 11, 20)
        with tempfile.TemporaryDirectory() as folder, patch.object(build, "SAMPLE_DIST_DIR", Path(folder) / "out"):
            build.write_dist([build_record(DAY, pc(), None, [])], sample.PASSPHRASE, True, today)
            envelope = json.loads((Path(folder) / "out" / build.DATA_FILE).read_text(encoding="utf-8"))
        dataset = json.loads(encrypt.decrypt(envelope, sample.PASSPHRASE))
        self.assertEqual(dataset["end"], "2026-11-19")   # 記録の最終日（11/10）ではなく、ビルド対象の最終日


class FixturePrivacyTests(unittest.TestCase):
    """フィクスチャが実際の記録の写しになっていないこと（data/days/ がある端末でだけ確かめる）。

    失敗しても実際の値は表示しない。比べるのは睡眠の値の組と、日付・歩数の組だけ。
    """

    def test_fixtures_do_not_copy_saved_records(self):
        from pipeline.config import DAYS_DIR
        files = sorted(DAYS_DIR.glob("*.json")) if DAYS_DIR.is_dir() else []
        if not files:
            self.skipTest("data/days/ がないため照合しない")
        keys = ("bed", "wake", "night", "deep", "light", "rem")
        fixture = daily()
        fixture_sleep = tuple(fixture[key] for key in keys)
        copied = 0
        for path in files:
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            sleep = record.get("sleep") if isinstance(record, dict) else None
            if isinstance(sleep, dict):
                copied += tuple(sleep.get(key) for key in keys) == fixture_sleep
            if isinstance(record, dict) and record.get("date") == DAY.isoformat():
                copied += record.get("steps") == fixture["steps"]
        self.assertEqual(copied, 0, "テストのフィクスチャが実際の記録と一致しています（値は表示しません）")


if __name__ == "__main__":
    unittest.main()
