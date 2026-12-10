# 가마 온도 기록 복구

[최종 보고서 PDF](docs/REPORT.pdf) · [같은 내용의 Markdown](docs/REPORT.md) · [AI 활용 기록](ai-log.md) · [평가 항목별 증빙](docs/CHECKLIST.md)

공통 HTTP 모듈이 바뀌면 Terraform이 게이트웨이와 수집기를 함께 갱신하도록 수정했다. 새 환경에서 재기동과 기존 온도 기록 보존을 확인했다. [추가 배포·부하 검증](evidence/gateway-update-recheck/README.md)

[실제 작동 화면 MP4](evidence/demo.mp4)는 로컬 대시보드를 연속으로 녹화한 영상이다. 가마와 소성 회차를 바꿔 조회하고, 빠진 15번 관측을 다시 보내 누락 표시가 1건에서 0건으로 바뀌는 과정을 담았다. [시연 설정](config/README.md) · [시연 요청 결과](evidence/demo-live-check.json)

도예 실습에서 소성이 끝난 뒤 온도 곡선을 되짚어 보는 상황을 가정한다. 수집 서버가 멈춘 동안에도 가상 센서는 시각·온도·순번을 기록한다. 서버가 돌아오면 센서가 밀린 값을 전송하고, 같은 기록이 두 번 도착해도 DB에는 한 건만 남아야 한다.

실습 담당자는 소성 회차별로 온도가 언제 떨어졌는지 확인하고, 수강생은 같은 그래프를 조회한다. 쓰기는 센서에만 허용한다. 한 PC의 대시보드를 전제로 한 모의 실습이며, 수강생 열 명의 조회는 독립된 가상 사용자 열 명으로 재현했다.

## 설계 기준

1. 가용성 우선. API 서버 한 대가 중단된 뒤 5초 내에 정상 응답을 관측하는 것이 목표다. 장애 구간이 끝나면 센서가 생성한 키와 DB에 남은 키를 전수 대조해 누락과 중복이 각각 0건인지 확인한다.
2. 성능·확장. 같은 측정 기록을 건별 전송과 묶음 전송으로 재생한다. 생산량이 10배가 될 때 요청 수, 초당 저장 건수, 기록 생성부터 수신 확인까지의 p95 지연을 비교한다.
3. 범위. 개인 Windows PC에서 실제 프로세스와 SQLite 저장소를 배포한다. 가마 온도는 합성 데이터다. 실습실 한 곳을 가정하며 가마 제어 명령이나 개인정보는 다루지 않는다.

| 규모 가정 | 계산과 쓰임 |
|---|---|
| 가마 6기, 6시간 소성 | 1분에 1건씩 6기 × 360건 = 시드 2,160건. 실제 가마에서 수집한 표본은 없다. |
| 가속한 센서 시험 | 6기 × 초당 1건 = 6건/초를 기준으로, 피크는 6기 × 초당 10건 = 60건/초로 두었다. 12초 피크에서 저장할 키는 720개다. |
| 조회와 비용 | 조회 시험은 사용자당 초당 2요청으로 1명과 10명을 비교한다. 200ms 이내 유효 응답 99%가 목표다. 월 비용의 분모는 월 3개 실습반 × 반당 20명 = 서로 다른 수강생 60명이라는 예산 가정이다. |

## 처리 흐름

```mermaid
flowchart LR
    Sensor["가상 센서"] --> Queue["센서 SQLite 전송 대기열"]
    Browser["브라우저"] --> Gateway["게이트웨이"]
    Queue -->|"기록 전송 · Bearer 인증"| Gateway
    Gateway -->|"헬스 체크 · 라운드 로빈"| API1["수집 API 1 · 요약 캐시"]
    Gateway -->|"헬스 체크 · 라운드 로빈"| API2["수집 API 2 · 요약 캐시"]
    API1 --> DB["SQLite 관측 기록"]
    API2 --> DB
    DB --> Backup["운영자 SQLite 백업"]
    Gateway -->|"DB 커밋 성공 확인"| Queue
```

센서는 전송할 값을 먼저 디스크에 저장하고, 서버의 성공 응답을 받은 뒤 대기열에서 지운다. 서버는 가마 ID·소성 ID·순번의 조합으로 중복을 판정한다. 같은 키로 값이 달라지면 해당 묶음을 취소하고 409를 반환한다. 그래프는 서버 수신 시각 대신 센서 관측 시각을 사용한다.

두 수집기는 같은 PC와 DB를 공유한다. 이번 장애 실험의 대상은 수집 프로세스 한 대다. PC, 게이트웨이, DB 파일은 단일 장애 지점이다. 운영용으로 확장할 때는 호스트 분리, 외부 TLS, DB 복제와 호스트 밖 백업을 추가로 설계해야 한다.

| 설계 선택 | 비교한 대안과 근거 |
|---|---|
| 같은 호스트의 수집기 2개 | 1개일 때는 수집기 중단 중 조회가 0/27건이었다. 2개에서는 26/26건에 응답했다. 서로 다른 호스트에 배치하면 호스트 장애까지 다룰 수 있지만, 이 실습은 한 PC에서 검증했다. |
| 묶음 전송과 디스크 대기열 | 건별 전송은 단순하지만 피크에서 확인 지연이 누적됐다. 최대 12건씩 보내고 200ms가 지나면 덜 찬 묶음도 보낸다. 요청 수를 줄이면서 저부하 대기 시간을 제한한다. |
| 수집기별 요약 캐시 | 전체 집계를 매번 실행하는 대안과 비교했다. 캐시가 유효한 동안에도 DB의 리비전을 확인한다. 쓰기가 잦으면 전체 집계가 다시 필요하다. |
| SQLite와 로컬 백업 | 운영할 DB 서버가 따로 필요 없고 수집기 두 개가 같은 키 제약을 공유한다. 쓰기가 한 저장소에 집중되며, 같은 디스크에 있는 백업으로는 디스크 자체 고장에 대응하기 어렵다. |

## 배포와 장애 대응 순서

```mermaid
flowchart LR
    A["init · fmt · validate · TFLint"] --> B["plan 저장 · 정책 검사"]
    B --> C["운영자가 변경 확인 후 apply"]
    C --> D["저장소와 시드"]
    D --> E["자격 증명과 백업 디렉터리"]
    E --> F["수집기 2개"]
    F --> G["게이트웨이"]
    G --> H["웹 조회 · 중복 전송 검증"]
```

```mermaid
flowchart TD
    A["S1 · 수집기 1개 중단"] --> B["게이트웨이가 사용 가능한 수집기에 전달"]
    B --> C["응답받지 못한 기록은 센서 DB에 보관"]
    C --> D["수집기 재시작 · 미확인 기록 재전송"]
    D --> E["정상 응답 시각 · DB 키 전수 대조"]
    F["S2 · 조회 사용자와 센서 입력 증가"] --> G["요약 집계 횟수 · 확인 지연 측정"]
    G --> H["요약 캐시와 전송 묶음 크기 변경"]
    H --> I["같은 부하에서 p95 · 요청 수 · 저장 건수 비교"]
```

## 시험에서 확인한 수치

| 항목 | 실측 |
|---|---|
| 수집기 장애 | 1대 구성은 중단 중 정상 조회 0/27건. 2대 구성은 26/26건이었으며, 중단 확인 후 첫 정상 응답은 0.078초에 관측했다. 두 시험 모두 360건 중 최종 누락·중복은 0건이다. [S1 기록](scenarios/S1.md) |
| 센서 부하 10배 | 같은 720건에서 건별 720회 요청과 p95 30.04초, 묶음 60회 요청과 p95 0.196초를 관측했다. p95는 생성부터 센서가 성공을 기록한 시점까지다. [S2 기록](scenarios/S2.md) |
| 조회 사용자 1명 → 10명 | 초당 2회에서 20회로 늘리자 캐시 없는 DB 요약 집계가 20회에서 200회로 늘었다. 10명에서 캐시를 4초로 설정하면 DB 집계는 4회, p95는 71.6ms에서 44.9ms로 줄었다. 두 10명 조건 모두 200건 전부 200ms 이내에 응답했다. [사용자별 측정](scenarios/S2.md) |
| 조회 캐시 | 초당 20요청에서 p95 114.9ms → 53.3ms. 캐시 4초에서 적중률 98%, 전체 집계 4/200회. 두 구성에서 200ms 기준을 충족한 유효 조회는 각각 200/200건이다. [캐시 사용 원자료](evidence/read-cache/summary.json) |
| 격리 백업 복구 | 체크포인트 6,579건과 SHA-256 일치. 격리 복구 API 검증까지 0.820초, 체크포인트 최신 기록과 장애 선언의 차이 1.577초. 체크포인트 후 6건은 복구본의 경계 밖이다. [복구 원자료](evidence/recovery/summary.json) |
| Terraform 백업 경로 | 별도 회차에서 관리 디렉터리에 만든 2,167건 체크포인트를 새 DB로 복원했다. 복구 API가 해당 리비전을 응답하기까지 0.8253초, 체크포인트 마지막 커밋과 장애 선언 간격은 1.4963초였다. 전체 기록 해시가 일치했고 원본에는 후속 기록 6건이 더 남았다. [관리 경로 복구 원자료](evidence/recovery-managed/summary.json) |
| Terraform 재현성 | 자원 6개 삭제 후 state, 관리 디렉터리, 리스너가 비었음을 확인했다. 동일 코드로 6개를 다시 생성했고, 수집기 간 재전송과 충돌 검사를 통과했다. 다음 plan에서 변경은 0개였다. [삭제 검사](evidence/teardown-check.json) · [재생성 검사](evidence/recreate-check.json) · [마지막 plan](evidence/steady-plan.json) |

가용성과 처리량은 개인 PC 한 대에서 짧게 관측한 값이다. 조회 시험은 요청을 동시에 6개 보내는 폐루프에서 초당 61.34건과 318.93건을 각각 관측했다. 캐시 효과는 신규 쓰기가 멈춘 조건에서 측정했다. [캐시 없음](evidence/capacity-no-cache/summary.json) · [캐시 4초](evidence/capacity-cache/summary.json)

## 기록이 늘어났을 때의 조회 개선

요약 요청마다 모든 관측을 정렬해 집계하던 일을 쓰기 시점으로 옮겼다. SQLite가 신규 관측을 저장하는 트랜잭션 안에서 가마별 건수와 최고 온도 및 최신 관측 키를 갱신한다. 묶음 전송은 요청과 커밋을 줄이고 기존 캐시는 같은 요약의 반복 조회를 줄인다. 캐시 미스는 가마별 요약 6행과 해당 최신 관측만 읽는다. 회차의 최근 720점은 복합 인덱스 순서로 읽는다. [저장·조회 구현](app/storage.py)

합성 관측 23761건이 든 기존 DB와 게이트웨이를 그대로 둔 채 Terraform으로 수집기 두 개만 업데이트했다. 초당 20요청·10초 시험을 전후 3회씩 실행했고 양쪽 캐시는 0초였다. p95는 실제 보낸 요청의 예정 시각 기준 지연으로 구했다. 전송하지 못한 요청은 200ms 목표 검사에서 실패로 셌다. 표에는 회차별 p95의 중앙값을 적었다. [전후 원자료와 갱신 계획](evidence/read-path-upgrade.json)

| 지표 | 기존 | 개선 |
|---|---:|---:|
| 요약 지연 p95의 회차 중앙값 | 1774.1ms | 42.3ms |
| 200ms 이내 유효 응답 | 136/600건 | 600/600건 |
| 회차 곡선 지연 p95 · 순차 40회 | 52.2ms | 48.8ms |
| SQLite 파일 | 1724416바이트 | 2990080바이트 |

요약 전체와 720점 곡선의 응답 해시는 변경 전후 일치했다. 곡선 쿼리의 임시 정렬은 실행 계획에서 사라졌고 DB 파일은 약 73% 커졌다. 조회 시험 중에는 쓰기를 멈췄다. 별도 적재 재시험에서는 초당 60건을 제공해 720건을 모두 저장했다. 수집기 중단 재시험의 중단 중 유효 조회는 27/27건이었다. [적재 재시험](evidence/upgrade-s2/summary.json) · [장애 재시험](evidence/upgrade-s1/summary.json) · [복원 재시험](evidence/upgrade-recovery/summary.json)

개선 코드도 빈 Terraform 환경에서 초기화와 생성 및 삭제를 다시 확인했다. [신규 설치 재시험](evidence/optimized-fresh.json)

## 동시 부하와 실제 접속 경로 복구

관측 기록 23,773건에서 시작해 센서 초당 60건과 요약 조회 초당 20회를 12초씩 세 번 함께 실행했다. 회차마다 기록은 720건씩 늘었고 요약 캐시는 4초로 설정했다. 요청 예정 시각부터 200ms 안에 도착한 유효 응답을 성공으로 셌다.

| 회차 | 요약 조회 p95 | 200ms 이내 유효 조회 | 최종 센서 저장 | 최대 대기열 |
|---|---:|---:|---:|---:|
| 1 | 47.9ms | 240/240건 | 720/720건 | 12건 |
| 2 | 48.9ms | 240/240건 | 720/720건 | 12건 |
| 3 | 43.9ms | 240/240건 | 720/720건 | 12건 |

세 회차 모두 종료 시 대기열과 저장 누락·중복은 0건이었다. 이 결과의 범위는 동일 PC에서 실행한 12초 회차다. [1회](evidence/mixed-1/summary.json) · [2회](evidence/mixed-2/summary.json) · [3회](evidence/mixed-3/summary.json)

게이트웨이 갱신을 적용한 뒤 같은 부하로 세 번 더 확인했다. 조회 720건이 모두 200ms 안에 도착했고 센서 기록 2,160건이 누락이나 중복 없이 저장됐다. [재검증 결과](evidence/gateway-update-recheck/README.md)

같은 주소에서 복구. 합성 데이터만 있는 별도 배포에서 두 수집기를 종료하고 주 DB를 보존 경로로 옮겼다. 게이트웨이 프로세스는 계속 실행했다. DB를 기존 위치에 복원한 뒤 같은 게이트웨이에서 올바른 건수와 리비전으로 응답하는지 확인했다. 장애 요청부터 정상 응답까지 1.6561초, 처음 관측한 503부터 복원된 200까지 1.2442초였다. 체크포인트의 마지막 커밋과 장애 선언 사이는 1.3128초였다.

복원한 2167건의 전체 행 해시는 백업과 일치했다. 체크포인트 이후에 커밋한 6건은 보관해 둔 시험용 페이로드로 다시 보냈다. 첫 전송은 201, 같은 내용의 재전송은 200과 중복 6건으로 응답했다. 이 수동 재전송 결과는 센서가 이미 확인한 값을 자동으로 보존한다는 뜻이 아니다. 후속 Terraform 계획의 변경은 없었고 실험용 자원과 포트를 정리했다. [복구 시험](evidence/recovery-cutover/summary.json) · [게이트웨이 요청 원자료](evidence/recovery-cutover/gateway-probes.csv) · [Terraform 증빙](evidence/continuity-terraform.json)

## 실행

Windows 10 또는 11, Python 3.10 이상, Terraform 1.9 이상 2.0 미만이 필요하다. 정적 분석에는 TFLint를 사용한다. 최초 `init`은 provider를 받아야 한다. 아래 명령은 프로젝트 루트에서 PowerShell로 실행한다. [도구 버전과 배포처](THIRD_PARTY.md)

```powershell
terraform -chdir=terraform init
terraform -chdir=terraform fmt -check -recursive
terraform -chdir=terraform validate
tflint --chdir=terraform
terraform -chdir=terraform plan '-out=local.tfplan'
terraform -chdir=terraform show -json local.tfplan | Set-Content -Encoding utf8 terraform/plan.json
python checks/plan_policy.py terraform/plan.json --negative-controls
# 저장한 계획의 생성·변경·삭제 자원을 직접 확인한다.
terraform -chdir=terraform show local.tfplan
terraform -chdir=terraform apply local.tfplan
```

브라우저에서 `http://127.0.0.1:18340/`을 열면 시드 데이터의 가마 6기와 온도 곡선을 볼 수 있다. 기본 구성은 수집기 2개, 요약 캐시 4초다. 포트와 수집기 수는 `terraform/terraform.tfvars.example`을 참고해 조정한다. 게이트웨이와 API 리스너 모두 루프백으로 제한한다. 운영 메트릭은 API의 로컬 포트에서 볼 수 있으며, 센서 자격 증명은 배포 시 제한된 권한의 파일로 생성한다.

Windows에서 배포 ZIP을 한글과 공백이 들어간 새 경로에 풀고 위 과정을 확인했다. 기존 배포와 동시에 실행하려고 포트만 18470으로 바꿨다. 자원 6개 생성, 웹 응답, 수집기 간 중복 처리, 후속 계획의 변경 0개, 실험 자원 삭제까지 확인했다. 검증한 ZIP의 커밋과 SHA-256은 실행 기록에 있다. [새 폴더 배포 기록](evidence/clean-install.json)

[온도 대시보드 캡처](evidence/captures/dashboard.png) · [정적 분석 캡처](evidence/captures/static.png) · [장애·부하 비교 캡처](evidence/captures/scenarios.png)

## 시험 재현

- S1. 아래 명령을 수집기 1개와 2개 구성에서 각각 실행한다. 두 구성 모두 캐시를 0초로 설정한다. 시험은 프로젝트가 만든 `kiln-1`을 내렸다가 다시 시작하고, 원래 관측 시각과 저장 순번을 대조한다.
- S2. 수집기 2개와 캐시 0초에서 1기당 1건/초와 10건/초를 비교한다. 피크 부하는 같은 720개 기록으로 `--batch 1`과 `--batch 12`를 각각 시험한다. `--hz 0`은 밀린 기록을 한꺼번에 적재하는 별도 시험이다.
- 조회. 동일한 데이터를 둔 상태로 캐시 0초와 4초를 비교한다. 20요청/초로 10초간 실행하고, 유효한 응답이 예정 시각부터 200ms 안에 도착한 비율이 99% 이상인지 확인한다. `--rate 0`은 처리량 확인용이다.
- 사용자 증가. 같은 데이터에 수집기 2개를 두고 캐시 0초에서 가상 사용자 1명과 10명을 시험한다. 캐시 4초에서 10명을 다시 시험한다. 아래 명령에서 `--viewers`와 출력 폴더를 조건에 맞춰 변경한다.
- 복구. 정상 서비스가 동작하는 동안 체크포인트를 만들고 추가로 데이터를 쓴 뒤, 체크포인트를 별도 DB로 복원해 복구용 API와 원본 DB를 대조한다.

```powershell
python tests/experiment.py outage --label outage --out .runs/outage --ticks 60 --hz 10 --batch 12
python tests/experiment.py load --label peak --out .runs/peak --ticks 120 --hz 10 --batch 12
python tests/readload.py --rate 20 --seconds 10 --out .runs/read
python tests/viewer_growth.py --viewers 10 --out .runs/viewers-ten
python tests/recovery.py --out .runs/recovery
./checks/access_controls.ps1 -OutFile .runs/access.json
./checks/host_resources.ps1 -OutFile .runs/cost.json
```

아래 명령은 별도 폴더에 18470번 포트로 배포한 수집기 2대에서 실행한다. 복구 시험에는 합성 데이터만 사용하고 시험을 시작하기 전에 다른 송신 작업을 멈춘다.

```powershell
python tests/experiment.py load --port 18470 --label mixed --ticks 120 --hz 10 --batch 12 --read-rate 20 --out .runs/mixed
python tests/recovery_cutover.py --port 18470 --disposable --out .runs/recovery-cutover
```

각 실행의 출력 경로를 새 디렉터리로 지정한다. `terraform -chdir=terraform destroy`는 관리 중인 실습 프로세스와 서버 DB·백업을 삭제한다. 센서 대기열과 검증 결과는 `.runs/`에 남는다. 보존할 실제 데이터 대신 이 프로젝트가 생성한 실습 데이터로 실행한다.

`python -B tests/verify_regressions.py -v`로 동시 중복 저장과 묶음 충돌 롤백 및 수집기 간 캐시 갱신을 확인할 수 있다. 임시 DB를 사용하므로 Terraform 배포 없이 실행된다. 10회 반복에서 매회 3개 검사를 통과했다. [반복 검사 결과](evidence/regression-checks.json)

`python -B -m unittest discover -s tests -p 'verify_*.py' -v`로 위 검사와 구버전 DB 동시 이관 및 늦은 관측과 동률 정렬, 두 백업 형식의 복원을 함께 실행할 수 있다.

보안 검사. 리스너 소유자와 바인딩, 인증 파일 접근권한, 읽기·쓰기 경로 등 12개 검사를 통과했다. TFLint 0.55.1의 검사 결과는 이슈 0건, 오류 0건이었다. 초기 계획에서 API 환경값이 배포 전까지 미확정으로 남아 자체 정책 검사가 실패했다. 인증정보 교체 의존성을 Terraform의 `replace_triggered_by`로 옮긴 뒤 정상 계획과 위반 대조군 두 개를 다시 검사했다. [실행 중 접근 제어](evidence/access-controls.json) · [정적 분석](evidence/base-static.json) · [계획 정책 검사](evidence/recreate-plan.json)

자원·비용. 수집기 2개와 게이트웨이의 합산 메모리 표본 최댓값은 79.29MiB, 전체 논리 프로세서 기준 평균 CPU는 0.94%였다. 8초간 80건을 실제 IPv4 리스너에서 조회해 모두 성공했다. 앞서 `localhost`를 사용한 두 번의 자원 측정에서는 각각 1건과 40건이 실패했다. 주소를 바꾼 뒤의 결과를 별도로 보존했다. [최초 측정](evidence/host-resources.json) · [시간 초과 재측정](evidence/host-resources-confirmation.json) · [IPv4 측정](evidence/host-resources-ipv4.json)

로컬 실험의 별도 클라우드 이용료는 0원이다. PC 추가 전력 18W, 하루 8시간, 월 22일, 200원/kWh, 월 활성 사용자 60명을 넣은 예산 모델은 월 3.168kWh, 634원, 1인당 약 11원이다. 전력 및 단가는 가정값이고, 하드웨어 감가와 운영 인건비는 제외했다.

## 저장소

IPv4 리스너에서 재실행한 접근 검사 12건도 모두 통과했다. [접근 검사 원자료](evidence/access-controls-ipv4.json)

[hprays/kiln-telemetry](https://github.com/hprays/kiln-telemetry)
