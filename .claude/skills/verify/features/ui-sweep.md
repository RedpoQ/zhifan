# 全路由控件巡检（UI control sweep）

## Drive entry

- `entry_wsl`: `bash scripts/frontend-node.sh node frontend/scripts/sweep-controls.mjs`
- `entry_windows`: `node frontend/scripts/sweep-controls.mjs`
- `verify_case`: `frontend/scripts/sweep-controls.mjs#ROUTE_MANIFEST`

现有验证是旅程驱动的：每条旅程走一条主路径、点大约十个控件。这个巡检是补集——
把 30 条注册路由上的每个可交互元素各点一次，把「点了没反应 / 报错读不懂 / 布局可疑 /
需要服务商」四类结果连同截图、控制台错误、失败响应、`[role=alert]` 文案记下来，
并和上一次运行做差集。

两个已经漏过检的例子都符合「界面上看着没问题」：服务商配置页保存了后端不存在的
模型 ID，只有真实对话才 404；改 base URL 后凭据静默失效，只有真实请求才 401。
旅程覆盖不到控件那段路径，本巡检覆盖；本巡检不判断业务正确性，只负责看见并记录。

巡检不修任何东西。发现的问题进报告，修复另开任务。

## 跑法

```bash
node frontend/scripts/sweep-controls.mjs
```

从 worktree 根目录执行；脚本自己起隔离后端与 Vite，用一次性 Chromium profile。
不需要 Provider、不读用户凭据、不碰真实 `data/`。首次全量约十几分钟。

可选参数：

| 参数 | 作用 |
| --- | --- |
| `--route <key>` | 只巡检一条路由（可重复）；键名与报告里的 `route` 一致，例如 `/settings`、`/threads/:threadId` |
| `--max-controls-per-route <n>` | 每条路由最多点多少个控件（默认 40） |
| `--settle-ms <n>` | 单次点击等界面稳定的上限（默认 1200） |
| `--run-timeout-seconds <n>` | 整轮上限（默认 2400）；超时也会写出报告并标记 `timedOut` |
| `--route-timeout-seconds <n>` | 单条路由硬超时（默认 90）；超时的路由标 `status: timeout` 并继续下一条 |
| `--fail-on-new` | 与上一次相比有新增失败时以非零退出（默认只产报告，避免首次运行把流水线打红） |
| `--keep-scratch` | 成功后也保留临时数据根，便于人工复看 |

退出码：`0` 报告已写出；`1` 运行失败或 `--fail-on-new` 命中；`2` 用法错误
（未知 `--route` 也走这条，拼错的路由不会变成一次「什么都没扫到但成功」的运行）。

Node 版本走 `.node-version` 的约束时用 `scripts/frontend-node.sh` 转发：

```bash
bash scripts/frontend-node.sh node scripts/sweep-controls.mjs
```

## 隔离与端口

- 后端：临时端口 + 临时数据根（工作区 `.logs/test-data/ui-sweep-<id>/data`）+ 临时 `HOME`；
  环境里删掉所有 Provider 凭据，`ZHIFAN_LLM_ENABLED=0`。
- Vite：只用后端 CORS 允许的来源 `4173` 或 `5174`。`5173` 留给人工验收，
  另一个验收实例占着 4173 时脚本自动换 5174，不会 kill 别人的进程。
- 启动后先做一次连通预检：从页面里 `fetch(/health)`，不通就报错退出。
  否则端口选错会表现为「每个页面都提示无法连接本地后端」，被当成产品缺陷写进报告。
- 每次进入路由前清掉 `localStorage` / `sessionStorage`：应用把侧栏折叠、上次打开的工作区
  记在本机，带着上一个控件的偏好在下一个控件上会表现为「控件不见了」。每条路由都从
  首次运行默认状态开始，报告里的 `unreachable` 才是真的找不到。

## 变化签名包含工作区标签

`__swState()` 的签名除正文、控件、滚动、主题与焦点外，还包含工作区标签的**数量与激活标签的 `data-testid`**。

原因：`在工作区阅读` 这类按钮只调用 `openContent()` + `navigate('/learning')`，点击后新开的标签可访问名与已打开的那个同为「阅读」，正文差异也常被归一化，于是整类「打开内容」按钮被判成 `no-response`。首轮全量在 `/learning` 上因此出现 8 条误报；把标签身份纳入签名后，同一条路由降为 0。

注意这不等于「开了标签就算好用」：签名只回答「点击有没有引起界面变化」，内容是否正确仍要看功能地图与真实场景。

## 布局可疑怎么判

控件重叠只看**可见部分**：每个控件的矩形先与所有 `overflow: hidden|auto|scroll|clip` 的祖先求交，
完全滚出容器就退出判定。首轮全量曾把侧栏里滚出可视区的学习条目判成压住底部导航，
一条路由能报出 5–7 个重叠，约四分之一的控件被误判。修好后同一批路由的 `layout-suspicious` 降到 0。

## 控件身份

两次运行必须能对上同一个控件，所以身份只由「页面上的事实」决定：

1. 有 `data-testid` 用它（应用自己的契约）。
2. 否则 `hash(role, 无障碍名称, 同页同名序号)`，作用域是**去参数化路由**
   （`/threads/:threadId`），不是实际 URL。
3. 只在另一个控件点开之后才出现的控件，作用域再加上那个开启控件的身份，
   所以弹窗里的「删除」不会与页面上的「删除」混在一起。

名称里的种子 id 与长数字会被归一化（`thread 8f3a…` → `thread :id`、`第 12345 条` → `第 :n 条`），
否则每次运行的 id 都不同，diff 永远全是新增。

路由清单在脚本里显式列出（`ROUTE_MANIFEST`），启动时与 `frontend/src/routes/app-routes.tsx`
的注册路径比对：新增页面没有登记就报错，巡检不会静默漏掉一条路由。

## 报告怎么看

每次运行写到 `.logs/ui-sweep/<run-id>/`（git-ignored，保留供复核）：

| 文件 | 内容 |
| --- | --- |
| `report.md` | 每个控件一行，带分类、信号、点击后 URL、截图相对链接；按路由分节 |
| `report.json` | 机器记录：点击前后状态、可见文案差量、`[role=alert]`、`console.error`/`pageerror`、失败响应（方法 + 状态码 + 去 query 的 URL）、布局问题、截图路径 |
| `screens/<route>/000-route.png` | 每轮加载后的整页截图（该路由的布局基线） |
| `screens/<route>/<序号>-<控件>.png` | 点完这个控件后的截图 |

分类固定四类，一个控件只落一类（信号可以多条）：

| 分类 | 判定 |
| --- | --- |
| `needs-provider` | 点击后出现「暂不可用 / 请先配置 / 服务商未配置 / 模型不可用」这类只有模型或服务商才能解除的提示。普通设置文案里的「未配置」不算，跳转到别的页面的提示也不算（那条路由自己会被巡检）。 |
| `error-unreadable` | 报错但读不懂：文案只有「错误」「失败」这类空话或只有一个裸错误码；5xx 但界面什么都不说；文案与响应矛盾（说成功但有失败请求，或说失败但没有任何失败请求/异常）。 |
| `layout-suspicious` | 点击后新出现横向溢出、文字被截断到不可读（无 `title`/`aria-label`）、或同一层叠上下文里两个元素重叠。加载时就存在的问题记在路由级 `layoutIssues`，不算到每个控件头上。 |
| `no-response` | 可点、可用的控件点了之后既没有跳转也没有可见变化、没有 alert、没有报错、没有失败请求。已选中控件与指向当前页的链接会标注 `already active` / `points at the current page`，不算失败。 |

不算失败但会出现在清单里的状态：`skipped-guarded`（按下表主动跳过，含 `text-input` 与
`file-dialog`）、`disabled`（当时不可点）、`unreachable`（重载后按身份没找到，通常是页面在枚举与点击之间重渲染）。

文本输入控件（`input` 的文本框类型与 `textarea`）归为 `text-input` 跳过：点击它只聚焦，
没有可观察的页面变化，按「点击无响应」记录会把每个输入框都报成缺陷。触发系统文件对话框的
按钮（`导入资料` 一类）同样跳过，因为对话框在自动化环境里不出现。

### 与上一次运行的差集

`report.md` 与 `report.json` 的 `diff` 给出三项：

- `new-failures`：这次落进四类、上次没有落进去的控件 id。
- `fixed`：上次落进去、这次点成了干净的控件。
- `never-clicked`：这次发现了但没点的控件（含跳过原因），以及上次见过、这次连找都没找到的 id。
  巡检最怕的就是静默跳过，所以这条必须能看见。

`.logs/ui-sweep/` 下按 ISO 时间排序取最近一次作为对比基准；第一次运行时 `previous` 为空，
所有失败都算新增。需要门禁用 `--fail-on-new`。

## 什么算通过

一次巡检算通过，要同时满足：

1. 退出码 0，`report.md` 与 `report.json` 都在，`timedOut` 为假。
2. `routes` 覆盖注册表全部路径，且没有 `status: failed` 的路由。
3. 每条路由的 `note` 里没有「连通预检失败」「端口无空闲」这类环境错误。
4. `skipped-guarded` 的每一条都有 `guard.reason`，并且理由属于下面这组边界。
5. 需要门禁时：`--fail-on-new` 下 `new-failures` 为空。

不通过：路由 `status: failed`、超时、报告缺失、预检报错、或出现没有理由的跳过。

## 边界

主动不点、只记 `skipped-guarded`：

- 真实模型生成按钮（生成讲解、重新生成、生成练习/题目等）。
- 任何会写用户真实目录的导出/备份控件、备份恢复。
- 退出应用、托盘/窗口管理、卸载、系统文件对话框（`input[type=file]` 与「选择文件」类控件）。
- 打开宿主文件管理器的入口。

其余都点，包括删改类：数据是隔离的，点完若识别到成功的 DELETE / hide / merge / reprocess，
脚本重新上传样本、组织单元、建线程复位，再继续。

其它边界：

- 参数化路由用公开 HTTP 造真实数据：上传 Markdown → 生成学习单元 → 用
  `POST /api/study-threads` 建线程。资料、单元、线程三种参数因此是真实的。
- 没有种子来源的参数（目标、到期卡、历史 attempt、ReviewTask）用明显不存在的占位 id
  访问，测的是这些页面自己的 not-found 读路径；`route.seed` 写 `none` 并在 `note` 说明。
- 每条路由只展开一层被点开的控件（弹窗/面板里的控件），上限 3 个开启控件 × 8 个控件，
  因为每次展开都要重载重放。
- 不调用真实模型、不读用户凭据、不写真实数据根、不改生产代码。

## 状态

- 脚本：`IMPLEMENTED`（`frontend/scripts/sweep-controls.mjs`，纯函数在
  `frontend/scripts/ui-sweep/identity.mjs`、`classify.mjs`、`report.mjs`、`routes.mjs`）。
- 纯函数单测：`frontend/scripts/ui-sweep/ui-sweep.test.mjs`（不启动浏览器）。
- 首次真实全量巡检：以本分支 PR 引用的 `.logs/ui-sweep/<run-id>/` 为准，数字见 PR 证据段。
- 真实模型 / Provider 路径：`NOT RUN`（隔离环境无凭据，相关控件按边界跳过）。
