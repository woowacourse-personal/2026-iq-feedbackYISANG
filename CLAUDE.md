# FEEDBACK YISANG — 프로젝트 스펙 (Claude Code용)

## 한 줄 정의
메이커가 배포 링크를 올리면, 고정된 3문항으로 "첫인상 피드백"을 받고,
본인도 날개(WINGS, 재화)를 모으기 위해 남의 서비스를 테스트해주는 품앗이형 피드백 플랫폼.

지금은 **Phase 1 MVP만** 만든다. Phase 2(신뢰 시스템), Phase 3(툴 내장형 위젯)는 범위 밖.

---

## 절대 원칙 (Absolute Principles)

1. **3문항 템플릿은 하드코딩, 수정 불가.** 요청자가 문항을 커스터마이징하는 기능은 만들지 않는다. (Phase 2 범위)
2. **Wings는 원장(ledger) 기반으로만 변경한다.** 화면에서는 WINGS(날개)로 부르되 내부 `vibes_balance`, `VibesLedger`, `VibesReason` 식별자는 기존 데이터 호환성을 위해 유지한다. User 테이블의 `vibes_balance`를 직접 UPDATE하지 말고, 모든 증감은 `VibesLedger` insert + 잔액 재계산(또는 트리거)으로 처리한다. 잔액이 음수가 되는 트랜잭션은 절대 허용하지 않는다.
3. **인증은 GitHub OAuth 하나만.** 이메일/비밀번호 가입 기능은 만들지 않는다.
4. **어뷰징 방지 최소 장치는 MVP부터 포함한다**: 1번 문항 답변 15자 미만 거부, 동일 유저의 동일 submission 중복 응답 차단.
5. **작은 단위로 커밋하고, 커밋 메시지는 한국어로 작성한다.** 큰 기능을 한 번에 커밋하지 않는다.
6. **매 단계마다 폴더 구조/설계를 먼저 제시하고 확인받은 후 구현을 시작한다.** 특히 DB 스키마, API 라우트 설계는 코드 작성 전에 요약해서 보여준다.

---

## 기술 스택

- **백엔드**: FastAPI + PostgreSQL + SQLAlchemy + Alembic
- **프론트**: Jinja2 + HTMX (SPA 세팅 오버헤드 회피, MVP 속도 우선)
- **인증**: GitHub OAuth
- **로컬 개발환경**: docker-compose (Postgres 컨테이너)
- **배포 대상(추후)**: Railway 또는 Fly.io — 지금 단계에서는 세팅하지 않음

---

## 데이터 모델

```
User
- id (PK)
- github_id, github_username
- email
- vibes_balance (int, Wings 잔액의 내부 캐시, ledger로부터 파생)
- created_at

Submission (요청)
- id (PK)
- requester_id (FK → User)
- url
- title
- description
- status: pending | collecting | completed
- responses_needed (default 3)
- created_at

Response (응답)
- id (PK)
- submission_id (FK)
- responder_id (FK → User)
- answer_1_understanding (text, min 15자)
- answer_2_interest_score (int, 1~5)
- answer_2_reason (text)
- answer_3_price_sensitivity (text, nullable)
- created_at
- UNIQUE(submission_id, responder_id) — 중복 응답 차단

VibesLedger (Wings 원장, 내부 호환 이름)
- id (PK)
- user_id (FK)
- delta (int, 양수/음수)
- reason: signup_bonus | submission_cost | response_reward
- ref_id (관련 submission/response id)
- created_at
```

---

## WINGS(날개) 규칙

- 가입 시 날개 3개 지급
- 요청 등록 시 날개 3개 차감 (응답 3건 기준)
- 응답 완료(검수 통과) 시 날개 1개 적립
- 날개 부족 시 요청 등록 불가 (에러 메시지로 안내)

---

## Phase 1 MVP 기능 범위

1. GitHub OAuth 로그인/로그아웃
2. 요청 등록: URL + 제목 + 설명 입력 → 날개 3개 차감 → submission 생성
3. 요청 게시판: `status=pending/collecting` 목록, 본인 것 제외하고 응답 가능한 목록 표시
4. 응답 작성: 3문항 폼 제출 → 검증(15자 이상, 중복 방지) → 날개 1개 적립
5. 응답 3건 도착 시 `status=completed`로 자동 전환
6. 결과 요약 페이지: 요청자 본인만 열람 가능, 응답 3건 취합해서 보여줌
7. 마이페이지: 날개 잔액, 내 요청 목록, 내가 응답한 목록

**범위 밖 (하지 않음)**: 커스텀 문항, 알림, 신고/평판, 결제, 위젯, 관리자 대시보드

---

## API 라우트 스케치 (참고용, 확정 아님 — 구현 전 재확인)

```
GET  /auth/github/login
GET  /auth/github/callback
GET  /                      # 게시판
GET  /submissions/new       # 요청 등록 폼
POST /submissions           # 요청 생성
GET  /submissions/{id}/respond   # 응답 폼
POST /submissions/{id}/respond   # 응답 제출
GET  /submissions/{id}/result    # 결과 요약 (본인만)
GET  /me                    # 마이페이지
```

---

## Definition of Done (Phase 1)

- [ ] 위 7개 기능이 로컬 docker-compose 환경에서 end-to-end로 동작
- [ ] 날개 잔액이 음수가 되는 케이스가 테스트로 커버됨
- [ ] 중복 응답 방지 테스트 통과
- [ ] README.md에 로컬 실행 방법 명시
