import io
import json
import sys
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cronguard.analysis import analyze
from cronguard.cli import main
from cronguard.parser import CronParseError, parse_crontab, parse_duration, parse_field
from cronguard.report import to_json, to_markdown

SAMPLES = ROOT / "samples"


def run(text, **kw):
    p = parse_crontab(text)
    return analyze(p.jobs, errors=p.errors, skipped=p.skipped, **kw)


def rules(result):
    return {f.rule for f in result.findings}


class TestDailyLoad(unittest.TestCase):
    # 자정을 넘는 실행도 다음 요일의 자원을 점유한다. 하루씩 독립 계산하면 빠뜨리기 쉬운 경계다.
    def test_multiday_load_and_midnight_wrap(self):
        report = run("30 23 * * * job # dur=1500m", concurrency=2)
        overlap = next(f for f in report.findings if f.rule == "CG004")
        self.assertIn("2개", overlap.title)
        self.assertIn("00:00", overlap.detail)
        self.assertIn("60개", overlap.detail)


class TestParser(unittest.TestCase):
    def test_field_star_step_range_list(self):
        self.assertEqual(len(parse_field("*", 0, 59)), 60)
        self.assertEqual(parse_field("*/15", 0, 59), frozenset({0, 15, 30, 45}))
        self.assertEqual(parse_field("1-5", 0, 59), frozenset({1, 2, 3, 4, 5}))
        self.assertEqual(parse_field("1-10/3", 0, 59), frozenset({1, 4, 7, 10}))
        self.assertEqual(parse_field("5,10,20", 0, 59), frozenset({5, 10, 20}))
        self.assertEqual(parse_field("10/20", 0, 59), frozenset({10, 30, 50}))

    def test_field_names(self):
        from cronguard.parser import DOW_NAMES
        self.assertEqual(parse_field("mon-fri", 0, 7, DOW_NAMES), frozenset({1, 2, 3, 4, 5}))

    def test_field_invalid(self):
        for bad in ("60", "*/0", "5-1", "a", "1,,2", ""):
            with self.assertRaises(CronParseError, msg=bad):
                parse_field(bad, 0, 59)

    # 한 줄의 잘못된 간격이 전체 검사를 중단시키지 않아야 한다. 오류 위치와 유효 작업 보존을 함께 본다.
    def test_non_ascii_step_reports_line_and_keeps_valid_jobs(self):
        r = parse_crontab("*/² 1 * * * a\n0 1 * * * b\n")
        self.assertEqual([n for n, _ in r.errors], [1])
        self.assertEqual(len(r.jobs), 1)

    def test_overlong_step_reports_a_parse_error(self):
        with self.assertRaises(CronParseError):
            parse_field("*/" + "9" * 5000, 0, 59)

    def test_macros(self):
        r = parse_crontab("@daily a\n@hourly b\n@weekly c\n@monthly d\n@yearly e\n")
        self.assertEqual([j.schedule for j in r.jobs],
                         ["0 0 * * *", "0 * * * *", "0 0 * * 0", "0 0 1 * *", "0 0 1 1 *"])
        self.assertEqual(r.errors, [])

    def test_reboot_skipped_unknown_macro_error(self):
        r = parse_crontab("@reboot x\n@sometimes y\n")
        self.assertEqual(len(r.skipped), 1)
        self.assertEqual(len(r.errors), 1)

    def test_env_comments_blank_skipped(self):
        r = parse_crontab("MAILTO=a@b.c\n\n# note\n0 1 * * * job\n")
        self.assertEqual(len(r.jobs), 1)
        self.assertEqual(r.skipped[0][1], "환경변수 설정")

    def test_bad_lines_reported_with_line_no(self):
        r = parse_crontab("0 1 * * *\n99 1 * * * job\n0 1 * * * ok\n")
        self.assertEqual([n for n, _ in r.errors], [1, 2])
        self.assertEqual(len(r.jobs), 1)

    def test_duration_variants(self):
        self.assertEqual(parse_duration("# dur=10m"), 10)
        self.assertEqual(parse_duration("# dur=2h"), 120)
        self.assertEqual(parse_duration("# dur=30s"), 1)
        self.assertEqual(parse_duration("# dur=90s"), 2)
        self.assertEqual(parse_duration("# dur=7"), 7)
        self.assertIsNone(parse_duration("# nothing"))

    def test_duration_prev_line_and_inline(self):
        r = parse_crontab("# dur=5m\n0 1 * * * a\n0 2 * * * b\n0 3 * * * c # dur=1h\n")
        self.assertEqual([j.dur_min for j in r.jobs], [5, None, 60])

    def test_runs_and_dow_filter(self):
        j = parse_crontab("30 6 * * 1-5 x\n").jobs[0]
        self.assertEqual(j.runs(), [6 * 60 + 30])
        self.assertEqual(j.runs(dow=0), [])
        self.assertEqual(j.runs(dow=3), [6 * 60 + 30])

    def test_dow_7_is_sunday(self):
        j = parse_crontab("0 0 * * 7 x\n").jobs[0]
        self.assertEqual(j.dows, frozenset({0}))


class TestRules(unittest.TestCase):
    def test_herd_detected_high(self):
        text = "".join(f"0 3 * * * job{i}\n" for i in range(6))
        r = run(text)
        f = next(f for f in r.findings if f.rule == "CG001")
        self.assertEqual(f.severity, "high")
        self.assertEqual(r.stats["peak_starts"], 6)

    def test_herd_medium_below_double(self):
        r = run("".join(f"0 3 * * * j{i}\n" for i in range(3)))
        self.assertEqual(next(f for f in r.findings if f.rule == "CG001").severity, "medium")

    def test_no_herd_when_staggered(self):
        r = run("1 3 * * * a\n2 3 * * * b\n3 3 * * * c\n")
        self.assertNotIn("CG001", rules(r))

    def test_top_of_hour_bias(self):
        r = run("0 1 * * * a\n0 2 * * * b\n0 3 * * * c\n5 4 * * * d\n")
        self.assertIn("CG002", rules(r))
        r2 = run("1 1 * * * a\n2 2 * * * b\n3 3 * * * c\n5 4 * * * d\n")
        self.assertNotIn("CG002", rules(r2))

    def test_self_overlap(self):
        r = run("# dur=10m\n*/5 * * * * slow\n")
        f = next(f for f in r.findings if f.rule == "CG003")
        self.assertEqual(f.severity, "high")
        self.assertIn("5분 < 예상 소요 10분", f.detail)

    def test_self_overlap_wraps_midnight(self):
        r = run("# dur=90m\n0 23 * * * a\n30 0 * * * b\n")
        self.assertNotIn("CG003", rules(r))  # 각 작업은 하루 1회라 간격 1440분
        r2 = run("# dur=90m\n0 23,0 * * * a\n")
        self.assertIn("CG003", rules(r2))

    def test_no_overlap_when_fits(self):
        r = run("# dur=3m\n*/5 * * * * a\n")
        self.assertNotIn("CG003", rules(r))

    def test_concurrency_peak(self):
        text = "".join(f"# dur=30m\n{i} 1 * * * j{i}\n" for i in range(5))
        r = run(text)
        f = next(f for f in r.findings if f.rule == "CG004")
        self.assertEqual(r.stats["peak_concurrent"], 5)
        self.assertEqual(f.severity, "medium")

    def test_missing_dur_low_finding(self):
        r = run("0 1 * * * a\n")
        self.assertEqual(next(f for f in r.findings if f.rule == "CG005").severity, "low")

    def test_dow_filter_excludes_jobs(self):
        r = run("0 1 * * 1 a\n0 1 * * 1 b\n0 1 * * 1 c\n", dow=0)
        self.assertEqual(r.stats["active_jobs"], 0)
        self.assertEqual(r.findings, [])

    def test_empty_input(self):
        r = run("")
        self.assertEqual(r.stats["runs_per_day"], 0)
        self.assertIsNone(r.stats["peak_starts_time"])

    def test_suggestions_reduce_peak(self):
        r = run("".join(f"0 3 * * * j{i}\n" for i in range(8)))
        self.assertTrue(r.suggestions)
        self.assertLess(r.stats["peak_starts_after_suggestions"], r.stats["peak_starts"])
        for s in r.suggestions:
            self.assertGreaterEqual(s.shift_min, 1)
            self.assertLessEqual(s.shift_min, 14)

    def test_suggested_schedule_is_valid_cron(self):
        r = run("# dur=1m\n*/5 * * * * a\n0 * * * * b\n0 * * * * c\n")
        for s in r.suggestions:
            p = parse_crontab(s.suggested + " x\n")
            self.assertEqual(p.errors, [], s.suggested)

    def test_no_shift_beyond_hour(self):
        r = run("59 3 * * * a\n59 3 * * * b\n59 3 * * * c\n", max_shift=14)
        self.assertEqual(r.suggestions, [])


class TestReportAndCli(unittest.TestCase):
    def test_json_valid(self):
        r = run("0 3 * * * a\n0 3 * * * b\n0 3 * * * c\n")
        d = json.loads(to_json(r))
        self.assertEqual(len(d["hourly_runs"]), 24)
        self.assertEqual(d["hourly_runs"][3], 3)
        self.assertIn("findings", d)

    def test_markdown_has_sections(self):
        md = to_markdown(run("0 3 * * * a\n"))
        for h in ("## 요약", "## 실행 히트맵", "## 발견 항목", "## 분산 제안"):
            self.assertIn(h, md)
        self.assertEqual(len([l for l in md.splitlines() if l[:3].strip().isdigit() and "|" in l]), 24)

    def _cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_cli_balanced_sample_passes_fail_on_high(self):
        code, out, _ = self._cli("check", str(SAMPLES / "01_balanced.crontab"), "--fail-on", "high")
        self.assertEqual(code, 0)
        self.assertNotIn("CG001", out)

    def test_cli_herd_sample_fails(self):
        code, _, _ = self._cli("check", str(SAMPLES / "02_herd.crontab"), "--fail-on", "high")
        self.assertEqual(code, 1)
        code, _, _ = self._cli("check", str(SAMPLES / "02_herd.crontab"))
        self.assertEqual(code, 0)

    def test_cli_overlap_sample(self):
        code, out, _ = self._cli("check", str(SAMPLES / "03_overlap.crontab"),
                                 "--format", "json", "--fail-on", "high")
        self.assertEqual(code, 1)
        self.assertIn("CG003", {f["rule"] for f in json.loads(out)["findings"]})

    def test_cli_missing_file_exit_2(self):
        code, _, err = self._cli("check", str(SAMPLES / "nope.crontab"))
        self.assertEqual(code, 2)
        self.assertIn("읽을 수 없습니다", err)

    def test_cli_parse_error_exit_2(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.crontab"
            p.write_text("99 * * * * x\n", encoding="utf-8")
            code, out, _ = self._cli("check", str(p))
        self.assertEqual(code, 2)
        self.assertIn("파싱 오류", out)


if __name__ == "__main__":
    unittest.main()
