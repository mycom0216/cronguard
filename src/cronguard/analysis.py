"""24시간x60분 실행 히트맵과 규칙 판정(CG001~CG005), 분산 오프셋 제안."""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass, field

from .parser import Job

SEV = {"low": 0, "medium": 1, "high": 2}


def fmt_time(t: int) -> str:
    return f"{t // 60:02d}:{t % 60:02d}"


@dataclass
class Finding:
    rule: str
    severity: str
    title: str
    detail: str
    lines: list = field(default_factory=list)


@dataclass
class Suggestion:
    line_no: int
    command: str
    original: str
    suggested: str
    shift_min: int


@dataclass
class Result:
    jobs: list
    heat: list
    findings: list
    suggestions: list
    errors: list
    skipped: list
    stats: dict


def _minute_field(minutes: list[int]) -> str:
    if len(minutes) == 1:
        return str(minutes[0])
    if len(minutes) > 2:
        step = minutes[1] - minutes[0]
        if all(b - a == step for a, b in zip(minutes, minutes[1:])):
            return f"{minutes[0]}-{minutes[-1]}/{step}"
    return ",".join(str(m) for m in minutes)


def _shifted_schedule(job: Job, d: int) -> str:
    f = list(job.fields)
    f[0] = _minute_field(sorted(m + d for m in job.minutes))
    return " ".join(f)


def _suggest(jobs, runs, heat, involved, herd, max_shift):
    # 제안은 원본 시작 히트맵을 수정하지 않는다. 별도 배열에서 현재 작업의 시작을 먼저 빼고 후보 분으로 옮겼을 때 최대 부하가 실제로 줄어드는지 비교한다.
    work = list(heat)
    out: list[Suggestion] = []
    by_line = {j.line_no: j for j in jobs}
    for ln in sorted(involved):
        job = by_line[ln]
        own = runs[ln]
        cur = max(work[r] for r in own)
        if cur < herd:
            continue
        for r in own:
            work[r] -= 1
        best = None
        for d in range(1, max_shift + 1):
            # 분 필드만 바꾸는 제안이다. 후보가 59분을 넘으면 시 필드까지 바꿔야 하므로 여기서 탐색을 멈춰 원래의 시간 조건을 유지한다.
            if max(job.minutes) + d > 59:
                break
            slots = [r + d for r in own]
            key = (max(work[s] for s in slots) + 1, sum(work[s] for s in slots), d)
            if best is None or key < best[0]:
                best = (key, d)
        if best is not None and best[0][0] < cur:
            d = best[1]
            for r in own:
                work[r + d] += 1
            out.append(Suggestion(ln, job.command, job.schedule,
                                  _shifted_schedule(job, d), d))
        else:
            for r in own:
                work[r] += 1
    return out, work


# 크론 일정 비교 대상은 각 작업의 실행 시작 시각입니다. 같은 분에 몰린다는 표시는 실행 시간이 겹친다는 실측값은 아닙니다.
# 실제 부하를 판단할 때는 작업 소요 시간과 배포 환경의 시간대도 별도로 확인하세요.
def analyze(jobs: list[Job], dow: int | None = None, herd: int = 3,
            concurrency: int = 4, max_shift: int = 14,
            errors: list | None = None, skipped: list | None = None) -> Result:
    runs = {j.line_no: j.runs(dow) for j in jobs}
    active = [j for j in jobs if runs[j.line_no]]
    heat = [0] * 1440
    slot_jobs: dict[int, list[int]] = defaultdict(list)
    for j in active:
        for r in runs[j.line_no]:
            heat[r] += 1
            slot_jobs[r].append(j.line_no)
    by_line = {j.line_no: j for j in jobs}
    findings: list[Finding] = []

    # CG001 동일 분 동시 시작
    groups: dict[tuple, list[int]] = defaultdict(list)
    for s, lines in slot_jobs.items():
        if len(lines) >= herd:
            groups[tuple(sorted(lines))].append(s)
    involved: set[int] = set()
    for lines, times in groups.items():
        times.sort()
        shown = ", ".join(fmt_time(t) for t in times[:5])
        more = f" 외 {len(times) - 5}곳" if len(times) > 5 else ""
        sev = "high" if len(lines) >= 2 * herd else "medium"
        findings.append(Finding(
            "CG001", sev, f"같은 분에 {len(lines)}개 작업 동시 시작",
            f"시각: {shown}{more} / 작업: " + ", ".join(by_line[l].label for l in lines),
            list(lines)))
        involved.update(lines)

    # CG002 정각(:00) 편중
    if len(active) >= 4:
        n0 = sum(1 for j in active if 0 in j.minutes)
        share = n0 / len(active)
        if share >= 0.5:
            findings.append(Finding(
                "CG002", "medium", "정각(:00) 편중",
                f"{len(active)}개 작업 중 {n0}개({share:.0%})가 매시 0분에 실행됩니다.",
                [j.line_no for j in active if 0 in j.minutes]))

    # CG003 자기 자신과 겹침 (소요시간 주석이 있는 작업만)
    # Split each repeated interval into whole daily cycles and at most
    # two contiguous partial ranges. This keeps long jobs exact without
    # iterating over every minute of their running time.
    load_change = [0] * 1441
    whole_day_load = 0
    for j in active:
        r = runs[j.line_no]
        span = j.dur_min or 1
        # 하루 이상 걸리는 작업은 24시간을 통째로 차지하는 몫과 남은 구간을 따로 계산한다. 남은 구간은 차이 배열에 시작 +1과 종료 -1을 쓰고, 자정을 지나면 0분부터 이어 붙인다.
        whole_days, remainder = divmod(span, 1440)
        whole_day_load += whole_days * len(r)
        if remainder:
            for t in r:
                end = t + remainder
                load_change[t] += 1
                load_change[min(end, 1440)] -= 1
                if end > 1440:
                    load_change[0] += 1
                    load_change[end - 1440] -= 1
        if j.dur_min is None:
            continue
        if len(r) == 1:
            gap = 1440
        else:
            gap = min(min(b - a for a, b in zip(r, r[1:])), r[0] + 1440 - r[-1])
        if gap < j.dur_min:
            findings.append(Finding(
                "CG003", "high", "같은 작업이 이전 실행과 겹침",
                f"{j.label}: 실행 간격 최소 {gap}분 < 예상 소요 {j.dur_min}분", [j.line_no]))

    # CG004 동시 실행 피크
    load = []
    # 차이 배열은 각 분에 몇 개가 시작하고 끝났는지만 저장한다. 이를 시간순으로 누적해야 그 분에 실제로 겹쳐 실행되는 작업 수가 나온다. heat의 같은 분 시작 수와는 다른 지표다.
    running_load = whole_day_load
    for change in load_change[:1440]:
        running_load += change
        load.append(running_load)
    peak_load = max(load) if active else 0
    peak_load_t = load.index(peak_load) if active else None
    if peak_load >= concurrency:
        running = [j.line_no for j in active
                   if any((peak_load_t - t) % 1440 < (j.dur_min or 1) for t in runs[j.line_no])]
        over = sum(1 for v in load if v >= concurrency)
        sev = "high" if peak_load >= 2 * concurrency else "medium"
        findings.append(Finding(
            "CG004", sev, f"동시 실행 피크 {peak_load}개",
            f"{fmt_time(peak_load_t)}에 {peak_load}개 동시 실행, 임계값({concurrency}) 이상인 분 {over}개",
            running))

    # CG005 소요시간 주석 누락
    nodur = [j for j in active if j.dur_min is None]
    if nodur:
        findings.append(Finding(
            "CG005", "low", "소요시간 주석 없음",
            f"{len(nodur)}개 작업에 `# dur=` 가 없어 CG003/CG004에서 소요 1분으로 가정했습니다.",
            [j.line_no for j in nodur]))

    findings.sort(key=lambda f: (-SEV[f.severity], f.rule))
    suggestions, work = _suggest(active, runs, heat, involved, herd, max_shift) \
        if involved else ([], list(heat))

    peak = max(heat) if active else 0
    stats = {
        "jobs": len(jobs), "active_jobs": len(active),
        "runs_per_day": sum(heat),
        "peak_starts": peak,
        "peak_starts_time": fmt_time(heat.index(peak)) if peak else None,
        "peak_starts_after_suggestions": max(work) if active else 0,
        "peak_concurrent": peak_load,
        "peak_concurrent_time": fmt_time(peak_load_t) if peak_load_t is not None else None,
        "dow": dow,
        "calendar_restricted_jobs": sum(1 for j in active if j.calendar_restricted),
    }
    return Result(jobs, heat, findings, suggestions, errors or [], skipped or [], stats)


def max_severity(result: Result) -> str | None:
    if not result.findings:
        return None
    return max((f.severity for f in result.findings), key=lambda s: SEV[s])
