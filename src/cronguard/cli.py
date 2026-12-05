"""CLI: cronguard check FILE [--format md|json] [--fail-on low|medium|high]
종료코드: 0 정상, 1 --fail-on 기준 이상 발견, 2 입력/파싱 오류."""
from __future__ import annotations
import argparse
import sys

from .analysis import SEV, analyze, max_severity
from .parser import parse_crontab
from .report import to_json, to_markdown


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="cronguard")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="crontab 파일 분석")
    c.add_argument("file")
    c.add_argument("--format", choices=["md", "json"], default="md")
    c.add_argument("--fail-on", choices=list(SEV), default=None)
    c.add_argument("--dow", type=int, choices=range(7), default=None,
                   help="분석할 요일(0=일). 생략하면 요일 무시")
    c.add_argument("--herd", type=int, default=3, help="동시 시작 임계값(기본 3)")
    c.add_argument("--concurrency", type=int, default=4, help="동시 실행 임계값(기본 4)")
    c.add_argument("--max-shift", type=int, default=14, help="제안 최대 이동 분(기본 14)")
    args = p.parse_args(argv)

    try:
        with open(args.file, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as e:
        print(f"파일을 읽을 수 없습니다: {e}", file=sys.stderr)
        return 2
    parsed = parse_crontab(text)
    result = analyze(parsed.jobs, dow=args.dow, herd=args.herd,
                     concurrency=args.concurrency, max_shift=args.max_shift,
                     errors=parsed.errors, skipped=parsed.skipped)
    print(to_json(result) if args.format == "json" else to_markdown(result))
    # 일부 줄에 파싱 오류가 있어도 분석 결과는 먼저 출력한다. 이 뒤에서 별도 오류 코드를 반환하므로 형식 오류와 심각도 임계값 초과를 자동화에서 구분할 수 있다.
    if parsed.errors:
        return 2
    top = max_severity(result)
    if args.fail_on and top and SEV[top] >= SEV[args.fail_on]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
