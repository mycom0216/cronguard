"""마크다운/JSON 리포트."""
from __future__ import annotations
import json
from dataclasses import asdict

from .analysis import Result

SEV_LABEL = {"high": "HIGH", "medium": "MEDIUM", "low": "LOW"}


def _cell(v: int) -> str:
    return " " if v == 0 else "." if v == 1 else ":" if v == 2 else "*" if v <= 4 else "#"


# 1440개 값을 24행으로 분리해 시간과 분으로 읽게 한다. 이 표는 시작 횟수이며, 실행 시간이 겹친 동시 실행 수는 별도 규칙·통계에 있다.
def heatmap_text(heat: list[int]) -> str:
    lines = []
    for h in range(24):
        row = heat[h * 60:(h + 1) * 60]
        lines.append(f"{h:02d} |" + "".join(_cell(v) for v in row) + "|")
    return "\n".join(lines)


def to_json(result: Result) -> str:
    hourly = [sum(result.heat[h * 60:(h + 1) * 60]) for h in range(24)]
    data = {
        "stats": result.stats,
        "hourly_runs": hourly,
        "findings": [asdict(f) for f in result.findings],
        "suggestions": [asdict(s) for s in result.suggestions],
        "errors": [{"line": n, "message": m} for n, m in result.errors],
        "skipped": [{"line": n, "reason": r} for n, r in result.skipped],
    }
    return json.dumps(data, ensure_ascii=False, indent=2)


def to_markdown(result: Result) -> str:
    s = result.stats
    out = ["# CronGuard 리포트", ""]
    dow = "요일 무시(모든 작업)" if s["dow"] is None else f"요일={s['dow']} (0=일)"
    out += [
        "## 요약", "",
        "| 항목 | 값 |", "|---|---|",
        f"| 분석 대상 | {dow} |",
        f"| 작업 수(실행 대상/전체) | {s['active_jobs']} / {s['jobs']} |",
        f"| 하루 실행 횟수 | {s['runs_per_day']} |",
        f"| 분당 최대 동시 시작 | {s['peak_starts']} ({s['peak_starts_time'] or '-'}) |",
        f"| 제안 적용 후 최대 동시 시작 | {s['peak_starts_after_suggestions']} |",
        f"| 최대 동시 실행 | {s['peak_concurrent']} ({s['peak_concurrent_time'] or '-'}) |",
        f"| 발견 항목 | {len(result.findings)} |", "",
        "## 실행 히트맵 (행=시, 열=분 0~59)", "",
        "```", heatmap_text(result.heat), "```",
        "범례: 공백=0, `.`=1, `:`=2, `*`=3~4, `#`=5+", "",
        "## 발견 항목", "",
    ]
    if result.findings:
        out += ["| 규칙 | 심각도 | 제목 | 상세 |", "|---|---|---|---|"]
        for f in result.findings:
            out.append(f"| {f.rule} | {SEV_LABEL[f.severity]} | {f.title} | {f.detail} |")
    else:
        out.append("문제 없음")
    out += ["", "## 분산 제안", ""]
    if result.suggestions:
        out += ["| 줄 | 명령 | 기존 | 제안 | 이동 |", "|---|---|---|---|---|"]
        for g in result.suggestions:
            cmd = g.command if len(g.command) <= 30 else g.command[:29] + "…"
            out.append(f"| {g.line_no} | `{cmd}` | `{g.original}` | `{g.suggested}` | +{g.shift_min}분 |")
    else:
        out.append("제안 없음")
    if result.errors:
        out += ["", "## 파싱 오류", ""] + [f"- 줄 {n}: {m}" for n, m in result.errors]
    if result.skipped:
        out += ["", "## 분석 제외", ""] + [f"- 줄 {n}: {r}" for n, r in result.skipped]
    if s["calendar_restricted_jobs"]:
        out += ["", f"> 주의: {s['calendar_restricted_jobs']}개 작업은 일/월 필드가 제한되어 있으나 "
                    "모두 분석 대상 날에 실행되는 것으로 가정했습니다."]
    return "\n".join(out) + "\n"
