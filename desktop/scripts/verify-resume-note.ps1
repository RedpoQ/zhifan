# Loaded by the Windows verification driver only for the opt-in resume-note journey.
function Invoke-ResumeNoteJourney {
  $ctx = @{ Socket = $facts.socket; Session = "$Session-resume-note"; Proc = $null; Stdout = $null; Stderr = $null; Started = $null }
  $fixture = [ordered]@{
    file = 'resume-note.md'
    markdown = "# Transfer invariant`n`nA transfer credits one account and debits another. Their combined balance does not change."
    note = '转账前后，两账户的余额之和不变。'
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
    Add-Check 'resume-note-visible-after-restart' ($resumed -ceq $before.thread) "Home Continue thread=$resumed, exact text visible"
    $same = $before.note -ceq $after.note -and $before.document -ceq $after.document -and $before.unit -ceq $after.unit -and $before.revision -eq $after.revision
    Add-Check 'resume-note-same-persisted-facts' $same "document=$($after.document) unit=$($after.unit) note=$($after.note) revision=$($after.revision)"
    Add-Check 'resume-note-no-provider-calls' ($after.providerCalls -eq 0) "provider_calls=$($after.providerCalls)"
    $facts['resumeNote'] = $after
  } finally {
    Run-Stage 'close' { $null = Stop-Host $ctx 'resume-note journey end' }
    $facts['resumeNoteStageMs'] = $stages
    $facts['resumeNoteJourneyMs'] = $watch.ElapsedMilliseconds
    Get-HostStderr $ctx | Set-Content -Encoding utf8 (Join-Path $stage 'evidence\resume-note-host-stderr.log')
  }
}
