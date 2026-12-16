# 离线备份与恢复演练

> 状态：ACTIVE

本文描述 #828 的隔离离线恢复演练：可复跑的入口、L1/L2 覆盖范围、成功与失败边界，以及明确不承诺的能力。它只验证仓库里**已经存在**的离线备份、校验、恢复与中断恢复实现；不改在线恢复入口，也不替 #713 决定交付形式。

## 1. 范围与安全边界

演练脚本是 [`backend/scripts/offline_restore_drill.py`](../backend/scripts/offline_restore_drill.py)，只操作合成数据和一次性临时目录：

- 脚本在给定证据根下创建唯一的 `run-*` 临时目录，所有源库、备份、目标库与子进程家目录都在其中；失败场景也在独立临时根里运行。
- 证据根名称不能是 `data`、`zhifan` 或 `知返`，避免误把演练写进真实数据根。
- 不读取仓库 `data/`、用户主目录配置或凭据，不调用模型、网络、浏览器或桌面窗口。
- 每个 CLI 子进程都显式指向临时 `--data-dir` / `--backup-root`，并使用临时 `HOME`、`APPDATA`、`ZHIFAN_IPC_DATA_DIR`。
- 只读核对原库前后快照；离线维护锁文件 `.zhifan-backup.lock` 和 SQLite 临时边车不当作业务内容差异。

## 2. 复跑步骤

从仓库根目录执行：

```bash
mkdir -p .logs/offline-restore-drill
bash scripts/backend-python.sh scripts/offline_restore_drill.py \
  --evidence-root "$PWD/.logs/offline-restore-drill" \
  --report "$PWD/.logs/offline-restore-drill/report.json"
```

脚本退出码为 `0` 只表示所有检查通过；JSON 报告包含候选环境、每个场景的检查项、前后快照、边界项和未执行项。定向测试：

```bash
bash scripts/backend-python.sh -m pytest tests/test_offline_restore_drill.py -q
```

提交前按 [`TEST_GATE.md`](TEST_GATE.md) 运行改动面选面与门禁：

```bash
bash scripts/verify.sh changed --base <base> --dry-run
bash scripts/verify.sh changed --base <base>
```

## 3. L1 故障与一致性演练

| 场景 | 动作 | 期望边界 |
| --- | --- | --- |
| 锁冲突 | 子进程持有离线维护锁；另一子进程持有 SQLite `BEGIN IMMEDIATE` 写事务；分别执行离线备份 CLI | 前者返回 `BACKUP_BUSY`（409），后者返回 `BACKUP_WRITER_ACTIVE`；不发布备份产物；源根快照不变 |
| 损坏输入 | 分别破坏清单 JSON、数据库字节（并同步更新清单散列）、归档文件散列，或写入不受支持的格式版本 | 返回 `BACKUP_INVALID` / `BACKUP_UNSUPPORTED`；目标库（含已有活数据）前后状态一致；无 `.restore-*` 残留 |
| 跨根路径 | 清单文件路径越出归档根；源数据库 `documents.file_path` 指向数据根之外 | 越界清单被拒绝；外部绝对路径会被记录进清单一致性报告但不被复制，详见 §5 |
| 升级失败 | 注入失败的升级迁移步骤；另备包含更高未知 schema 版本的归档 | 返回 `BACKUP_MIGRATION_FAILED` / `BACKUP_VERSION_INCOMPATIBLE`；目标状态不变且无残留 |
| 中断与重启恢复 | 子进程在恢复交换途中真实崩溃（退出码 137），留下 `.restore-previous-*` 与 `.restore-staging-*` | 部分状态可检测；再次恢复返回 `BACKUP_RESTORE_PENDING`；`backup_cli.py recover` 从 `ROLLBACK.json` 恢复到中断前状态；随后重试恢复成功且无残留 |

每个 L1 场景都会比较操作前后快照（目录树、文件散列、数据库表计数与逐表内容散列），确保没有混合状态残留。

## 4. L2 跨临时根 CLI 恢复与重开

演练通过 [`backend/scripts/backup_cli.py`](../backend/scripts/backup_cli.py) 的离线命令执行 `inventory → backup → inspect → verify → restore`，把隔离源库恢复到另一个全新的临时根，并重新读取：

- 资料与附件（文件完整性）：文档目录、原始文件、`metadata.json`、`pages.jsonl`、`chunks.jsonl`、合成附件与错误导出文件按清单逐项散列比对；源根被隔离时目标附件仍可从目标根读取且散列与源文件、清单一致。
- 旧源可用：原源根存在时，对恢复库执行 `document_reading.read_learning_unit` 返回 `RESOLVED`，且解析到的文件路径仍在源根内；这只证明旧源可用，不证明目标根可独立读取。
- 独立读取：演练把本场景创建的源根目录临时改名隔离（用 `try/finally` 保证改名复原，并复核源根快照不变），再对恢复库执行同一读取：实际返回 `UNLOCATABLE` 且 `blocks` 为空。该结果作为已知能力限制单独报告，**不**计为可读 PASS。
- 笔记：最新正文与修订号恢复，列表读取数量一致。
- 作答历史：`recall_service.list_history` 返回同一作答记录。
- 复习历史与排期：历史 `review_tasks` 与 FSRS 卡片、评分历史恢复。
- 数据库：完整性、外键、迁移版本、全部业务表计数与逐表内容散列与备份前状态一致。
- 原库：恢复操作前后源根快照一致；`backup` 命令只按既有合同向源库追加一条 `backups` 账本记录并更新数据库文件散列。

## 5. 成功与失败边界

**可恢复**

- `documents`、`wrong_questions` 目录下的普通文件，以及 SQLite 数据库当前已提交的全部业务表（笔记修订、作答、复习任务、FSRS 卡片与历史等）。
- 旧版本兼容数据库在隔离校验阶段可向前升级；不兼容或升级失败会在触碰目标前拒绝。

**不可恢复或当前限制**

- 默认排除项不进入备份，也不可恢复：API key、`secrets.json`、`.env`、`agent-providers`、日志、临时文件、SQLite 瞬态边车；这些项在产物和目标根中都缺失。
- 快照自己的 `backups` 账本行在复制数据库之后才写入源库，因此不在该快照产物内；恢复出的数据库回到备份前账本计数。
- `documents.file_path` 仍是源根的绝对路径，跨根恢复不重写该列。原根存在时对恢复库的重开读取会沿该绝对路径读取源根文件，只说明旧源可用；把演练创建的源根临时改名隔离后，同一读取返回 `UNLOCATABLE`。目标文件本身（含合成附件）完整且散列与清单一致，但当前实现无法在缺少源根时定位恢复出的内容；演练把这一限制与文件完整性、旧源可用分开报告，不把 `UNLOCATABLE` 计为可读 PASS。这属于 #713 尚未裁决的跨根能力边界，本票不修改生产实现。
- 源库中指向数据根之外的 `documents.file_path` 会被记入清单 `consistency.foreignPaths` 且 `consistent=false`，但当前离线备份仍会发布、恢复仍会接受该路径，演练把它记录为边界而非安全保证。
- 本演练只调用离线恢复入口（`backup_cli.py` / `backup_offline_service`）；应用内在线恢复（#713 起可用）不在本演练范围内，也不由本演练放行。
- 只在 Linux 隔离临时目录用 CLI 与服务演练；真实 Windows 换机、真实桌面窗口重开、真实用户数据的换机流程为 `NOT RUN`。

## 6. 证据位置

每次运行的机器可读结果写到所选证据根下的 `report.json`（本地 `.logs/offline-restore-drill/` 为约定位置，目录被 Git 忽略，不能作为干净检出中的验收引用）。候选 SHA、平台、复跑命令、退出码与结果摘要记录在对应 PR 正文和评论中；回归测试在 [`backend/tests/test_offline_restore_drill.py`](../backend/tests/test_offline_restore_drill.py)。
