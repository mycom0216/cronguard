"""crontab 파서: 5필드(범위/스텝/리스트/이름), @매크로, `# dur=10m` 소요시간 주석."""
from __future__ import annotations
import re
from dataclasses import dataclass

MACROS = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
}
DOW_NAMES = {n: i for i, n in enumerate("sun mon tue wed thu fri sat".split())}
MONTH_NAMES = {n: i + 1 for i, n in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split())}

_ENV = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*=")
_DUR = re.compile(r"#.*?\bdur\s*=\s*(\d+)\s*([smhSMH]?)")


class CronParseError(ValueError):
    pass


def _val(token: str, names: dict | None) -> int:
    t = token.lower()
    if names and t in names:
        return names[t]
    if t.isascii() and t.isdecimal():
        # Field values and steps are small integers. Avoid raw conversion errors
        # from Python's integer digit limit on malformed cron input.
        digits = t.lstrip("0") or "0"
        if len(digits) <= 9:
            return int(digits)
    raise CronParseError(f"잘못된 값: {token!r}")


# cron의 한 필드를 가능한 정수 집합으로 펼친다. 예를 들어 쉼표는 선택 항목의 합집합이고 슬래시 뒤의 간격은 지정 범위 안에서만 적용된다.
def parse_field(spec: str, lo: int, hi: int, names: dict | None = None) -> frozenset[int]:
    values: set[int] = set()
    for part in spec.split(","):
        if not part:
            raise CronParseError(f"빈 항목: {spec!r}")
        step = 1
        base = part
        if "/" in part:
            base, s = part.split("/", 1)
            step = _val(s, None)
            if step == 0:
                raise CronParseError(f"잘못된 스텝: {part!r}")
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            a, b = base.split("-", 1)
            start, end = _val(a, names), _val(b, names)
        else:
            start = _val(base, names)
            end = hi if "/" in part else start
        if start < lo or end > hi or start > end:
            raise CronParseError(f"범위 밖 값: {part!r} (허용 {lo}-{hi})")
        values.update(range(start, end + 1, step))
    return frozenset(values)


# 예상 실행 시간은 시작 시각과 다른 정보다. 초 단위를 분 단위 분석에 맞추어 올림하고, 메타데이터를 읽을 수 없으면 실행 시간 추정이 필요한 규칙에서 구분할 수 있게 None을 반환한다.
def parse_duration(text: str) -> int | None:
    """`# dur=10m` / `dur=2h` / `dur=30s`(올림, 최소 1분) -> 분. 없으면 None."""
    m = _DUR.search(text)
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2).lower()
    if unit == "s":
        n = -(-n // 60)
    elif unit == "h":
        n *= 60
    return max(n, 1)


@dataclass(frozen=True)
class Job:
    line_no: int
    fields: tuple
    command: str
    dur_min: int | None
    minutes: frozenset
    hours: frozenset
    dows: frozenset
    calendar_restricted: bool

    @property
    def schedule(self) -> str:
        return " ".join(self.fields)

    @property
    def label(self) -> str:
        cmd = self.command if len(self.command) <= 28 else self.command[:27] + "…"
        return f"L{self.line_no} {cmd}"

    def runs(self, dow: int | None = None) -> list[int]:
        """분석 대상 하루의 실행 시각(0~1439, 자정 기준 분). dow=None이면 요일 무시."""
        if dow is not None and dow not in self.dows:
            return []
        return sorted(h * 60 + m for h in self.hours for m in self.minutes)


@dataclass
class ParseResult:
    jobs: list
    errors: list    # (line_no, message)
    skipped: list   # (line_no, reason)


# 줄 번호가 유지되어야 보고서에서 원본을 찾을 수 있다. 각 줄을 독립적으로 읽고 분석 불가한 형식과 실제 구문 오류를 따로 모아 나머지 작업은 계속 분석한다.
def parse_crontab(text: str) -> ParseResult:
    jobs: list[Job] = []
    errors: list[tuple[int, str]] = []
    skipped: list[tuple[int, str]] = []
    pending_dur: int | None = None
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            d = parse_duration(line)
            if d is not None:
                pending_dur = d
            continue
        if _ENV.match(line):
            skipped.append((no, "환경변수 설정"))
            continue
        if line.startswith("@"):
            parts = line.split(None, 1)
            macro = parts[0].lower()
            if macro == "@reboot":
                skipped.append((no, "@reboot (시각 기반 분석 제외)"))
                pending_dur = None
                continue
            if macro not in MACROS:
                errors.append((no, f"알 수 없는 매크로 {parts[0]}"))
                pending_dur = None
                continue
            if len(parts) < 2:
                errors.append((no, "명령이 없습니다"))
                pending_dur = None
                continue
            fields, cmd = MACROS[macro].split(), parts[1]
        else:
            parts = line.split(None, 5)
            if len(parts) < 6:
                errors.append((no, "필드 5개와 명령이 필요합니다"))
                pending_dur = None
                continue
            fields, cmd = parts[:5], parts[5]
        try:
            minutes = parse_field(fields[0], 0, 59)
            hours = parse_field(fields[1], 0, 23)
            parse_field(fields[2], 1, 31)
            parse_field(fields[3], 1, 12, MONTH_NAMES)
            dows = frozenset(d % 7 for d in parse_field(fields[4], 0, 7, DOW_NAMES))
        except CronParseError as e:
            errors.append((no, str(e)))
            pending_dur = None
            continue
        inline = parse_duration(cmd)
        dur = inline if inline is not None else pending_dur
        pending_dur = None
        jobs.append(Job(
            line_no=no, fields=tuple(fields), command=cmd, dur_min=dur,
            minutes=minutes, hours=hours, dows=dows,
            calendar_restricted=(fields[2] != "*" or fields[3] != "*"),
        ))
    return ParseResult(jobs, errors, skipped)
