#!/usr/bin/env bash
# 올리기 전에 도는 검사를 한 자리에 모은다.
#
# 왜 필요한가. 검사가 여덟 군데에 흩어져 있어서 "전부 돌린다" 는 것이 사람의
# 기억에만 있었다. 실제로 그 때문에 하나가 새어 나갔다 — stamp_assets.py 는
# 배포 전에 돌려야 하는데 아무도 안 돌려서, 자바스크립트 7개의 캐시 주소가
# 옛것에 묶여 있었다. 고쳐 올려도 다시 온 사람은 옛 파일을 계속 쓰고 있었다.
#
#   bash scripts/check_all.sh
#
# 처음 한 번은 검사용 꾸러미를 깔아야 한다(저장소에는 넣지 않는다).
#
#   npm install --no-save jsdom playwright-core firebase firebase-tools @firebase/rules-unit-testing
set -uo pipefail
cd "$(dirname "$0")/.."

bad=0
red()  { printf '\033[31m%s\033[0m\n' "$1"; }
pass() { printf '  ✔ %s\n' "$1"; }

run() {                       # run <이름> <명령…>
  local name="$1"; shift
  local out rc
  out=$("$@" 2>&1); rc=$?
  if [ $rc -eq 0 ]; then
    pass "$name — $(echo "$out" | grep -E '통과 [0-9]+|PASS *[0-9]+ *FAIL' | tail -1)"
  else
    red "  ✘ $name"
    echo "$out" | grep -E "FAIL|❌|Error" | head -6 | sed 's/^/      /'
    bad=1
  fi
}

echo "── 결제 (서버 쪽 로직) ──"
for f in functions/tests/*.mjs; do run "$(basename "$f")" node "$f"; done

echo "── 화면 (스테이징·실사이트) ──"
# 폴더째 훑으므로 새 검사를 넣으면 여기 손대지 않아도 같이 돈다.
# auth-table 은 로그인·회원가입 — 화면 넷과 모듈 다섯에 걸쳐 있어
# 한 화면만 보고 고치면 나머지가 남는다.
for f in staging/tests/*.mjs; do run "$(basename "$f")" node "$f"; done

echo "── 사이트 전체 ──"
run "호출부"        node scripts/check_calls.mjs
run "번역"          node scripts/check_i18n.mjs
run "SEO·구조"      python3 scripts/check_seo.py
# 사업자 정보는 34개 푸터에 같은 내용이 들어가야 한다. 스크립트는
# 있었지만 아무도 안 돌려서 스테이징 15개가 [상호]·[000-00-00000]
# 같은 자리표시자를 달고 오래 서 있었다. 어긋나면 여기서 막는다.
run "사업자 정보"   python3 scripts/patch_biz_footer.py --check
# 사이트 꼬리와 결제 · 약관 안내 메일의 사업자 표시가 같은지, 통신판매업 신고번호 · 대표전화 없이 유료 시행일(PAID_LIVE)에
# 실사이트를 만들지 않는지(2026-11-25 · 전자상거래법 제10조 · 제13조).
run "통신판매 표시" python3 scripts/tests/biz_sell_test.py
run "헤더(스테이징)" python3 scripts/patch_header.py staging --check
run "스테이징 생성기" python3 scripts/build_staging.py --check
# 실사이트(루트)도 2026-10-03 부터 같은 생성기의 결과다(live 모드 · 멤버십 없음). 손으로 고친 페이지가 생성기와 어긋나거나,
# 멤버십 · 스테이징 흔적(pricing · paywall · STAGING 띠 · 시안 주소)이 실사이트에 실리면 여기서 막는다.
run "실사이트 생성기" python3 scripts/build_live.py --check
# 종목 페이지(stock/{종목코드}.html)도 2026-10-03 부터 같은 생성기의 결과다 — 종목마다 미리 만든다. 머리 · 꼬리 · 모듈 도장 ·
# 공용 파일이 생성기와 어긋나면 막는다(종목이 늘거나 준 직후의 몇 장은 자동 작업이 맞출 때까지 알리기만 한다).
run "종목 페이지"   python3 scripts/build_stock_static.py --check
# 옛 로봇용 사본(r/)은 새 주소로 보내는 껍데기다. 옛 생성기를 되살리거나 손으로 고치면 여기서 걸린다(r/ 를 지우는 날 이 줄도 뺀다).
run "옛 주소 r/"    python3 scripts/retire_r_pages.py --check
run "헤더(실사이트)" python3 scripts/patch_header.py . --check
# 푸터의 면책 상자는 2026-09-24 에 뺐다(무료라 법정 의무 없음 · 리포트 본문 한 줄과 약관 제15조만 남김).
# 옛 페이지를 복사해 오면 되살아나므로 여기서 잡는다. 유료화 때는 scripts/strip_footer_disclaimer.py 머리말 참고.
run "푸터 면책"     python3 scripts/strip_footer_disclaimer.py --check
run "라이트 팔레트" python3 scripts/patch_light_palette.py --check
# 업종 분석은 분기에 한 번만 돈다. 무엇이 어긋나도 다음 분기까지 아무도
# 모르므로(실제로 7·8월 예정 실행이 아무것도 안 하고 성공으로 끝났다)
# 요금 창구·일정·화면 안내가 서로 맞는지 여기서 본다.
run "업종 분석"     python3 scripts/check_sectors.py
# 2026-10-08 보완(기준일 · 상위 종목 분기 실적 · 출처 0건 · 글자 검사)을 가짜 배치로 실제로 돌려 본다 — 돈이 들지 않는다.
run "업종 분석 생성기" python3 scripts/tests/sectors_gen_test.py
# 접근 규칙은 화면과 서버 사이의 마지막 문이다. 여기가 열려 있으면 앞의
# 검사를 아무리 통과해도 소용이 없다 — 콘솔에서 구독을 PRO 로 고쳐 쓴다.
# 에뮬레이터(자바)가 없으면 스스로 건너뛴다.
run "접근 규칙"     bash scripts/check_rules.sh
# 자바스크립트를 고쳐 놓고 캐시 주소를 안 바꾸면, 다시 온 사람은 옛 파일을
# 계속 쓴다. 코드는 고쳐졌는데 화면은 안 바뀌는, 원인을 찾기 제일 어려운
# 종류의 버그다. 올리기 전에 여기서 잡는다.
run "캐시 주소"     python3 scripts/stamp_assets.py --check

echo "── 리포트 숫자 ──"
# 항등식만 보면 틀린 값끼리 맞아떨어지는 것을 못 잡는다. 삼성생명 BPS 가
# KRX 공식값의 2.3배인데 PBR×BPS=주가 는 통과했다. 그래서 같은 값을 서로
# 다른 재료로 만들어 맞대 본다 — 업종별 173종목 표본으로 본다.
run "숫자 삼각대조" python3 scripts/verify_numbers.py --quiet --max 8
# 검사가 '0건' 을 내면 멀쩡한 것과 검사가 헛도는 것이 똑같이 생겼다.
# 값을 일부러 망가뜨려 넣고 진짜로 걸리는지 확인한다.
run "검증기 자체"   python3 scripts/tests/verify_numbers_test.py
run "금액 표기"     python3 scripts/tests/number_spacing_test.py
run "밸류 합치기"   python3 scripts/tests/merge_valuation_test.py
run "본문 금지표현" python3 scripts/tests/check_report_text_test.py
# 작성 재료 — 공시 실적을 본문 표기로 · 연속 · 전환을 코드가 센다 · 회사 영문명(2026-10-10). 재료를 그대로 옮긴 문장이
# 금액 · 연속 연수 검사를 통과하는지, 지시문에 원자료 · 새던 말이 없는지 본다.
run "작성 재료"     python3 scripts/tests/fin_material_test.py
run "브리핑 일정"   python3 scripts/tests/calendar_data_test.py
run "브리핑 뉴스"   python3 scripts/tests/news_data_test.py
run "금통위 일정"   python3 scripts/tests/bok_schedule_test.py
run "GA4 수집"     python3 scripts/tests/ga4_data_test.py
run "성과 보고"    python3 scripts/tests/marketing_report_test.py
run "마케팅 MCP"  python3 scripts/tests/marketing_mcp_test.py
run "마케팅 시트"  python3 scripts/tests/marketing_sheet_test.py
# 마케팅 숫자는 공개 실행 기록(로그 · 요약 칸)에 찍지 않는다(2026-10-06 사장 "외부에서 우리 마케팅 데이터를 보면 안되지").
# 물어보기 · 주간 보고의 단계를 가짜 숫자로 실제로 돌려 기록에 숫자가 안 나오는지, 잠긴 답이 묻는 쪽 열쇠로만 열리는지 본다.
run "마케팅 숫자 잠금" python3 scripts/tests/marketing_seal_test.py
# 한국거래소 로그인 아이디(2026-10-08) — pykrx 가 로그인 때 찍는 아이디가 data/ 기록 파일로 커밋돼 공개 저장소에 올라갔다.
# 로그인 정보를 쓰는 단계의 기록이 가림 필터를 거치는지, 저장소에 가리지 않은 아이디가 남았는지 본다.
run "로그인 아이디 가림" python3 scripts/tests/krx_id_test.py
# 네이버 수집 요청(2026-10-26) — 사이트맵의 종목 페이지만, 손으로 한 번만 보내는지(예약 실행이면 멈춘다) 가짜 네이버로 받아 본다.
run "네이버 수집 요청" python3 scripts/tests/naver_indexnow_test.py
run "집계 제외"    node tests/analytics-optout.test.mjs
run "행동 기록"    node tests/analytics-events.test.mjs
run "브리핑 생성"   python3 scripts/test_brief_gen.py
# 모닝브리핑 지난 호(2026-10-04) — 아침 작업의 render_brief 가 발행할 때 호수를 적고 지난 호(그날 호 · 전날 호의 '다음 호' · 목록)를
# 만드는지, 그것이 멈춰도 발행은 계속되는지, render_brief 가 쓴 brief.html 이 실사이트 생성기 결과와 같은지 자료 사본으로 본다.
run "브리핑 지난 호" python3 scripts/tests/brief_archive_flow_test.py
# 생성기는 DART·KRX 를 부르고 요금이 나가서 통째로 못 돌린다. 그래서 분모를
# 되묻는 블록만 원문에서 꺼내 실제 값으로 돌려 본다 — 틀렸던 종목은 고쳐지고
# 맞았던 종목(삼성생명)은 안 건드리는지.
run "생성기 분모"   python3 scripts/tests/bps_denominator_test.py
# 주문→상태 파일→회수, 대상 선정(갱신 기준일·hold·fail·skip·진행 중), DART 한도
# 구분, 그리고 실제로 났던 숫자 결함 세 가지(보해양조·지엘팜텍·한울앤제주)를
# 가짜 DART·가짜 배치로 돌린다. 8월 20일 사고(배치 ID 유실)가 다시 나면 여기서 잡힌다.
run "리포트 파이프라인" python3 scripts/tests/reports_pipeline_test.py
# 2026-10-03 공시 트리거가 목록 색인만 보고 08:57 회수분 9개 종목을 09:38 에 다시 주문했다(색인은
# 워치독 동기화 때만 고쳐진다). 대상 판단이 리포트 파일의 날짜도 보는지, 사용량이 남지 않던 생성기
# (옛 생성기 · 신규 상장용 배치)가 기록하는지, 80분을 넘긴 배치를 다음 실행이 먼저 받는지 본다.
run "리포트 주문"   python3 scripts/tests/report_orders_test.py
# 2026-11-18 사장 "상장 당일에 리포트를 뿌려야 유입이 많이 되는데" — 한국거래소 '신규상장' 안내(상장 이틀 전 오후)로 종목코드를 미리 알아
# 상장 전에 쓰고 게시한다. 안내 · 공모 목록 읽기, 지시문 공모 판, 생성기 연결, 리포트 정리 · 색인 · 사이트맵 · 페이지 색인 예외, 작업 파일을 본다.
run "상장 전 리포트" python3 scripts/tests/ipo_reports_test.py
# 리포트 표현 교정(걸린 문장만 · 배치) — 숫자를 바꾸거나 그 사이 다시 쓰인 글을 덮지 않는지 · 작업 파일(2026-11-23)
run "표현 교정 도구" python3 scripts/tests/repair_rules_test.py
# 리스크 요인 나누기(약세 요인과 같은 사안만 · 배치) — 새 수치 · 약세 요인의 수치 · 다른 칸 문장 · 검사 위반 · 그 사이 다시 쓰인 글을 막는지(2026-11-26)
run "리스크 나누기" python3 scripts/tests/split_risks_test.py
# 2026-11-12 공시 트리거 실행이 리포트 106편을 쓰고도 main 에 올리지 못했다 — 같은 날 실패 기록 두 파일을 rebase 가 이름 바꿈으로
# 읽어 충돌했고, 재시도는 멈춘 rebase 를 거두지 않았고, 다섯 번 모두 실패해도 성공으로 끝났다. 진짜 git 저장소로 그 장면을 다시 만든다.
run "결과 올리기"   python3 scripts/tests/push_main_test.py
# 회원 전용 구간(실적 분석 ~ 종합 의견)은 공개 파일에 없고 봉인돼 있다(2026-12-03 사장 "숨겨야지") — 봉인 · 나누기 · 저장 · 점검 ·
# 전수(공개 파일에 그 구간 0) · 작업 파일(열쇠 받기 · 봉인 폴더 커밋 · 서버 사본 맞추기). 미리보기가 화면과 같은지는 teaser-parity.test.
run "회원 전용 구간 봉인" python3 scripts/tests/report_store_test.py
# 2026-10-27 공시 조회 라이브러리가 숫자 6자리만 종목코드로 봐서, 영문이 섞인 종목코드('0011A0') 36개 종목이 재무제표를
# 못 받아 새 형식 리포트에서 생성 불가로 빠져 있었다. 공시 객체를 직접 만드는 자리가 생기거나 생성 불가 기록이 다시 쌓이면 걸린다.
run "공시 종목코드" python3 scripts/tests/dart_reader_test.py
# 2026-10-08 사장 "무조건 batch API만 · 모닝브리핑 제외". 즉시 호출(값 두 배)이 예약 작업 둘(신규 상장의 업종 분류 ·
# 마케팅 주간 보고)과 리포트 회수 단계 보정에 남아 있었다. 즉시 호출 자리가 새로 생기거나, 옛 스크립트에 예약이 걸리면 여기서 걸린다.
run "배치 전용"     python3 scripts/tests/batch_only_test.py
# 2026-10-27 사장 "예전에는 100편에 10달러도 안 들었다 · 이유를 찾아라". 계정 전체의 배치 비용을 결과에서 다시 세는 점검
# (💵 배치 비용 점검 · 돈 안 듦)이 모델을 부르지 않고, 성공한 요청만 배치 단가로 세는지.
run "배치 비용 점검" python3 scripts/tests/batch_cost_audit_test.py
# 같은 날 사장 "저번 분기 전 종목 작성에 10만원". 콘솔의 실제 청구 기록을 관리자 키로 받는 조회(billing)가 금액을 잠가서만 찍고,
# 관리자 키를 그 단계에만 넘기는지.
run "청구 내역 조회" python3 scripts/tests/billing_report_test.py
# 2026-11-05 사장 "firebase에서 과금되기 시작했는데 … 왜 그 요금이 나왔는지". 함수 배포가 배포마다 같은 값으로 비밀값 새 버전을
# 만들어 139개가 쌓였고(Secret Manager 는 켜짐 · 꺼짐 버전마다 달마다 80.6원 · 6개 무료) 9월부터 달마다 8,500 ~ 10,700원이 나갔다.
# 배포가 다시 버전을 쌓거나, 옛 버전 정리가 함수가 쓰는 버전을 지우거나 값을 읽으면 여기서 걸린다.
run "비밀값 버전 정리" python3 scripts/tests/secret_versions_test.py
# 2026-10-29 사장 "전 종목 다시 작성해도 20만원 이하". 설정(모델 · 웹 검색 횟수 · 사고 깊이)별 실제 사용량을 재는 시험(🧪 리포트
# 비용 시험)이 리포트 v2 와 같은 요청을 내고, 공식 단가로 세고, 아무것도 저장하지 않는지.
run "리포트 비용 시험" python3 scripts/tests/report_trial_test.py
# 같은 날 티앤이코리아 업종이 '기타'로 굳었다(상장 당일 공시 업종코드 없음). 업종코드가 없으면 리포트의 회사 설명을 주고,
# 근거 없이 나온 '기타'는 캐시에 적지 않는지.
run "업종 분류" python3 scripts/tests/classify_sectors_test.py
# 분기 창·TTM 롤포워드 — 시즌마다 최신 분기가 표에 들어오는지.
run "분기 창"       python3 scripts/test_quant_quarters.py
# 시세 원본(FinanceData KRX 캐시 CSV)이 2026-09-08 부터 404 가 됐는데, 수집기가
# 조용히 8일을 거슬러 올라가 09-07 CSV 를 읽고서 dataDate 에는 09-09 를 찍었다.
# 2,686 종목 전부가 사흘간 틀린 날짜를 달고 게시됐고 아무도 몰랐다. 라벨이
# 데이터에서 나오는지, 원본이 죽으면 살아 있는 경로로 넘어가는지 여기서 본다.
run "시세 신선도"   python3 scripts/tests/data_freshness_test.py

echo
if [ $bad -eq 0 ]; then
  echo "전부 통과."
else
  red "실패가 있다 — 올리지 말 것."
fi
exit $bad
