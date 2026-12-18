#!/usr/bin/env bash
# Regression tests and a no-provider browser journey, optionally with native readback.
set -euo pipefail
cd "$(dirname "$0")/.."

desktop=0
case "$*" in
  "") ;;
  --desktop) desktop=1 ;;
  *) echo 'Usage: bash scripts/verify-linux.sh [--desktop]' >&2; exit 2 ;;
esac
if [[ $(uname -s) != Linux || -n ${WSL_INTEROP:-} ]]; then
  echo 'BLOCKED: native Linux required' >&2
  exit 1
fi
if ((desktop)) && [[ -z ${WAYLAND_DISPLAY:-}${DISPLAY:-} ]]; then
  echo 'BLOCKED: --desktop needs a graphical session' >&2
  exit 1
fi

bash scripts/verify.sh cross \
  --backend-test tests/test_study_thread_explainer_practice.py \
  --backend-test tests/test_no_key_recall.py \
  --frontend-test src/components/workspace-host/PracticeTabContent.test.tsx \
  --frontend-test src/components/study-thread/ThreadPracticePackPane.test.tsx \
  --frontend-test src/lib/review/today-queue.test.ts \
  --frontend-test src/pages/TodayDeskPage.test.tsx \
  --frontend-test src/pages/StudyCollections.self-test.test.tsx \
  --frontend-test src/pages/DueReviewPage.test.tsx

exec bash scripts/with-accept-port.sh env VERIFY_BROWSER=1 VERIFY_DRIVER=playwright \
  VERIFY_LINUX_DESKTOP="$desktop" bash scripts/verify-backend-flow.sh
