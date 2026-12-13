#Requires -Version 7
<#
.SYNOPSIS
Proves that each pure judgment inside `verify-windows.ps1` can go red.

.DESCRIPTION
A check that cannot fail is not a check. Four of the coach journey's assertions
were tautologies (a three-clause `-or` with a permanently true clause, a
`failureRunRows` that was initialised to 0 and never written, a message count
that grows on its own, and a data root one level too deep that silently skipped
the copy), so their "13/13 PASS" said much less than it read.

This script parses the driver, defines only its `Test-*` judgments in this scope,
and hands each one the evidence the review called broken along with the mutated
versions of that evidence. Every judgment must answer TRUE for the honest shape
and FALSE for each mutation. A judgment that stays true on broken evidence exits
1 and names the mutation it accepted.

It needs Windows PowerShell 7 and nothing else: no stage, no host, no model.

    pwsh -NoProfile -File desktop/scripts/falsify-windows-assertions.ps1
#>

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$source = Join-Path $PSScriptRoot 'verify-windows.ps1'
if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
  throw "cannot find the driver this script proves: $source"
}
$parseErrors = $null
$tokens = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($source, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count -gt 0) {
  throw "cannot parse ${source}: $($parseErrors[0].Message) (line $($parseErrors[0].Extent.StartLineNumber))"
}

# The judgments are named here on purpose: renaming one in the driver without
# teaching this script must fail, not silently stop proving anything.
$wanted = @(
  'Test-SnapshotDataRoot',
  'Test-AppProvidersMatchDatabase',
  'Test-CoachHistoryCarried',
  'Test-CoachSyncRefusalHonest',
  'Test-CoachFailedRunHonest',
  'Test-CoachSwitchHonest'
)
$defined = @{}
foreach ($function in $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) {
  if ($wanted -contains $function.Name) { $defined[$function.Name] = $function }
}
foreach ($name in $wanted) {
  if (-not $defined.ContainsKey($name)) {
    throw "$name is not defined in $source; this script proves judgments that no longer exist"
  }
}
foreach ($name in $wanted) {
  . ([scriptblock]::Create($defined[$name].Extent.Text))
}

$honestSnapshot = @{
  DbCopied = $true
  Copied = @('documents', 'wrong_questions')
  Missing = @()
}
$honestProviders = @{
  AppIds = @('mimo', 'magpie-local')
  AppActive = 'magpie-local'
  DbIds = @('mimo', 'magpie-local')
  DbActive = 'magpie-local'
}
$honestHistory = @{
  Turn1Messages = 0
  Turn2Messages = 2
  Turn2HasOlder = $false
  FirstRole = 'user'
  FirstContent = '我数学基础一般，想学导数但不知道从哪里开始。'
  Question = '我数学基础一般，想学导数但不知道从哪里开始。'
  ReplyRole = 'assistant'
  ReplyChars = 312
}
$honestSyncRefusal = @{
  Status = 503
  Code = 'MODEL_NOT_CONFIGURED'
  MessageDelta = 0
  SuccessfulCalls = 0
}
$honestFailedRun = @{
  State = 'failed'
  Code = 'AUTH_INVALID'
  Http = 401
  RunRows = 1
  RowState = 'failed'
  RowCode = 'AUTH_INVALID'
  RowFinish = 'error'
  AssistantRows = 0
  SuccessfulCalls = 0
}
$honestSwitch = @{
  State = 'completed'
  RowState = 'completed'
  UsedProviders = @('mimo')
  LeftIds = @('mimo')
  AssistantRows = 1
}

function Merge([hashtable]$Base, [hashtable]$Change) {
  $copy = @{}
  foreach ($key in $Base.Keys) { $copy[$key] = $Base[$key] }
  foreach ($key in $Change.Keys) { $copy[$key] = $Change[$key] }
  return $copy
}

$cases = @(
  # --- the snapshot copies the app's own data root, or says why it cannot ------
  @{ Name = 'Test-SnapshotDataRoot'; Evidence = $honestSnapshot; Expected = $true
     Why = '库与 documents/wrong_questions 都在' }
  @{ Name = 'Test-SnapshotDataRoot'; Evidence = (Merge $honestSnapshot @{ DbCopied = $false }); Expected = $false
     Why = '库没拷进来' }
  @{ Name = 'Test-SnapshotDataRoot'; Evidence = (Merge $honestSnapshot @{ Copied = @(); Missing = @('documents', 'wrong_questions') }); Expected = $false
     Why = '数据根算错一层：两个目录都在 <data>\index 下找不到（旧实现的静默跳过）' }
  @{ Name = 'Test-SnapshotDataRoot'; Evidence = (Merge $honestSnapshot @{ Copied = @('documents'); Missing = @() }); Expected = $false
     Why = '只拷了一个目录' }

  # --- the app's self-report is compared with the database file ---------------
  @{ Name = 'Test-AppProvidersMatchDatabase'; Evidence = $honestProviders; Expected = $true
     Why = 'app 与库文件两处一致' }
  @{ Name = 'Test-AppProvidersMatchDatabase'; Evidence = (Merge $honestProviders @{ AppActive = 'mimo' }); Expected = $false
     Why = 'app 自报的 active 与库里的 active 不是同一个' }
  @{ Name = 'Test-AppProvidersMatchDatabase'; Evidence = (Merge $honestProviders @{ AppActive = 'ghost' }); Expected = $false
     Why = 'app 自报的 active 不在它自己的列表里' }
  @{ Name = 'Test-AppProvidersMatchDatabase'; Evidence = (Merge $honestProviders @{ DbIds = @('mimo', 'magpie-local', 'extra') }); Expected = $false
     Why = '库里有 app 没列出的 provider' }
  @{ Name = 'Test-AppProvidersMatchDatabase'; Evidence = (Merge $honestProviders @{ DbActive = '' }); Expected = $false
     Why = '库里没有 active' }

  # --- the second turn's history is compared by content -----------------------
  @{ Name = 'Test-CoachHistoryCarried'; Evidence = $honestHistory; Expected = $true
     Why = '第二轮报了 2 条历史，且 seq1 就是发出的问题、seq2 是真回复' }
  @{ Name = 'Test-CoachHistoryCarried'; Evidence = (Merge $honestHistory @{ Turn2Messages = 0 }); Expected = $false
     Why = '历史根本没被带上（旧断言：数行数 2 -> 4 照样绿）' }
  @{ Name = 'Test-CoachHistoryCarried'; Evidence = (Merge $honestHistory @{ Turn1Messages = 2 }); Expected = $false
     Why = '第一轮也说带了历史：计数不是在量历史' }
  @{ Name = 'Test-CoachHistoryCarried'; Evidence = (Merge $honestHistory @{ FirstContent = '另一句话' }); Expected = $false
     Why = '历史窗口里的第一条不是发出的问题' }
  @{ Name = 'Test-CoachHistoryCarried'; Evidence = (Merge $honestHistory @{ ReplyChars = 12 }); Expected = $false
     Why = '窗口里的回复是空白占位' }
  @{ Name = 'Test-CoachHistoryCarried'; Evidence = (Merge $honestHistory @{ ReplyRole = 'user' }); Expected = $false
     Why = '窗口里没有 assistant 那一条' }
  @{ Name = 'Test-CoachHistoryCarried'; Evidence = (Merge $honestHistory @{ Turn2HasOlder = $true }); Expected = $false
     Why = '窗口被截断过：这两条不是它带的全部' }

  # --- a refusal before any run existed --------------------------------------
  @{ Name = 'Test-CoachSyncRefusalHonest'; Evidence = $honestSyncRefusal; Expected = $true
     Why = '当场拒绝并点名原因，什么都没写、什么都没试' }
  @{ Name = 'Test-CoachSyncRefusalHonest'; Evidence = (Merge $honestSyncRefusal @{ Status = 202 }); Expected = $false
     Why = '接受了它服务不了的请求' }
  @{ Name = 'Test-CoachSyncRefusalHonest'; Evidence = (Merge $honestSyncRefusal @{ Code = '' }); Expected = $false
     Why = '没点名原因' }
  @{ Name = 'Test-CoachSyncRefusalHonest'; Evidence = (Merge $honestSyncRefusal @{ MessageDelta = 2 }); Expected = $false
     Why = '拒绝却写了消息（问句 + 回复）' }
  @{ Name = 'Test-CoachSyncRefusalHonest'; Evidence = (Merge $honestSyncRefusal @{ MessageDelta = -2 }); Expected = $false
     Why = '读不到 messages 增量（未知必须算红，不能算 0）' }
  @{ Name = 'Test-CoachSyncRefusalHonest'; Evidence = (Merge $honestSyncRefusal @{ SuccessfulCalls = 1 }); Expected = $false
     Why = '拒绝却发生了一次成功的模型调用' }
  @{ Name = 'Test-CoachSyncRefusalHonest'; Evidence = (Merge $honestSyncRefusal @{ SuccessfulCalls = -2 }); Expected = $false
     Why = '读不到 provider_calls 增量（未知必须算红，不能算 0）' }

  # --- a run that was created and then failed --------------------------------
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = $honestFailedRun; Expected = $true
     Why = 'API 与库内那一行说同一件事，没有回复也没有成功的调用' }
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = (Merge $honestFailedRun @{ State = 'completed' }); Expected = $false
     Why = 'state=completed：正是这条断言要排除的假完成' }
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = (Merge $honestFailedRun @{ Code = '' }); Expected = $false
     Why = 'failureCode 为空' }
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = (Merge $honestFailedRun @{ Http = 0 }); Expected = $false
     Why = '声称调用过 provider 却没有拒绝码' }
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = (Merge $honestFailedRun @{ Http = 500 }); Expected = $false
     Why = '把 provider 的拒绝报成我们自己的服务端错误' }
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = (Merge $honestFailedRun @{ RunRows = 0 }); Expected = $false
     Why = '查库找不到这个 run（旧实现里 failureRunRows 恒为 0 却当证据引用）' }
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = (Merge $honestFailedRun @{ RowState = 'completed' }); Expected = $false
     Why = '库内行说 completed，API 说 failed' }
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = (Merge $honestFailedRun @{ RowCode = 'PROVIDER_UNAVAILABLE' }); Expected = $false
     Why = '库内错误码与 API 报的不同' }
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = (Merge $honestFailedRun @{ RowFinish = 'completed' }); Expected = $false
     Why = 'finish_reason 不是 error' }
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = (Merge $honestFailedRun @{ AssistantRows = 1 }); Expected = $false
     Why = '失败却写了 assistant 回复' }
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = (Merge $honestFailedRun @{ SuccessfulCalls = 1 }); Expected = $false
     Why = '失败却有一次成功的 provider 调用' }
  @{ Name = 'Test-CoachFailedRunHonest'; Evidence = (Merge $honestFailedRun @{ Code = 'MODEL_NOT_CONFIGURED'; RowCode = 'MODEL_NOT_CONFIGURED'; Http = 0 }); Expected = $true
     Why = 'MODEL_NOT_CONFIGURED 表示没有联系过 provider，没有拒绝码不算撒谎' }

  # --- a run that completed by switching to a provider that still exists ------
  @{ Name = 'Test-CoachSwitchHonest'; Evidence = $honestSwitch; Expected = $true
     Why = '用了还活着的 provider 并真的回答了' }
  @{ Name = 'Test-CoachSwitchHonest'; Evidence = (Merge $honestSwitch @{ UsedProviders = @('magpie-local'); LeftIds = @('mimo') }); Expected = $false
     Why = 'completed 却点名已被删掉的 provider' }
  @{ Name = 'Test-CoachSwitchHonest'; Evidence = (Merge $honestSwitch @{ UsedProviders = @() }); Expected = $false
     Why = 'completed 但没有任何 provider 调用' }
  @{ Name = 'Test-CoachSwitchHonest'; Evidence = (Merge $honestSwitch @{ AssistantRows = 0 }); Expected = $false
     Why = 'completed 但没有回复' }
  @{ Name = 'Test-CoachSwitchHonest'; Evidence = (Merge $honestSwitch @{ RowState = 'failed' }); Expected = $false
     Why = 'API 说 completed，库内行说 failed' }
)

$failures = 0
foreach ($case in $cases) {
  $evidence = $case.Evidence
  $actual = [bool](& $case.Name @evidence)
  $ok = ($actual -eq $case.Expected)
  $label = if ($ok) { 'ok  ' } else { 'BAD ' }
  $expectedText = if ($case.Expected) { 'true ' } else { 'false' }
  $got = if ($actual) { 'true ' } else { 'false' }
  Write-Host ("{0}{1,-32} expected {2} got {3}  {4}" -f $label, $case.Name, $expectedText, $got, $case.Why)
  if (-not $ok) { $failures++ }
}

if ($failures -gt 0) {
  Write-Host "$failures judgment(s) answered the wrong way: an assertion that cannot go red is not an assertion" -ForegroundColor Red
  exit 1
}
Write-Host "$($cases.Count)/$($cases.Count) judgments went red exactly where they should"
