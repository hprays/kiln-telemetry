# 실험 배포 설정

`lab.tfvars.example`은 시연과 복구 시험에서 사용한 포트와 수집기 수 및 캐시 시간을 지정한다. 이미 실행 중인 기본 배포와 함께 사용한다면 저장소를 별도 폴더에 풀고 새 작업 폴더에서 Terraform을 초기화한다.

```powershell
terraform -chdir=terraform init
terraform -chdir=terraform plan '-var-file=../config/lab.tfvars.example' '-out=lab.tfplan'
terraform -chdir=terraform show lab.tfplan
terraform -chdir=terraform apply lab.tfplan
```

설정값은 실험 예시다. 센서 자격 증명은 배포 과정에서 생성한다. [기본 배포와 검증](../README.md) · [포트와 수집기 변수](../terraform/variables.tf)
