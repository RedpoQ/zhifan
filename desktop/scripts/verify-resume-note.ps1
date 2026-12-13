# Loaded by the Windows verification driver only for the opt-in resume-note journey.
function Invoke-ResumeNoteJourney {
  $ctx = @{ Socket = $facts.socket; Session = "$Session-resume-note"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  $fixture = [ordered]@{
    file = 'resume-note.md'
    markdown = "# Transfer invariant`n`nA transfer credits one account and debits another. Their combined balance does not change."
    note = '转账前后，两账户的余额之和不变。'
    draft = '还没想清楚的一句草稿：是不是只要总额不变就够了？'
    threadId = ''
    documentId = ''
    unitId = ''
  }
  $page = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'resume-note-page.js') -Raw -Encoding utf8
  $stages = [ordered]@{}
  $watch = [Diagnostics.Stopwatch]::StartNew()
  function Run-Stage([string]$Name, [scriptblock]$Body) {
    $started = $watch.ElapsedMilliseconds
    try { & $Body } finally { $stages[$Name] = $watch.ElapsedMilliseconds - $started }
  }
  function Invoke-ResumePage([string]$Step) {
    $inputJson = ConvertTo-Json -InputObject $fixture -Compress
    $result = Eval-Page "return JSON.stringify({value: await ($page)('$Step',$inputJson)})"
    return ($result | ConvertFrom-Json).value
  }
  function Read-NoteRowCounts {
    # Drafts live in the page's local storage, so these two counts must not move
    # when one is typed: a moving count would mean the draft reached the database.
    $rows = Invoke-DbQuery @'
SELECT (SELECT count(*) FROM notes WHERE deleted_at IS NULL) AS notes,
       (SELECT count(*) FROM note_revisions) AS revisions
'@
    if ($rows.error -or $rows.items.Count -ne 1) { throw "Could not count note rows: error=$($rows.error)" }
    return $rows.items[0]
  }
  function Read-LinkedNote {
    # Only the isolated read-only SQLite connection, never an input to page navigation.
    $rows = Invoke-DbQuery @'
SELECT t.id AS thread, d.id AS document, u.id AS unit, n.id AS note,
       n.current_revision AS revision, r.body_markdown AS body,
       (SELECT count(*) FROM provider_calls) AS providerCalls
FROM study_threads t
JOIN documents d ON d.id=json_extract(t.source_json, '$.documentId')
JOIN learning_units u ON u.id=json_extract(t.source_json, '$.learningUnitId') AND u.document_id=d.id
JOIN notes n ON n.id=t.note_id AND n.deleted_at IS NULL
JOIN note_revisions r ON r.note_id=n.id AND r.revision=n.current_revision
WHERE d.file_name='resume-note.md' AND t.deleted_at IS NULL
'@
    if ($rows.error -or $rows.items.Count -ne 1) { throw "Expected one linked note for this material: rows=$($rows.items.Count) error=$($rows.error)" }
    $row = $rows.items[0]
    if ($row.document -cne $fixture.documentId -or $row.unit -cne $fixture.unitId -or $row.thread -cne $fixture.threadId -or $row.body -cne $fixture.note -or $row.providerCalls -ne 0) {
      throw "Readback mismatch: thread=$($row.thread) revision=$($row.revision) providerCalls=$($row.providerCalls)"
    }
    return $row
  }
  try {
    Run-Stage 'start' {
      $null = Start-Host $ctx
      Open-Session $ctx
      Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'Home on the fresh profile'
    }
    $opened = Run-Stage 'importAndOpenThread' { Invoke-ResumePage 'import' }
    $fixture.threadId = $opened.threadId
    $fixture.documentId = $opened.documentId
    $fixture.unitId = $opened.unitId
    if (-not $fixture.threadId) { throw 'No thread ID on the visible workbench route' }
    $saved = Run-Stage 'saveNote' { Invoke-ResumePage 'save' }
    $before = Run-Stage 'checkSavedFacts' { Read-LinkedNote }
    Add-Check 'resume-note-imported-and-saved' $true "document=$($before.document) unit=$($before.unit) thread=$($before.thread) note=$($before.note) $saved"
    Run-Stage 'closeAndRestart' {
      $closed = Stop-Host $ctx 'resume-note: close before reopening'
      if ($closed -ne 'closed by CloseMainWindow') { throw "Expected a normal window close, got: $closed" }
      $null = Start-Host $ctx
      Open-Session $ctx
      # Socket readiness precedes the initial WebView navigation; only poll a read until Home has mounted.
      Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'Home on the restarted profile'
    }
    $resumed = Run-Stage 'homeContinueAndRead' { Invoke-ResumePage 'resume' }
    $after = Run-Stage 'checkRestoredFacts' { Read-LinkedNote }
    Add-Check 'resume-note-visible-after-restart' ($resumed.thread -ceq $before.thread) "Home Continue thread=$($resumed.thread), exact text visible"
    Add-Check 'restart-no-password-field' ([int]$resumed.passwordFields -eq 0) "input[type=password] count=$($resumed.passwordFields)"
    $same = $before.note -ceq $after.note -and $before.document -ceq $after.document -and $before.unit -ceq $after.unit -and $before.revision -eq $after.revision
    Add-Check 'resume-note-same-persisted-facts' $same "document=$($after.document) unit=$($after.unit) note=$($after.note) revision=$($after.revision)"
    Add-Check 'resume-note-no-provider-calls' ($after.providerCalls -eq 0) "provider_calls=$($after.providerCalls)"

    # 未保存的草稿：写入编辑器但不保存，关窗口再开要能继续；库里的笔记行不许因此变化。
    $beforeDraft = Run-Stage 'draftCountsBefore' { Read-NoteRowCounts }
    $typed = Run-Stage 'typeDraft' { Invoke-ResumePage 'draft' }
    Add-Check 'resume-note-draft-typed-not-saved' ($typed.draft -ceq $fixture.draft) "typed=[$($typed.draft)] status=[$($typed.status)]"
    Run-Stage 'closeAndRestartForDraft' {
      $closedAgain = Stop-Host $ctx 'resume-note: close with an unsaved draft'
      if ($closedAgain -ne 'closed by CloseMainWindow') { throw "Expected a normal window close, got: $closedAgain" }
      $null = Start-Host $ctx
      Open-Session $ctx
      Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'Home on the profile restarted with a draft'
    }
    $restored = Run-Stage 'homeContinueAndReadDraft' { Invoke-ResumePage 'resume-draft' }
    $firstRestart = Run-Stage 'draftCountsAfterFirstRestart' { Read-NoteRowCounts }
    Add-Check 'resume-note-draft-kept-after-restart' ($restored.text -ceq $fixture.draft) "thread=$($restored.thread) restored=[$($restored.text)]"

    # 关闭窗口时草稿会被冲刷成一次 revision（切页不丢稿是有意的设计），所以这里不要求
    # 行数不变；要求的是**不重复**：再关一次再开一次，行数不许再动。
    Run-Stage 'closeAndRestartAgain' {
      $thirdClose = Stop-Host $ctx 'resume-note: close a second time with the same draft'
      if ($thirdClose -ne 'closed by CloseMainWindow') { throw "Expected a normal window close, got: $thirdClose" }
      $null = Start-Host $ctx
      Open-Session $ctx
      Wait-Page 'return !!document.querySelector("[data-testid=today-quick-start]")' 'Home on the third launch'
    }
    $again = Run-Stage 'homeContinueAndReadDraftAgain' { Invoke-ResumePage 'resume-draft' }
    $secondRestart = Run-Stage 'draftCountsAfterSecondRestart' { Read-NoteRowCounts }
    Add-Check 'resume-note-draft-still-visible-after-second-restart' ($again.text -ceq $fixture.draft) "thread=$($again.thread) restored=[$($again.text)]"
    Add-Check 'resume-note-draft-written-at-most-once' `
      ($firstRestart.notes -eq $secondRestart.notes -and $firstRestart.revisions -eq $secondRestart.revisions) `
      "revisions $($beforeDraft.revisions)->$($firstRestart.revisions)->$($secondRestart.revisions); notes $($beforeDraft.notes)->$($firstRestart.notes)->$($secondRestart.notes)"
    $facts['resumeNote'] = $after
    $facts['resumeNoteDraft'] = [ordered]@{
      restored = $restored.text
      beforeRevisions = $beforeDraft.revisions
      firstRestartRevisions = $firstRestart.revisions
      secondRestartRevisions = $secondRestart.revisions
      notes = $secondRestart.notes
    }
  } finally {
    Run-Stage 'close' { $null = Stop-Host $ctx 'resume-note journey end' }
    $facts['resumeNoteStageMs'] = $stages
    $facts['resumeNoteJourneyMs'] = $watch.ElapsedMilliseconds
    Get-HostStderr $ctx | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\resume-note-host-stderr.log')
  }
}
