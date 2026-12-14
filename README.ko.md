> 이 문서는 영어 원문을 AI의 도움을 받아 번역했으며, 한국어 사용자의 검토는 거치지 않았습니다. 내용이 다르면
> 영어판이 기준입니다. [English](README.md)

# KingsWalk

KingsWalk는 화학 플랜트를 지켜보며 운전원의 경보 콘솔처럼 경보를 처리합니다. 플랜트 신호가 정상 운전에서
벗어나면 경보를 올리고, 그 뒤에 있을 가능성이 가장 높은 결함을 지목하고, 신호가 왜 그 결함을 가리키는지 쉬운 말로
설명하고, 따라야 할 대응 절차를 열어 줍니다. 플랜트는 감시 방법을 시험하는 데 쓰이는 표준 공개 화학 플랜트
시뮬레이션인 Tennessee Eastman 공정입니다. 언어 모델까지 모두 한 대의 컴퓨터에서 돌아가며, 유료 모델 API는 쓰지
않습니다.

**데모: [miobix.github.io/kingswalk](https://miobix.github.io/kingswalk/)** (영어 또는 한국어). 실제 실행을 녹화한
것이며 실시간으로 돌아가는 부분은 없습니다. 벤치마크 데이터에서 직접 고른 경보 8건(그중 1건은 시스템이 틀리는
사례)과, 플랜트 100곳이 한꺼번에 경보를 내는 장면의 재생(경보 198건)이 들어 있습니다.

단위(unit)별로 만들어 가는 중인 프로젝트이며, 현재 상태는 `docs/STATUS.md`에 있습니다.

## 경보가 처리되는 과정
1. **감지.** 플랜트는 플랜트 시간으로 3분마다 신호 52개를 보고합니다. 감지기는 새 샘플을 정상 운전과 비교해,
   플랜트가 정상에서 벗어나면 MEDIUM 경보를, 플랜트를 정지시킬 수 있는 신호가 한계에 가까워지면 HIGH 경보를
   올립니다.
2. **결함 지목.** 학습된 작은 분류기가 감지 가능한 결함 17종 중 어느 것이 일어나고 있는지를 경보 30분, 1시간,
   2시간 뒤에 지목합니다. 끝까지 따로 둔 실행에서 첫 답의 정답률은 30분 뒤 90.7%, 2시간 뒤 96.8%였습니다.
3. **설명.** 로컬 언어 모델(Qwen3.5-4B, vLLM으로 서비스)이 신호가 왜 분류기의 답과 맞는지 설명합니다. 결함을
   직접 고르지는 않습니다. 그 일에는 훨씬 못했기 때문입니다([로컬 LLM이 도움이 되는가?](docs/FEATURES.ko.md#로컬-llm이-도움이-되는가)).
4. **절차.** 콘솔은 경보 신호에 대한 경보 대응 절차와, 그 상류에서 가장 많이 움직인 신호에 대한 절차를 보여
   줍니다. 이때 플랜트의 배관과 제어 루프를 담은 그래프를 씁니다.
5. **에이전트(요청 시).** 같은 로컬 모델 위의 에이전트가 직접 찾아보고(플랜트 그래프, 절차, 분류기, 추세) 자기
   답을 내며, 근거로 쓴 것을 인용합니다.

콘솔은 경보마다 이 모든 것을 보여 줍니다. 경보 신호가 표시된 플랜트 도면, 신호 추세, 분류기, 설명, 에이전트,
그리고 절차입니다.

**범위:** KingsWalk는 이 일에 필요한 것보다 훨씬 많은 서비스를 돌립니다. 시뮬레이터를 읽고 Postgres에 쓰고 모델을
호출하는 프로세스 하나로도 같은 답이 나옵니다(클러스터 안에서 실시간 트리아지는 모든 tune 사례에서 일괄 실행과
같은 답을 냅니다). 스트리밍, 서빙, Kubernetes, 배포, 모니터링 부분은 만들고 운영하는 연습을 하려고 주기마다
하나씩 일부러 더했고, 각각 실제로 중요한 것처럼 측정했습니다.

## 실행하기
**필요한 것:** Compose가 포함된 Docker. 설명과 에이전트에는 8 GB NVIDIA GPU. 테스트와 벤치마크 도구에는 Python
3.14. 명령은 Windows 기준입니다(PowerShell, `deploy/k3d.sh`에는 Git Bash). Linux나 macOS에서는
`.venv\Scripts\python` 대신 `.venv/bin/python`을 쓰세요.

**스택을 띄우고 경보 올리기:**
```
git clone https://github.com/miobix/kingswalk
cd kingswalk
docker compose up --build --wait
docker compose run --rm -T app python -m kingswalk.sim --seed 3 --samples 200 --fault 6:100 --plant-id first --kafka kafka:9092
```
처음 `up`은 기본 이미지(디스크 기준 약 2.8 GB)를 내려받고 앱 이미지를 빌드합니다. 이미지가 이미 있는 상태에서 테스트
머신의 빌드는 48초, 시작은 27초 걸렸습니다. 마지막 줄은 샘플 100에서 A 원료 공급이 끊기는(결함 6) 시뮬레이션 플랜트 하나를 최대 속도로 돌립니다. 몇 초 안에
http://127.0.0.1:8020/ 의 콘솔에 MEDIUM 경보가 뜨고, 이어서 반응기 압력이 정지 한계로 향하면서 HIGH 경보가 뜹니다.
각 경보에는 분류기의 답과 절차가 함께 나옵니다. 언어 모델이 없으면 콘솔은 설명이 꺼져 있다고 표시합니다.
`/about`에서 플랜트 소개를 볼 수 있습니다. 직접 실행하는 콘솔은 영어로만 나오며, 한국어 화면은
데모에만 있습니다.

API는 127.0.0.1:8020, Postgres는 127.0.0.1:5436, Kafka는 127.0.0.1:19092에서 받습니다(localhost 전용, 인증 없음).
분류기는 경보 뒤 10, 20, 40 샘플에서 다시 답하며, 콘솔은 가장 최근 답을 보여 줍니다(앞선 답은 `triage` 테이블과
`/alarms/{id}`에 있습니다).

**설명과 에이전트** (NVIDIA GPU): `docker compose --profile gpu up -d --wait vllm`으로 vLLM을 시작합니다
(127.0.0.1:8021, 첫 시작 때 고정된 모델을 내려받습니다). 그러면 콘솔의 "Ask the agent" 버튼이 열린 경보에 대해
에이전트를 실행합니다. 새 경보마다 설명을 받으려면 `docker compose up` 전에
`KINGSWALK_LLM_URL=http://vllm:8000/v1/chat/completions`를 설정하세요([트리아지](docs/FEATURES.ko.md#트리아지)). 다 쓰면
vLLM을 멈추세요. GPU 대부분을 차지합니다.

**플랜트 더 띄우기:** 환경에 `KINGSWALK_INJECT=1`을 두고 시작하면, 콘솔 개요 화면에서 원하는 결함을 넣은 새
시뮬레이션 플랜트를 시작할 수 있습니다(한 번에 최대 2개). 이 플랜트의 경보에는 Injected 표시가 붙습니다. 콘솔을
개발하려면 `web/`에서 `npm ci` 후 `npm run dev`를 실행하세요(http://127.0.0.1:5180, 8020의 API 호출,
`KINGSWALK_API`로 다른 곳을 가리킬 수 있음). 녹화 데모는 `npm run build:demo`로 빌드합니다(`web/dist-demo/`).

**테스트**에는 데이터베이스가 떠 있어야 합니다(`docker compose up -d --wait db`):
```
py -3.14 -m venv .venv
.venv\Scripts\pip install --require-hashes -r requirements-dev.txt
.venv\Scripts\python -m pytest tests -q
```
Linux나 macOS에서는 `python3.14 -m venv .venv`로 venv를 만듭니다. 전체 테스트는 약 6분 걸리며, 시뮬레이터 테스트
6개는 `gfortran`이 없으면 건너뜁니다(CI에서는 실행됨).
콘솔 자체 테스트: `web/`에서 `npm test`. 빌드된 데모에 대한 브라우저 테스트는 `npm run build:demo` 후, 처음 한 번
`npx playwright install chromium`을 실행하고 `npm run test:e2e`(`DEMO_URL=https://miobix.github.io/kingswalk/`를
주면 배포된 데모를 테스트).

**로컬 Kubernetes에서** (k3d, 노드 1개, compose와 나란히):
```
deploy/k3d.sh up        # 새 클러스터에서 약 2분; API는 127.0.0.1:8030
deploy/k3d.sh smoke     # 시뮬레이션 결함 실행 하나를 감지, 트리아지하고 클러스터 안에서 콘솔 API로 확인
deploy/k3d.sh llm on    # 클러스터 GPU에 vLLM (처음에는 가중치 다운로드); llm off로 GPU 해제
deploy/k3d.sh smoke llm # 같은 실행에, 경보마다 LLM 설명 포함
deploy/k3d.sh rollout T # 새 트리아지 빌드를 서비스 전에 검사 (docs/FEATURES.ko.md, "새 트리아지 빌드 배포")
deploy/k3d.sh backup    # backups/k3d/에 데이터베이스 덤프, 임시 데이터베이스에 복원해 확인
deploy/k3d.sh monitor   # Grafana 127.0.0.1:3006, Prometheus 127.0.0.1:9091, Alertmanager 127.0.0.1:9094 (Ctrl+C로 종료)
deploy/k3d.sh drill ingest T  # 부하 중 ingest를 멈추고, 알림을 기다리고, 다시 시작하고, 알림이 해제될 때까지 대기
deploy/k3d.sh tools-proof     # tools 서비스의 pod 2개 중 하나를 지우는 동안 도구 호출 400회: 잃은 것 없음
deploy/k3d.sh down      # 클러스터를 멈추고 데이터는 유지; delete-with-data는 데이터까지 지움
```
클러스터는 스스로를 감시합니다. 모든 서비스가 처리 건수와 지연 시간을 Prometheus에 보고하고, Grafana 대시보드는
컨슈머 지연, 저장 실패 메시지, 목표 대비 트리아지와 경보 지연, GPU 메모리를 보여 줍니다. 알림 규칙 9개(각각 CI에서
테스트)는 Alertmanager 화면에 나타나며, 알림 발송은 없습니다. `docs/RUNBOOK.md`에 각 알림의 뜻과 대처법이
있습니다. 두 번째 훈련은 샘플 하나가 따로 빼 둘 때까지 저장에 실패하게 만든 뒤, 런북에 따라 되돌려 넣습니다. 각
훈련은 알림이 언제 발생하고 해제됐는지를 `results/drill-T.json`에 씁니다. ingest를 멈추자 3분 안에 알림이 발생했고,
다시 시작한 뒤 17초 만에 해제됐습니다.
클러스터에서 원시 센서 행은 7일 보관하고, 데이터베이스는 매일 밤 덤프합니다(최근 14개 보관). `backup NAME`은 이
순환 밖에 덤프를 남깁니다. vLLM은 기본적으로 꺼져 있고(GPU를 데스크톱과 같이 씀), `up`은 다시 끕니다. 카드에는
하나만 올라가므로 `llm on` 전에 compose의 vLLM을 멈추세요.

## 결과
공개 벤치마크 실행(Rieth et al. 2017)과 자체 시뮬레이터에서 측정했습니다. 모든 수치와 측정 방법, 다시 돌리는
방법은 [docs/FEATURES.ko.md](docs/FEATURES.ko.md)에 있습니다. "홀드아웃" 실행은 개발 내내 잠가 두었다가 마지막에
한 번만 채점했습니다.

| 항목 | 결과 |
|---|---|
| [감지](docs/FEATURES.ko.md#감지), 홀드아웃, 오경보 1.1%에서 | 결함 실행의 97.2% 감지, 결함 시작 후 중앙값 24분 (Raszka et al.은 같은 감지기로 96.9% 보고) |
| [결함 지목](docs/FEATURES.ko.md#결함-지목), 홀드아웃, 첫 답 | 경보 30분 뒤 90.7%, 2시간 뒤 96.8% |
| [로컬 LLM의 결함 지목](docs/FEATURES.ko.md#로컬-llm이-도움이-되는가), 홀드아웃 | 단독 16.6%, 분류기 답을 받으면 69.6%: 그래서 결함은 분류기가 지목하고 LLM은 설명함 |
| [실시간과 오프라인 비교](docs/FEATURES.ko.md#홀드아웃-검증), 홀드아웃 플랜트 2,100곳을 클러스터에 한꺼번에 스트리밍 | 1,690건 모두 같은 답; HIGH 경보 첫 답 2.6초 (95번째 백분위) |
| [대응 절차](docs/FEATURES.ko.md#경보-대응-절차), 맞는 절차가 상위 3개 안에 (결함 1-14, confirm 실행) | 0.733, 경보 신호 자체로 찾아볼 때는 0.400 |
| [에이전트](docs/FEATURES.ko.md#트리아지-에이전트), confirm 경보 340건 | 결함 정답 88.2%, 상위 3개 안 절차 74.6% (LLM 없는 파이프라인: 90.9%, 76.2%); 인용한 id가 모두 유효한 답 97.9%; 경보당 9.6초 |
| [부하](docs/FEATURES.ko.md#얼마나-견디는가), 실시간의 100배, LLM 끔 | compose에서 플랜트 1,500곳 (초당 샘플 833개), k3d에서 감지기 4개로 5,000곳, 모든 목표 유지 |
| [배포 검사](docs/FEATURES.ko.md#새-트리아지-빌드-배포) | 일부러 망가뜨린 트리아지 빌드와 일부러 느리게 만든 빌드 모두 보류되고 되돌려짐 |

## 문서
`docs/FEATURES.ko.md`(각 부분의 작동 방식, 결과, 재실행; 영어판 `docs/FEATURES.md`), `docs/STATUS.md`(현재 상태),
`docs/SPEC.md`(만든 것), `docs/DECISIONS.md`(이유), `docs/DATA.md`(데이터 출처, 이용 조건, 인용),
`docs/RUNBOOK.md`(알림이 울렸을 때 할 일). FEATURES 외의 문서는 영어로만 있습니다.

## 데이터
Tennessee Eastman 공정(Downs and Vogel, 1993), Braatz 연구실의 폐루프 시뮬레이터 코드, Rieth et al.(2017) 시뮬레이션
실행(퍼블릭 도메인 기증)을 씁니다. 전체 인용은 `docs/DATA.md`에 있습니다.

## 라이선스
MIT.
