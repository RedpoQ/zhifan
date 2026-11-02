# ARCHITECTURE GATE

静态门禁，用标准库 `ast` 解析源码，不导入、不执行、不连接应用。目标是让领域边界
在代码里可机检，而不是靠评审记忆。

## 规则

| 编号 | 规则 | 状态 |
| --- | --- | --- |
| G1 | `app/storage` 不得反向依赖 `app/services` | 已实现，3 条历史豁免 |
| G2 | `app/services` 不得依赖 `app/api` | 已实现，基线为空 |
| G3 | `review_tasks` 的写 SQL 只能出现在 `app/storage` | 已实现，基线为空 |
| G6 | `app` 内**显式的模块级 import 语句**不得成环 | 已实现，基线为空 |
| G4 | `review_tasks` 状态推导只在 Review 服务内 | 未实现 |
| G5 | review 域 GET 必须使用只读连接 | 未实现 |
| G7 | 不得跨模块导入私有符号 | 未实现 |

G4/G5/G7 需要先确定各自的检测语义，不在 v1 内。

## 检测合同

所有检测器遵循同一形状，实现在 `backend/tests/architecture_gate_support.py`：

- `detect_<rule>(root: Path) -> list[Violation]` 是纯函数；`root` 是包含 `app`
  包的目录（本仓库的 `backend/`）。
- 每条规则必须带负向测试：把同一个函数指向 `tmp_path` 下的合成目录树，证明注入
  违规后检测器确实失败。没有负向测试的规则不算门禁。
- `Violation.key` 是对照基线的稳定身份，`path:line` 只给人看。基线里已有的条目必须
  用能承受无关改动的 key（例如 `导入方 -> 目标`）；空基线的规则可以用 `path:line`，
  但一旦要新增豁免，必须先把 key 换成稳定形式。
- `assert_no_unexpected` 同时检查两个方向：基线里没有的新违规要失败，基线里已经
  检测不到的旧条目也要失败（棘轮，只许收缩）。

运行：

```bash
bash scripts/backend-python.sh -m pytest \
  tests/test_architecture_gate_imports.py \
  tests/test_architecture_gate_review_sql.py
```

（仓库根目录的 shell 不会展开 `tests/` 下的 glob，pytest 也不展开；新增规则时按文件名列出。）

## 基线

`backend/tests/architecture_baseline.json` 按规则记录豁免，每条附原因。新增豁免必须
在评审里说明；修复后必须删除对应条目，否则门禁失败。

## 静态检测的边界

门禁不能证明下列情况，也不得对外宣称覆盖它们：

- 运行时拼接的 SQL（表名来自变量、`format`/`%`/字符串加法、`executescript` 之外的动态构造）；
- 经 `importlib`、`__import__`、`exec`、`eval` 产生的导入；
- 提交前生成、构建期改写或配置驱动的代码路径；
- 跨仓库、跨进程的耦合。

规则自身的范围限制也要如实写在这里：

- G6 只建模**显式的模块级 import 语句**。两类边界不覆盖：函数体内的延迟导入（本仓用
  它避免模块初始化期的反向依赖，但若函数在模块顶层被立即调用，其内部导入仍会在初始化
  期执行）；以及导入子模块时隐式执行祖先包 `__init__` 产生的边——本仓的
  `app/services/__init__.py`、`app/storage/__init__.py` 会重导出包内几乎所有模块，
  把这类边建模进去会让包本身永久成环，掩盖真正的初始化失败。
- G3 覆盖单个字符串字面量中的写语句，包括冲突子句（`UPDATE OR IGNORE`）与 SQL 注释；
  运行时拼表名、字符串加法、`%`、`format` 仍不覆盖。

检测器只对自己能解析的源码断言。发现无法静态判断的写法时，应在评审中说明，而不是
放宽规则去“通过”。
