#!/usr/bin/env bash
# 회원 전용 구간의 서버 사본(Firestore reports_paid — 함수 getReport 가 로그인 회원에게 준다)을 main 의 봉인 파일에 맞춘다.
# 리포트를 쓰는 작업 파일이 결과를 올린 뒤(scripts/push_main.sh 다음) 부르고, 워치독이 30분마다 다시 맞춘다(2026-12-03).
#
#   bash scripts/publish_main.sh
#
# main 에 올라간 판으로만 맞춘다 — 이 작업의 작업 폴더에는 올리지 못한 글(올리기 실패)이나 rebase 로 섞인 판이 남아 있을 수 있다.
# 그래서 origin/main 을 따로 받아(git worktree) 그 판의 scripts/report_store.py publish 를 돌린다.
# REPORTS_KEY(🔑 리포트 열쇠 받기 단계)와 GCP_SA_KEY 가 있어야 한다. 실패해도 작업을 실패로 끝내지 않는다 — 다음 실행 · 워치독이 맞춘다.
set -u
if [ -z "${REPORTS_KEY:-}" ] || [ -z "${GCP_SA_KEY:-}" ]; then
  echo "::warning::열쇠가 없어 회원 전용 구간의 서버 사본을 맞추지 않았다 — 워치독이 맞춘다"
  exit 0
fi
dir=$(mktemp -d)
if git fetch -q origin main && git worktree add -q --detach "$dir/main" FETCH_HEAD; then
  python3 "$dir/main/scripts/report_store.py" publish || echo "::warning::회원 전용 구간의 서버 사본을 맞추지 못했다 — 워치독이 맞춘다"
  git worktree remove --force "$dir/main" >/dev/null 2>&1 || true
else
  echo "::warning::main 을 받지 못해 회원 전용 구간의 서버 사본을 맞추지 않았다 — 워치독이 맞춘다"
fi
rm -rf "$dir"
exit 0
