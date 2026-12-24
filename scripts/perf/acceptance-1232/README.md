# 学习线程首屏请求数与可见时间（#1232 验收入口）

这是 #1226 测量脚本的验收副本，用于 #1232 的最终性能验收。它比较同一套页面行为在两个
revision 上的首屏成本，测量方式与 #1226 完全一致，只多两件事：

- 记录候选的 `head` / `tree` / 工作树脏行数，证据能绑定到具体树；
- 同时报告两个请求分母：`requests`（CDP 看到的 `/api/` 请求）与 `allRequests`（CDP 看到的
  全部网络请求，含静态资源），避免只报一个较窄的分母。

测量事实（真实 Chromium、真实 uvicorn、隔离数据根、无 Provider）：

| 字段 | 含义 |
| --- | --- |
| `requests` | 页面在打开一个线程时发出的每一个 `/api/` 请求，按 `Network.requestWillBeSent` 计数 |
| `allRequests` | 同一窗口内 CDP 看到的全部网络请求数，静态资源、字体、图片都算 |
| `bytes` | `Network.loadingFinished` 的 `encodedDataLength` 加上请求体长度 |
| `visibleMs` | `h1[data-thread-revision]` 第一次出现在 DOM 时的 `performance.now()` |
| `clickToUsableMs` | click 流：按下「开始学习」到 `h1[data-thread-revision]` 出现 |
| `apiMs` | 页面在这些 `/api/` 读上花掉的串行时间总和（请求时长，不是墙钟） |

两侧都从自己的树构建（候选 = `--root` 指向的工作树，基线 = `git archive <ref>`），在同一对固定端口
上依次服务，共用同一个隔离后端与数据根；每个 pair 交替跑（候选、基线、候选…），机器漂移不会偏向一侧。
只有 4173 在后端 CORS 允许列表里，所以脚本用验收端口对并持有端口锁。

脚本不读写 `data/`、不配置 Provider、不调用模型：后端在没有 Provider 的空集合与隔离数据根下运行，
因此这里量的只是无模型路径。

```bash
bash scripts/perf/acceptance-1232/bench.sh \
  --workdir .logs/perf/acceptance-1232/page \
  --root /home/redpoq/code/wt-1226-bootstrap \
  --pairs 5
```

参数：`--base-ref <rev>`（默认 `0686f642`，即 #1225 基线合并提交）、`--pairs <n>`（默认 5）、
`--root <dir>`（默认本脚本所在工作树；测量另一个 worktree 的同仓库候选时用）、
`--candidate-dist <dir>` / `--base-dist <dir>`（复用已有构建）。

`bootstrap` 探针是可选的：候选没有 `GET /api/study-threads/{id}/bootstrap` 路由时（#1226 落地前的树），
脚本把 `bootstrapEndpoint` 记为 `absent`，请求计数不受影响。只有 `bootstrapEndpoint=present` 的候选才写
`bootstrap.json` 与 `bootstrap-bytes.json` 的分段字节。

边界：这个入口量的是浏览器 HTTP 传输与页面首屏，不含桌面 IPC、WebView2 渲染、真实 Provider 生成，
也不含冷启动。真实模型路径另由 `scripts/perf/learning-paths/bench.py` 的 `real_provider` 场景显式
记为 `NOT RUN`。
