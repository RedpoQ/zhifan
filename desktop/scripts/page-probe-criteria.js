// 页面探针的判据：DOM -> 状态词。这是唯一的一份。
//
// `verify-windows.ps1` 把它装到页面上轮询，`backend/tests/test_verify_windows_page_probe.py`
// 用 node 执行同一个文件，给合成的 DOM 喂 absent / pending / ready / failed 四种形状。
// 判据写在这两处之外的任何地方，都只能靠「在文件里找字符串」来守——三轮审查里
// `-replace 'pending','ready'`、另起一行 `$paneState.Replace(...)`、把 pending 换成
// Add-Action 都从那种测试底下钻过去过。
//
// 只有终态的 `ready` 算过。`absent`（选择器不在）与 `pending`（元素在但没到终态）
// 都不是过：讲解旅程把 absent 记成 lane gap（BLOCKED），线程页把它记成失败；
// pending 在任何旅程都是失败，而且必须点名它卡在哪个状态词上、等了多久。
const PageProbeCriteria = (() => {
  const TERMINAL = ['ready', 'failed']
  const ERROR_TEXT = ['出错了', '无法打开']
  const EXPLAINER_SELECTOR = '[data-testid=workbench-view-status-model]'
  const THREAD_SELECTOR = '[data-testid=thread-task-overview]'

  function bodyText() {
    return (document.body && document.body.innerText) || ''
  }

  function explainerState() {
    const element = document.querySelector(EXPLAINER_SELECTOR)
    if (!element) return 'absent'
    return element.getAttribute('data-state') || 'pending'
  }

  function threadState(title) {
    if (!document.querySelector(THREAD_SELECTOR)) return 'absent'
    const text = bodyText()
    for (const word of ERROR_TEXT) {
      if (text.indexOf(word) !== -1) return 'failed'
    }
    if (typeof title === 'string' && title !== '' && text.indexOf(title) !== -1) return 'ready'
    return 'pending'
  }

  function causeText(explainer, state, waited) {
    if (explainer) {
      if (state === 'absent') {
        return 'absent: 页面上没有 ' + EXPLAINER_SELECTOR + '，元素根本不存在（先查 UI 是否改名或换了容器）'
      }
      if (TERMINAL.indexOf(state) === -1) {
        return 'pending: 元素在，但 data-state=[' + state + '] 等了 ' + waited +
          ' 秒仍没到 ready/failed（先查产品与接口是否卡住，而不是改判据）'
      }
      return '终态 [' + state + ']'
    }
    if (state === 'absent') {
      return 'absent: 页面上没有 ' + THREAD_SELECTOR + '，线程页容器不存在（先查 UI 是否改名）'
    }
    if (TERMINAL.indexOf(state) === -1) {
      return 'pending: 线程页容器在，但等了 ' + waited + ' 秒仍没渲染出内容（先查产品与接口是否卡住）'
    }
    return '终态 [' + state + ']'
  }

  function record(explainer, state, settings) {
    const waited = Number(settings.waitedSeconds) || 0
    const route = settings.route === undefined ? '' : settings.route
    const cause = causeText(explainer, state, waited)
    const blocked = explainer && state === 'absent'
    let detail
    if (explainer && blocked) {
      detail = 'route=' + route + ' ' + cause + '；工件已由 API 与数据库断言，页面渲染另记'
    } else if (explainer) {
      detail = 'route=' + route + ' state=[' + state + '] waited=' + waited + 's cause=[' + cause +
        '] artifactId=' + (settings.artifactId === undefined ? '' : settings.artifactId)
    } else {
      detail = 'page_state=[' + state + '] cause=[' + cause + '] route=' + route + ' 截图 80-no-material-thread.png'
    }
    return {
      check: explainer ? 'explainer-renders-in-page' : 'no-material-thread-page-renders',
      state: state,
      done: TERMINAL.indexOf(state) !== -1,
      pass: state === 'ready',
      blocked: blocked,
      detail: detail,
    }
  }

  function explainerPane(settings) {
    const options = settings || {}
    return record(true, explainerState(), options)
  }

  function threadPage(settings) {
    const options = settings || {}
    return record(false, threadState(options.title), options)
  }

  return { explainerPane: explainerPane, threadPage: threadPage }
})()
