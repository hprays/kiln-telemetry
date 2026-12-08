# Terraform 구성과 정책 검사

`main.tf`에 자원을 선언하고 `variables.tf`와 `outputs.tf`에 입력과 출력을 정의한다. 공급자 버전은 `versions.tf`와 `.terraform.lock.hcl`에 기록했다.

`.tflint.hcl`은 기본 Terraform 검사 규칙을 적용한다. 별도로 저장한 계획을 JSON으로 변환해 루프백 바인딩과 포트 범위 및 수집기 수를 검사한다.

- 계획 정책 코드는 프로젝트 루트의 `checks/plan_policy.py`에 있다. [GitHub에서 계획 정책 코드 보기](https://github.com/hprays/kiln-telemetry/blob/5242fc61b38ea5ca865959de82ae201afe4c37a0/checks/plan_policy.py)
- 실행 순서는 프로젝트 루트의 `README.md`에 있다. [GitHub에서 실행 순서 보기](https://github.com/hprays/kiln-telemetry/blob/5242fc61b38ea5ca865959de82ae201afe4c37a0/README.md#실행)
- 격리 시연 설정은 프로젝트 루트의 `config/lab.tfvars.example`에 있다. 게이트웨이 포트 18470과 수집기 2대 및 캐시 4초를 사용한다.
