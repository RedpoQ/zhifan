# StudyWorkbenchPage P1 Active Learning Flow Design Assets

This directory stores Stitch exports for the P1 StudyWorkbenchPage active learning flow redesign.

These files are design references, not production frontend source.

## States

### 01-answering-state

Before answer submission.

Main behavior:

- Show current learning unit.
- Show the question.
- Show answer input.
- Main action: submit answer.
- Next question is disabled.
- Do not show feedback, source evidence, reference answer, or weakness items before submission.

### 02-feedback-not-final-question

After answer submission, when the current question is not the last question in the current round.

Main behavior:

- Show readonly user answer.
- Show feedback.
- Show source_refs: page, chunkId, excerpt.
- Show newly generated weakness item.
- Main action: next question.

### 03-feedback-final-question

After answer submission, when the current question is the last question in the current round.

Main behavior:

- Show readonly user answer.
- Show feedback.
- Show source_refs: page, chunkId, excerpt.
- Show newly generated weakness item.
- Main action: finish round.
- Do not show next question.

## Implementation rule

Do not copy Stitch HTML directly into production code.

Use `code.html` as layout and styling reference only.

The real implementation must be done in the existing React / TypeScript frontend:

- `frontend/src/pages/StudyWorkbenchPage.tsx`
- existing API clients
- existing route `/study/:documentId`
- existing document context helpers
- existing answer submission and weakness APIs

P1 default real question type remains short-answer / recall.

Do not fake unsupported multi-question types.
