# CronGuard

crontab 부하 집중·충돌 분석기. 표준 라이브러리만 사용(Python 3.10+).

crontab 파일을 읽어 하루 24시간 x 60분 실행 히트맵을 만들고, 정각 몰림·같은 분 동시 시작·작업 겹침을 규칙으로 판정한 뒤 분산 오프셋을 제안합니다.

## 실행
```powershell
$env:PYTHONPATH = "src"
python -m cronguard check samples/02_herd.crontab
python -m cronguard check samples/03_overlap.crontab --format json --fail-on high
python -I -m unittest discover -s tests
```

옵션: `--format md|json` · `--fail-on low|medium|high` · `--dow 0-6`(0=일, 생략 시 요일 무시) · `--herd 3` · `--concurrency 4` · `--max-shift 14`

종료코드: `0` 정상 · `1` `--fail-on` 기준 이상 발견 · `2` 파일 읽기/파싱 오류

## 소요시간 주석
겹침 분석을 하려면 작업 위나 같은 줄 끝에 `# dur=10m` (`s`/`m`/`h`, 초는 올림·최소 1분)을 적습니다.
```
# dur=20m
13 2 * * * /opt/jobs/db_backup.sh
```

## 규칙
| 규칙 | 심각도 | 내용 |
|---|---|---|
| CG001 | MEDIUM/HIGH | 같은 분에 N개 이상 시작 (기본 3, 2배 이상이면 HIGH) |
| CG002 | MEDIUM | 작업의 50% 이상이 매시 0분 실행 (작업 4개 이상일 때) |
| CG003 | HIGH | 실행 간격 < 예상 소요시간 (자기 자신과 겹침, 자정 경계 포함) |
| CG004 | MEDIUM/HIGH | 동시 실행 N개 이상 (기본 4, 2배 이상이면 HIGH) |
| CG005 | LOW | `dur` 주석 없음 (소요 1분으로 가정) |

## 알려진 한계
- 일(day-of-month)·월 필드는 해석만 하고 제한은 무시합니다. 모두 분석 대상 날에 실행된다고 가정합니다(리포트에 경고).
- 분산 제안은 분 필드만 +1~+14분 이동하고, 시(hour)가 바뀌는 이동은 하지 않습니다. 분 필드가 `*`인 작업은 제안 대상이 아닙니다.
- 제안 시뮬레이션은 시작 시각 기준이며, 소요시간으로 인한 동시 실행 변화(CG004)는 다시 계산하지 않습니다.
- `@reboot`은 시각 기반 분석에서 제외합니다. 시스템 crontab의 사용자 필드(6번째 필드)는 지원하지 않습니다.
- 서머타임·실제 실행 로그는 고려하지 않습니다.

문서: [docs/](docs/) (데이터 정의서: [docs/06_데이터정의서.md](docs/06_데이터정의서.md))
