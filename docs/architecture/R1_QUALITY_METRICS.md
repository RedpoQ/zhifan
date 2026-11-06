# R1 QUALITY METRICS

> 状态：**历史测量快照**（2026-11-06 标注；不作为本轮结果）。指标、当前基线与采集方式。基线是 2026-11-02 在
> `chore/r1-workflow-v1` 上实测得到的，不是估算。
> 采集脚本等价于本节附录；换分支后必须重新采集，不得沿用过时数字。

## 1. 指标

| ID | 指标 | 定义 | 当前基线 | 采集方式 | 期望方向 |
| --- | --- | --- | --- | --- | --- |
| Q1 | 后端模块数 | `backend/app/**/*.py` 计数 | 55 | `rglob` 计数 | 不因重构而膨胀 |
| Q2 | 后端应用代码行数 | 上述文件总行数 | 13,312 | 同上 | 下降或持平 |
| Q3 | 单文件规模 | 最大模块行数 | 1,271（`services/question_service.py`） | 同上 | 拆分到可读范围 |
| Q4 | 门禁违规 | G1/G2/G3/G6 当前命中站点 | G1=1 个站点 / 1 对关系（带书面理由），G2=0，G3=0，G6=0 | `architecture_baseline.json` + 门禁运行 | 单调下降 |
| Q5 | 门禁测试数 | 两个门禁测试文件的用例数 | 64 | `pytest --collect-only` | 随规则增加 |
| Q6 | 后端回归套件 | 全量后端测试通过/跳过 | 1,552 passed / 4 skipped | `pytest`（canonical interpreter） | 通过数不减 |
| Q7 | 测试函数数 | `backend/tests/test_*.py` 中的 `test_*` 定义 | 806（56 个文件） | `ast` 统计 | 覆盖随改动增长 |
| Q8 | 分层反向依赖 | G1 关系数 | 1 | 门禁 | 降至 1 并书面说明剩余项（不再追求 0） |
| Q9 | 门禁盲区 | 已知不覆盖的动态行为 | 见 `ARCHITECTURE_GATE.md` §边界 | 文档 | 只允许缩小 |

## 2. 基线快照（2026-11-03，`chore/r1-integration-v1` @ `5f64db8`）

```
app 模块数 55，总行数 13,312（模块迁移为 100% 重命名，行数不变）
按包：services 33 / api 8 / storage 5 / models 4 / 根 4 / core 1
测试文件 56，门禁基线：G1=1 个站点（1 对关系，带书面理由），G2/G3/G6=0
门禁测试 64 passed
全量后端 1,552 passed / 4 skipped（Python 3.12.14）；前端 387 passed / 29 files
```

与上一版相比：G1 从 2 对关系（3 个站点）降到 1 对关系（1 个站点）；门禁测试 +8（按站点编号与负向用例）；
全量 +8。所有数字都在 `backend/.python-version` 固定的 3.12.14 上重跑过。

最大的 8 个模块（Q3 的观察对象，本次未变）：

```
1271  services/question_service.py（未变）
 483  api/documents.py（拆分后；新增 api/questions.py 351、api/learning_units.py 190、api/weakness.py 132）
 874  storage/repositories.py
 633  services/desktop_config_service.py
 542  services/review_task_service.py
 521  services/document_ingestion.py
 475  services/llm_client.py
 418  services/answer_service.py
```

## 3. 使用规则

- **基线不是目标**。Q1–Q3 是观察量，不设"必须下降"的硬指标；只有 Q4/Q8 按棘轮单调下降。
- **不得用历史结果充当当前证据**（`TEST_GATE.md` §Validation evidence）。每个任务
  DONE 时，`tests` 字段必须写本轮实际执行的命令与输出。
- **不得为了让指标好看而重构**。模块拆分只有在消除实际依赖或提升可测试性时才进行，
  并在 BACKLOG 的 `invariants` 中写明理由。
- 前端/Rust 指标暂不纳入 R1 第一批：当前没有稳定的自动采集方式，宁缺勿造。

## 4. 已知不可自动测量的部分

以下只能由 Auditor 人工判断，指标表刻意不收录，避免产生"测过了"的错觉：

- 数据所有权是否唯一（G1/G3 只覆盖导入与写 SQL，不覆盖"两个模块各自持有同一状态"）；
- 事务边界是否合理（连接生命周期、嵌套事务、跨资源提交）；
- GET 中隐藏的写入（动态拼接 SQL 不可静态判断）；
- 抽象是否真的降低了耦合；
- 测试是否覆盖主要失败路径（覆盖率数字不代表失败路径）。

## 附录：采集方式

在本分支任一端运行（只读）：

```bash
cd backend && .venv/bin/python - <<'PY'
from pathlib import Path
import ast, json, collections

ROOT = Path.cwd().parent
app = ROOT / "backend" / "app"
files = sorted(app.rglob("*.py"))
print("modules", len(files), "lines", sum(len(f.read_text().splitlines()) for f in files))
tests = sorted((ROOT / "backend" / "tests").glob("test_*.py"))
cases = sum(
    sum(1 for n in ast.walk(ast.parse(t.read_text())) if isinstance(n, ast.FunctionDef) and n.name.startswith("test_"))
    for t in tests
)
print("test files", len(tests), "test functions", cases)
print("baseline", {k: len(v) for k, v in json.loads((ROOT / "backend/tests/architecture_baseline.json").read_text()).items()})
PY
```
