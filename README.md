# VibeCheck

바이브 코더가 배포 링크를 올리면 고정 3문항으로 "첫인상 피드백"을 받고,
본인도 Vibes(재화)를 벌기 위해 남의 서비스를 테스트해주는 품앗이형 피드백 플랫폼.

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

## 배포 (Railway)

프로덕션 이미지는 [Dockerfile](Dockerfile) 기반이며, 기동 시 `alembic upgrade head`를 자동 적용합니다.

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
| `DATABASE_URL` | `postgresql+psycopg://` 접두사로 맞춘 Postgres URL* |
| `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET` | **프로덕션용 GitHub OAuth App** (로컬용과 분리 권장) |
| `GITHUB_OAUTH_REDIRECT_URI` | `https://<도메인>/auth/github/callback` |

> \* Railway가 주는 `DATABASE_URL`은 `postgresql://` 형식이므로
> `postgresql+psycopg://`로 접두사를 바꿔 넣어야 합니다.
> 예: `${{Postgres.DATABASE_URL}}`을 참조하되 접두사만 수정.

배포 후 GitHub OAuth App의 **Authorization callback URL**을
`https://<도메인>/auth/github/callback`으로 설정해야 로그인이 동작합니다.

## Vibes 규칙

- 가입 시 **+3** 지급
- 요청 등록 시 **-3** 차감 (응답 3건 기준)
- 응답 완료 시 **+1** 적립
- 잔액 부족 시 요청 등록 불가

모든 잔액 변경은 `vibes_ledger` 원장 기록을 통해서만 일어납니다.
