# FEEDBACK YISANG

의식의 흐름으로 만든 서비스를 서로 써보고, 피드백을 품앗이하는 곳.

## 기술 스택

- FastAPI + PostgreSQL + SQLAlchemy + Alembic
- Jinja2 + HTMX
- GitHub OAuth
- docker-compose (로컬 Postgres)

## 로컬 실행 방법

### 사전 준비

- Python 3.11 이상
- Docker Desktop (docker compose 포함)

### 1. 의존성 설치

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt   # 개발용 (pytest 포함)
# 운영 의존성만 필요하면: pip install -r requirements.txt
```

### 2. 환경 변수 설정

```bash
cp .env.example .env
```

GitHub OAuth App을 만들고 (https://github.com/settings/developers):

- **Homepage URL**: `http://localhost:8000`
- **Authorization callback URL**: `http://localhost:8000/auth/github/callback`

발급받은 값을 `.env`의 `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`에 채웁니다.
`SESSION_SECRET`도 임의의 값으로 바꿔주세요 (`openssl rand -hex 32`).

### 3. 로컬 Postgres 실행

```bash
docker compose up -d --wait db
```

> `--wait`는 Postgres 헬스체크가 통과할 때까지 기다립니다. 최초 실행 시
> 초기화가 끝나기 전에 다음 단계(마이그레이션)를 실행하면 접속 오류가 납니다.
>
> 다른 로컬 Postgres와의 충돌을 피하기 위해 **호스트 포트 5433**을 사용합니다.
> 접속 정보: `postgresql://vibecheck:vibecheck@localhost:5433/vibecheck`

### 4. DB 마이그레이션

```bash
alembic upgrade head
```

### 5. 서버 실행

```bash
uvicorn app.main:app --reload
```

http://localhost:8000 에서 확인할 수 있습니다.

### 테스트 실행

```bash
pytest
```

테스트는 실제 PostgreSQL에서 원장 음수 방지, 중복 보상, 동시 만료 환불,
평판 제한·회복, 프로필·사이트 미리보기 이미지 정규화, CSRF, OAuth 오류
처리까지 검증합니다.

## 배포 (Railway)

프로덕션 이미지는 [Dockerfile](Dockerfile) 기반입니다. 마이그레이션은
[`railway.toml`](railway.toml)의 **pre-deploy command**에서 한 번만 실행되고,
성공한 뒤 애플리케이션 프로세스가 시작됩니다.

```bash
railway login                 # 브라우저 인증
railway init                  # 프로젝트 생성
railway add --database postgres   # 관리형 Postgres 추가
railway up                    # Dockerfile 빌드·배포
```

서비스 환경변수 (Railway 대시보드 → Variables):

| 변수 | 값 |
|---|---|
| `ENVIRONMENT` | `production` (기본 세션키 기동 거부 + Secure 쿠키) |
| `SESSION_SECRET` | `openssl rand -hex 32` 결과 |
| `DATABASE_URL` | Railway Postgres URL (`postgresql://` 또는 `postgresql+psycopg://`)* |
| `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET` | **프로덕션용 GitHub OAuth App** (로컬용과 분리 권장) |
| `GITHUB_OAUTH_REDIRECT_URI` | `https://<도메인>/auth/github/callback` |
| `ALLOWED_HOSTS` | 커스텀 공개 도메인 목록 (콤마 구분, Railway 필수 호스트는 항상 자동 합침) |
| `REPUTATION_ENFORCEMENT_ENABLED` | 초기에는 `false`; 평판 분포 검토 후 `true` |
| `SITE_PREVIEW_CAPTURE_ENABLED` | 기본 `true`; 캡처 장애 시 요청 등록은 유지한 채 `false`로 중지 가능 |

> \* Railway가 주는 `postgresql://` URL은 애플리케이션이 설치된 psycopg3용
> `postgresql+psycopg://`로 안전하게 정규화합니다. 명시적인 psycopg3 URL을
> 직접 넣어도 됩니다.

배포 후 GitHub OAuth App의 **Authorization callback URL**을
`https://<도메인>/auth/github/callback`으로 설정해야 로그인이 동작합니다.

Railway는 `/readyz`가 DB 연결까지 확인해 200을 반환한 배포만 트래픽에
연결합니다. `/healthz`는 프로세스 생존 여부만 확인합니다. Uvicorn 기본 access
log는 비활성화하고 애플리케이션이 쿼리스트링·쿠키·폼 본문을 제외한 JSON
로그와 `X-Request-ID`를 기록합니다.

운영에서는 `/docs`, `/redoc`, `/openapi.json`이 비활성화됩니다. 커스텀 도메인은
`ALLOWED_HOSTS=feedback-yisang.example.com`처럼 추가하세요.
`healthcheck.railway.app`과 `*.up.railway.app`은 설정값과 무관하게 항상 허용됩니다.

staging은 운영과 별도 PostgreSQL·GitHub OAuth App을 사용하세요. 배포 순서는
DB snapshot → staging migration/test → staging smoke test → production pre-deploy
migration → `/readyz` 확인입니다. 이번 스키마는 신규 enum 상태와 원장 사유를
사용하므로 운영 migration 뒤 이전 애플리케이션 이미지로 되돌리는 방식은
지원하지 않습니다. 장애 시에는 데이터를 보존한 **forward-fix**를 우선하고,
스키마까지 되돌려야 하는 재해 복구 상황에서는 배포 직전 DB snapshot 전체를
복원합니다. 운영 데이터에 `alembic downgrade`를 직접 실행하지 마세요.

만료 요청은 게시판 진입 시에도 소규모로 정리되며, 운영에서는 아래 명령을
Railway Cron으로 주기 실행하세요.

```bash
python -m scripts.expire_submissions --limit 100
```

사이트 미리보기 역시 등록 직후 바로 처리하고, 배포 재시작 등으로 유실된 작업은
게시판 진입 시 소규모로 복구합니다. 운영에서는 다음 명령을 Cron으로 함께
실행하면 재시도를 더 안정적으로 회수할 수 있습니다.

```bash
python -m scripts.capture_submission_previews --limit 20
```

## 사이트 미리보기

- 배포 URL 등록 뒤 사이트 첫 화면을 16:9 이미지로 한 번 자동 캡처합니다.
- 캡처 결과는 1200×675 WebP, 최대 512KiB로 정규화해 PostgreSQL에 자체
  저장하므로 카드 방문자의 브라우저가 캡처 서비스에 직접 연결되지 않습니다.
- 앱 컨테이너는 사용자 사이트를 직접 브라우징하지 않습니다. 고정된
  [Thum.io URL API](https://www.thum.io/documentation/api/url)에 공개 배포 URL을
  전달하고 반환된 이미지 형식·용량·해상도를 다시 검증합니다.
- 캡처 실패는 피드백 요청 생성이나 날개 원장을 되돌리지 않습니다. 최대 3회
  재시도하는 동안에는 검정·빨강 기본 프레임을 표시합니다.
- 등록한 공개 URL은 캡처를 위해 Thum.io에 전달됩니다. 내부 주소·비표준 IP
  표기·HTTP URL은 등록 단계에서 거부합니다.

## WINGS(날개) 규칙

- 가입 시 **날개 3개** 지급
- 요청 등록 시 **날개 3개** 사용 (응답 3건 기준)
- 응답 완료 시 **날개 1개** 적립
- 14일 내 모이지 않은 응답은 슬롯당 **날개 1개** 반환
- 날개 부족 시 요청 등록 불가

화면에서는 WINGS(날개)로 부르며, 모든 잔액 변경은 `vibes_ledger` 원장 기록을
통해서만 일어납니다. 내부 DB·코드 식별자는 기존 데이터 호환성을 위해 유지합니다.

## 응답 품질과 평판

- 고정 3문항은 수정할 수 없습니다.
- 1번 답변은 공백 제외 30자, 흥미 점수 이유는 20자 이상입니다.
- 서비스 링크를 연 뒤 최소 45초가 지나야 제출할 수 있습니다.
- 정규화한 복사 답변과 24시간 12건 초과 보상은 차단합니다.
- 요청자는 응답의 긍정·부정이 아닌 구체성·이해도·실행 가능성을 1~5점으로
  평가합니다. 1~2점은 사유와 20자 설명이 필수입니다.
- 평판은 최소 5개 평가와 서로 다른 요청자 3명부터 계산되며 공개되지 않습니다.
- 제한 상태에서도 기존 요청, 응답 작성, 이미 지급된 날개는 유지됩니다.
