# AI 활용 기록

## 작업 범위

과제 주제를 정할 때 실물 장비 없이 장애와 복구를 재현할 수 있는지 먼저 따졌다. 후보를 비교한 뒤 가마 온도 기록 복구를 선택했다. 수집기를 중단한 뒤 5초 안에 정상 조회가 가능한지와 최종 저장에 누락과 중복이 없는지를 주요 기준으로 삼았다. 과제 안내서의 평가 항목을 기준으로 시험과 증빙을 다시 점검했다. [초기 설계](https://github.com/hprays/kiln-telemetry/commit/0145689) · [항목별 점검표](docs/CHECKLIST.md)

Codex는 서비스 후보 비교와 Python·Terraform 코드 작성에 사용했다. 테스트 스크립트 작성과 실행 및 로그 정리에도 사용했다. 문서 초안은 코드와 실행 결과를 바탕으로 작성했다.

## 결과 확인

- **배포**는 저장한 Terraform 계획과 실제 상태를 비교했다. 새 폴더에서 설치한 뒤 수집기 간 재전송과 충돌 거부를 확인했다. [새 설치 기록](evidence/clean-install.json)
- **장애·부하**는 HTTP 응답과 DB의 저장 키를 대조했다. 8개 시험의 요청 수와 확인 지연 p95를 CSV에서 다시 계산했다. [재계산 코드](checks/recorded_trials.py)
- **복구**는 별도 DB를 열어 API의 건수와 리비전 및 전체 행 해시를 원본 체크포인트와 비교했다. [복구 결과](evidence/recovery-managed/summary.json)

## 수정한 사례

| 문제 | 수정과 재확인 |
|---|---|
| 자원 측정에서 `localhost`를 사용해 주소가 실제 리스너에 안정적으로 닿을 것으로 가정했다. 두 시험에서 80건 중 각각 1건과 40건이 실패했다. | 서비스가 바인딩한 IPv4 주소로 바꾼 뒤 80건 모두 성공했다. 실패 회차도 보존했다. [최초 시험](evidence/host-resources.json) · [재시험](evidence/host-resources-confirmation.json) · [수정 후](evidence/host-resources-ipv4.json) |
| 캐시가 TTL 동안 이전 요약을 반환한다고 설명했다. | 코드에서는 적중 시에도 DB 리비전을 확인했다. 새 기록을 저장한 뒤 두 수집기가 다음 조회에서 갱신된 건수를 반환하는지 확인했다. [캐시 구현](app/server.py) · [S2 해석](scenarios/S2.md) |
| 처음에는 전송 빈도만 10배로 높여 S2의 사용자 증가를 따로 검증할 수 없었다. | 조회 사용자 1명과 10명을 각각 시험했다. 캐시가 없을 때 DB 전체 집계가 20회에서 200회로 늘었고 10명에 4초 캐시를 적용한 조건에서는 4회였다. [사용자별 시험](tests/viewer_growth.py) · [실측 결과](evidence/viewers-ten-cached/summary.json) |
