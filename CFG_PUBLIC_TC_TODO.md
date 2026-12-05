# 남은 작업: 공개 테스트케이스로 CFG 만들기 (2026-12-06)

리더보드 사이트가 학내망에서만 열려서, 공개 테스트케이스(tc01~tc20) 소스로 CFG를 만드는 일은 학내망에서 해야 한다.
아래 순서대로 하면 된다. 이 문서는 작업이 끝나면 지워도 된다.

## 0. 현재 상태

| 항목 | 상태 |
|---|---|
| CFG 도구 `tools/cfg.py`, 예제 `tools/cfg_demo.mrs` | `add-cfg` 브랜치에 있음 (커밋 `9698d07`, `6bfb1f4`). **PR은 아직 안 만듦** |
| 보드 8번 "제어 흐름 그래프(CFG) 시각화" | `PROJECT_BOARD.md`에 작성됨. 표의 코드 위치가 "PR 병합 대기"로 되어 있음 |
| 컴파일러 코드 | CFG 도구는 컴파일러를 불러 쓰기만 하고 바꾸지 않음 → 리더보드 결과에 영향 없음 |
| 제출 마감 | **2026-12-06 23:59** (연장 없음) |

## 1. 공개 테스트케이스 소스 받기 (학내망)

1. 리더보드 사이트 `https://cnu-compiler.duckdns.org:1211/`에 접속 (강의실·실습실 WIFI)
2. 공개 테스트케이스 **tc01~tc20의 소스 코드(`.mrs`)** 를 받는다. 기대 출력 파일은 필요 없다.
3. 저장소 **밖**의 폴더에 넣는다. 예: 저장소 옆 `public_tests/`
   - 수업 자료라 저장소에는 올리지 않는다.

## 2. CFG 만들기

```bash
cd cp-term-project
git fetch
git switch add-cfg        # PR을 먼저 합쳤다면: git switch main && git pull
python3 tools/cfg.py ../public_tests ../cfg_public
```

- 결과: `../cfg_public/index.html` (요약표) + `tc01.html` … (TC별 함수 그래프)
- 화면에 TC마다 `blocks 전 -> 후, 3AC lines 전 -> 후`가 한 줄씩 찍힌다.
- 공개 TC 중 **오류 프로그램**(어휘·구문·의미 오류를 내야 하는 TC)은 요약표에 "컴파일 오류 프로그램: …"으로 표시된다. 정상이다.

## 3. 확인하기

1. `cfg_public/index.html`을 브라우저로 연다. **그래프는 인터넷으로 Mermaid를 불러와 그린다** (학내망·실습실이면 대개 됨).
2. 요약표 맨 아래 **합계** 줄의 "블록 전 → 후", "3AC 줄 전 → 후"를 적어 둔다 (보드에 넣을 숫자).
3. 감소율이 큰 TC 2~3개를 눌러 그래프가 제대로 나오는지 본다.

## 4. 발표 자료 준비

- 감소율이 큰 TC 2~3개의 그래프를 **스크린샷**으로 저장해 슬라이드에 넣는다. 발표장 인터넷이 안 되면 그래프가 안 그려지기 때문이다.
- 직접 만든 예제 `tools/cfg_demo.mrs`도 같이 보여 주면 좋다:
  `python3 tools/cfg.py tools/cfg_demo.mrs ../cfg_demo.html`
  - `main`: 기본 블록 9 → 6, 3AC 30 → 21줄. `if debug` 블록과 `print(999)`가 사라지고, 반복 조건 `i < limit`이 `i < 10`으로 바뀜
- 우리 테스트에서 눈에 띄는 숫자 (`python3 tools/cfg.py tests ../cfg_tests`):
  - `branch_elim_ok`: 기본 블록 54 → 10 (−81%)
  - `deep_expr_ok`: 3AC 3,001 → 2줄

## 5. 저장소·보드 정리

1. `add-cfg` PR 만들고 병합:
   `https://github.com/202202571/cp-term-project/compare/main...add-cfg?expand=1`
2. `PROJECT_BOARD.md` 8번 고치기 (문서라 main에 바로 올려도 됨)
   - 표의 코드 위치: "`add-cfg` 브랜치 커밋 `9698d07` (PR 병합 대기)" → "main에 병합됨 (PR 번호, 병합 커밋)"
   - 검증 결과 첫 줄에 추가 (2번에서 적은 숫자로):
     `- 공개 테스트 tc01~tc20(정상 프로그램 N개): 기본 블록 합계 A → B, 3AC 줄 합계 C → D (오류 프로그램 M개는 요약표에 오류로 표시)`
3. (선택) 보드 8번 "제출한 버전"에 실제 제출 번호를 넣으려면 `tools/cfg.py`, `tools/cfg_demo.mrs`도 넣은 zip을 제출한다.
   - zip 최상위: `run.sh`, `compiler.py`, `lexer.py`, `parser.py`, `semantic.py`, `tac.py`, `jgen.py`, `krakatau_v1/`, `tools/cfg.py`, `tools/cfg_demo.mrs`
   - `.git`, `tests/`, `*.md`, `__pycache__`는 빼고, **폴더째가 아니라 내용물을** 압축한다
   - `run.sh` 실행 권한이 빠지지 않게 리눅스(우분투)의 `zip`이나 `git archive`로 만든다 (윈도우 탐색기 압축은 권한이 빠짐)
   - `cfg.py`는 `run.sh`가 부르지 않아서 채점·점수에는 영향이 없다
   - 마감(23:59) 직전에는 채점이 밀릴 수 있으니 여유 있게 제출
4. 끝나면 이 문서(`CFG_PUBLIC_TC_TODO.md`)를 지운다.
