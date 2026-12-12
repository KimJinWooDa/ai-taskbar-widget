<div align="center">

<img src="docs/hero.svg" alt="AI Taskbar Widget — 여러 AI 사용량과 루틴 알림을 작업표시줄 한 줄로, 스킬 활동은 팝업으로">

<br>

[![Platform](https://img.shields.io/badge/Windows%2010%2F11-0078d4?style=flat-square)](#설치)
[![Runtime](https://img.shields.io/badge/Standalone_EXE-no_Python-2ea043?style=flat-square)](#설치)
[![Version](https://img.shields.io/badge/version-v3.23.0-d97757?style=flat-square)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-MIT-6e7681?style=flat-square)](LICENSE)

</div>

Windows 10/11 작업표시줄에 Claude, Codex, OpenCode, Kimi Code, Antigravity, GitHub Copilot의 사용량을 표시합니다. 위젯 언어는 설정에서 한국어, 영어, 일본어 중 하나로 바꿀 수 있습니다.

[설치](#설치) | [사용량과 설정](#사용량과-설정) | [스킬 집계](#스킬-집계) | [루틴 알림](#루틴-알림) | [네트워크와 개인정보](#네트워크와-개인정보) | [변경 이력](CHANGELOG.md)

## 설치

[최신 릴리스](https://github.com/KimJinWooDa/ai-taskbar-widget/releases/latest)의 **Source code (zip)**을 풀고 **`install.cmd`**를 실행하세요. Python은 필요 없습니다. 저장소를 복제한 경우에도 같은 방법으로 설치합니다.

```powershell
git clone https://github.com/KimJinWooDa/ai-taskbar-widget.git
```

- 설치 위치는 `%LOCALAPPDATA%\AI-Skill-Widget`입니다. Windows 로그온 예약 작업을 등록하고 Claude Code의 기존 `settings.json`에 스킬 기록과 세션 시작 훅을 추가합니다. 처음 수정하기 전 파일은 `settings.json.skill-widget.bak`으로 남깁니다.
- 직접 빌드한 파일은 `dist\build-manifest.json`의 버전이 소스와 일치하고 두 파일의 SHA-256이 맞을 때만 사용합니다. `install.cmd -FromRelease`로 항상 최신 릴리스를 받을 수 있습니다.
- 실행 파일 두 개 모두 SHA-256을 확인합니다. 재설치할 때는 기존 기록과 로그온 자동 실행 설정을 유지합니다.
- 설치된 위젯은 시작 후 30초에 한 번, 이후 6시간마다 새 버전을 확인합니다. 트레이 메뉴의 **새 버전 자동 설치**를 끄면 업데이트 소식에서 직접 설치할 수 있습니다. v3.22.0부터 다음 버전 업데이트 시 새 위젯이 90초 안에 시작을 확인하지 못하면 이전 파일로 복구를 시도합니다.

**제거**하려면 `uninstall.cmd`를 실행하세요. 기본값은 설정과 기록 보존입니다. `uninstall.cmd -RemovePrivateData`를 실행하면 위젯 설정과 등록한 토큰, 사용량 캐시와 그래프 기록, 위젯 로그, 알림 읽음 상태도 지웁니다. 스킬 DB와 백업, 루틴 원본 로그, AI 앱의 자체 인증 파일은 두 경우 모두 남습니다.

## 사용량과 설정

사용량 바를 누르면 한도별 사용률, 재설정 시각, 마지막 갱신 시각이 나옵니다. 값이 만료되면 새로 조회할 때까지 `—`로 표시합니다. 사용량 영역을 우클릭하면 트레이 메뉴가 열립니다. 바가 잠겨 있거나 숨겨져 있으면 트레이 아이콘에서 각 탭을 열 수 있습니다.

서비스를 고르고 사용률이 높은 순이나 재설정이 빠른 순으로 정렬할 수 있습니다. **90% 이상**을 켜면 한도에 가까운 항목만 남습니다. **잔여율**로 바꾸면 같은 항목을 **10% 이하**로 표시합니다. **표 복사**를 누르면 필터와 정렬을 적용한 목록을 스프레드시트에 붙여 넣을 수 있습니다.

| 설정 | 동작 |
|---|---|
| 표시와 연동 | 표시를 끄면 바에서 숨깁니다. 연동을 끄면 해당 서비스의 사용량 조회를 중지합니다. 스킬 집계는 별도로 동작합니다. |
| 순서와 간략 표시 | 서비스 순서, 한도별 표시 여부, 글자 크기를 조절합니다. 공간이 부족하면 남은 시간을 접고, 그래도 넘치면 뒤쪽 서비스를 바에서 숨깁니다. |
| 사용량 알림 | 70%, 90%, 100%를 넘어설 때와 한도가 실제로 재설정됐을 때 알립니다. 기록 저장은 필요 없습니다. |
| 사용 기록 저장 | 기본값은 꺼짐입니다. 켜면 이 PC에 한도별 표본을 저장하고 93일이 지난 기록을 정리합니다. 끄면 새 표본 저장을 중지합니다. |
| 사용량 그래프 | 사용량 탭에서 서비스 이름을 누르면 24시간, 7일, 30일 변화가 나옵니다. 최근 사용 속도로 계산한 소진 시각은 데이터가 부족하거나 재설정이 더 빠르면 생략합니다. |
| 계정 전환 | Claude는 클립보드의 장수 토큰을 등록합니다. Codex는 기존 `auth.json`이 있는 폴더를 선택합니다. 위젯에서 조회할 계정을 바꾸며 각 앱의 로그인은 유지합니다. |
| 설정 내보내기 | 표시, 언어, 서비스 순서, 알림 설정 등을 JSON으로 옮깁니다. 계정과 토큰, 번역 동의, 기록 저장 동의는 포함하지 않습니다. |

### 창과 단축키

창을 옮기거나 오른쪽 아래 모서리를 드래그하면 위치와 크기를 기억합니다. 상단 탭 옆의 빈 곳을 두 번 누르면 기본 위치와 크기로 돌아갑니다. 사용량 탭에서 **연동 상태** 또는 **사용량 알림 설정**을 누르면 해당 설정으로 바로 이동합니다.

| 단축키 | 동작 |
|---|---|
| `Ctrl+1`부터 `Ctrl+4` | 사용량, 스킬, 알림, 설정 탭으로 이동 |
| `Ctrl+Tab`, `Ctrl+Shift+Tab` | 다음 탭, 이전 탭으로 이동 |
| `F5`, `Ctrl+R` | 현재 탭 새로고침 |
| `Page Up`, `Page Down`, `Home`, `End` | 사용량과 설정에서 한 화면씩 이동하거나 처음과 끝으로 이동 |
| `Ctrl+F` | 스킬과 알림에서 검색어 선택 |
| `Enter`, `↓` | 검색창에서 첫 번째 결과로 이동 |
| `Ctrl+C` | 목록에서 선택한 스킬 이름이나 알림 내용 복사 |
| `Esc` | 검색어를 지우거나 그래프를 닫습니다. 둘 다 없으면 창을 닫습니다. |

## 스킬 집계

앱, 스킬 이름, 기간으로 검색하고 열 제목을 눌러 정렬할 수 있습니다. **CSV 저장**은 현재 목록을 내보냅니다.

| 앱 | 수동 호출 | 자동 호출 |
|---|---|---|
| Claude Code | 슬래시 명령 확장 훅 | `Skill` 도구 호출 훅 |
| Codex | 등록된 `$skill` 이름과 명시적 스킬 입력 | 세션별 `SKILL.md` 읽기를 대화 턴별로 집계한 추정치 |

Codex 세션 경로는 `CODEX_HOME`을 따릅니다. **기록 다시 집계**는 기존 DB를 백업하고 남아 있는 세션에서 누락된 실행을 추가합니다. 원본이 삭제된 세션은 복구할 수 없습니다. 재집계는 자동으로 실행되지 않습니다.

## 루틴 알림

설치된 `notify.ps1`에 제목과 결과를 전달합니다. `-Status`는 `ok` 또는 `error`이며 생략할 수 있습니다.

```powershell
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\.claude\scheduled-tasks\notify.ps1" -Title "빌드" -Message "빌드 완료" -Status ok
```

- 새 알림은 JSON Lines 형식으로 ID, 시각, 제목, 본문, 실행 경로, 상태를 각각 저장합니다. 기존 `[yyyy-MM-dd HH:mm:ss] 제목 | 본문` 형식도 읽습니다. 로그에는 토큰이나 비밀번호를 넣지 마세요.
- `-Run`에는 실행할 파일의 로컬 절대 경로를 지정합니다. 위젯은 사용자가 경로를 확인한 뒤에만 엽니다.
- 제목별로 묶거나 알림을 끌 수 있습니다. 항목을 개별적으로 고정하거나 복사하고, 읽지 않음으로 되돌릴 수 있습니다. 검색 중에는 **전체 읽음**과 **모두 지우기**가 검색 결과에만 적용됩니다. 확인창을 연 뒤 도착한 새 알림과 원본 로그는 그대로 남습니다.
- 2,000줄을 넘으면 새 알림을 포함한 최근 1,000줄을 남깁니다.

| 항목 | 기본 경로 | 환경 변수 |
|---|---|---|
| 로그 | `%USERPROFILE%\.claude\scheduled-tasks\notifications.log` | `CLAUDE_NOTIFY_LOG` |
| 폴더 | `%USERPROFILE%\.claude\scheduled-tasks` | `CLAUDE_NOTIFY_DIR` |
| 읽음 상태 | `%APPDATA%\ClaudeUsageWidget\notifications-read.json` | `CLAUDE_NOTIFY_STATE` |

## 네트워크와 개인정보

| 언제 | 어디로 | 무엇을 |
|---|---|---|
| Claude 사용량 조회 | `api.anthropic.com` | 로그인 토큰으로 잔량만 읽기 |
| Claude 토큰 갱신 | `platform.claude.com` | 만료된 로그인 토큰 갱신 |
| Codex 사용량 조회 | `chatgpt.com` | auth.json 토큰으로 잔량만 읽기 |
| OpenCode 사용량 조회 | `opencode.ai` | OpenCode 로그인 토큰으로 Go 잔량만 읽기 |
| Kimi Code 사용량 조회 | Kimi Code 로컬 서버 (`127.0.0.1`) | 실행 중인 Kimi Code가 계정의 사용량을 조회 |
| Antigravity 사용량 조회 | Antigravity 로컬 서버 (`127.0.0.1`) | 실행 중인 Antigravity가 계정의 모델 한도를 조회 |
| Copilot 사용량 조회 | `api.github.com` | 기존 GitHub CLI 로그인으로 Copilot 한도만 읽기 |
| 업데이트 확인 (6시간마다) | `api.github.com` | 최신 릴리스 버전과 패치노트만 읽기 |
| 업데이트 설치 (자동, 끌 수 있음), `install.cmd` | `github.com` | 릴리스의 새 EXE 다운로드 |
| 업데이트 확인 (소스 실행일 때만) | `raw.githubusercontent.com` | CHANGELOG.md 읽기 |
| 스킬 설명 번역 | `translate.googleapis.com` | 사용자가 번역을 켠 경우 로컬 스킬 설명 |

- Claude의 인증이 만료되면 기존 로그인 파일의 토큰을 갱신할 수 있습니다. 별도로 등록한 장수 토큰은 Windows 계정에 연결된 DPAPI로 암호화합니다.
- 스킬 집계용 훅은 프롬프트나 모델 응답을 저장하지 않습니다. 스킬 이벤트에는 앱, 스킬 이름, 시각, 호출 유형, 세션과 이벤트 식별자가 포함됩니다. 위젯은 `%APPDATA%\ClaudeUsageWidget`의 SQLite DB에 스킬 정보와 기록을 저장합니다.
- Google 번역은 기본으로 꺼져 있습니다. 설정에서 켜면 선택한 스킬의 설명이 자동으로 전송될 수 있습니다. 개인이나 회사에서 작성한 스킬도 포함됩니다.
- 사용량 기록은 서비스, 계정 구분용 해시, 한도 이름, 사용률, 측정 시각, 재설정 시각만 저장합니다. 원본 루틴 알림은 PC에 남습니다.

## 개발 빌드

Windows와 Python 3.11을 사용합니다.

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -s tests
.\build.ps1
python tests/smoke_build.py
```

버전과 변경 이력을 갱신하고 해당 커밋에 `vX.Y.Z` 태그를 푸시하면 GitHub Actions가 버전 일치 여부, 회귀 테스트, 빌드된 위젯과 훅의 실행을 확인한 뒤 릴리스를 게시합니다.

## 크레딧

[CodexBar](https://github.com/steipete/CodexBar),
[SkillsBar](https://github.com/amandeepmittal/skillsbar),
[claude-skills-management](https://github.com/hardness1020/claude-skills-management),
[Claude Code hooks](https://code.claude.com/docs/en/hooks),
[Codex hooks](https://learn.chatgpt.com/docs/hooks),
[Kimi Code 사용량](https://www.kimi.com/code/docs/en/kimi-code/membership.html),
[OpenCode Go](https://opencode.ai/docs/go/)

<sub>기존 `claude-taskbar-widget`의 작업표시줄 결합, 배경 위장, 전체화면 처리 코드를 바탕으로 만들었습니다.</sub>

---

<div align="center">

**이 위젯이 쓸만했다면, ⭐ 하나가 다음 버전을 만듭니다.**

<sub>Anthropic 및 OpenAI와 무관한 비공식 도구입니다 | [MIT License](LICENSE)</sub>

</div>
