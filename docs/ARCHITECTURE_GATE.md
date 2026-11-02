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

所有检测器遵循同一形状。共享合同（`Violation`、`iter_modules`、`string_constants`、`assert_no_unexpected`）在
`backend/tests/architecture_gate_support.py`；各规则的 `detect_*` 与测试在`backend/tests/test_architecture_gate_*.py`：

- `detect_<rule>(root: Path) -> list[Violation]` 是纯函数；`root` 是包含 `app`
  包的目录（本仓库的 `backend/`）。
- 每条规则必须带负向测试：把同一个函数指向 `tmp_path` 下的合成目录树，证明注入
  违规后检测器确实失败。没有负向测试的规则不算门禁。
- `Violation.key` 是对照基线的稳定身份，`path:line` 只给人看。基线里已有的条目必须
  用能承受无关改动的 key（例如 `导入方 -> 目标`）。G2/G3/G6 的基线现在为空，对应测试
  还断言它保持为空；给这三条规则新增豁免是一次需要评审的改动：同时改
  `architecture_baseline.json` 和那条断言，并把 key 换成稳定形式。
- `assert_no_unexpected` 同时检查两个方向：基线里没有的新**关系**要失败，基线里已经
  检测不到的旧条目也要失败（棘轮，只许收缩）。粒度是 key：同一对 `导入方 -> 目标`
  再加一处 import，key 不变，不会单独报警。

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

- 运行时拼接的 SQL（表名来自变量、`format`/`%`/字符串加法）。`executescript` 收到字面量
  时，其中的写语句会让门禁失败，但一个字面量只报第一处；运行期拼出来的片段看不到；
- 经 `importlib`、`__import__`、`exec`、`eval` 产生的导入；
- 提交前生成、构建期改写或配置驱动的代码路径；
- 跨仓库、跨进程的耦合。

规则自身的范围限制也要如实写在这里：

- G6 只建模**显式的模块级 import 语句**。两类边界不覆盖：函数体内的延迟导入（本仓用
  它避免模块初始化期的反向依赖，但若函数在模块顶层被立即调用，其内部导入仍会在初始化
  期执行）；以及导入子模块时隐式执行祖先包 `__init__` 产生的边——本仓的
  `app/services/__init__.py`、`app/storage/__init__.py` 会重导出包内几乎所有模块，
  把这类边建模进去会让包本身永久成环，掩盖真正的初始化失败。
  `if TYPE_CHECKING:` 被保护的那一段导入不算运行期边——它不执行，而且正是打破类型期
  环的常规写法；`else` 和 `elif` 分支照常统计，它们在导入时确实会执行。只认
  `TYPE_CHECKING` 名字、`typing.TYPE_CHECKING`、`typing_extensions.TYPE_CHECKING` 三种
  写法；裸名假定来自 `typing`，若模块自己把同名变量赋成 `True`，这一段会被漏判。
  G1/G2 相反，仍然统计这类导入：它们判断的是依赖方向，不是执行时机。
- G3 覆盖单个字符串字面量中的写语句，包括冲突子句（`UPDATE OR IGNORE`）、SQL 注释，
  以及 schema 前缀（`main.review_tasks`、`"main"."review_tasks"`，点号两侧可夹注释）；
  双引号、单引号、反引号标识符用双写转义，方括号标识符不能含 `]`（SQLite 也不支持
  `]]`）。运行时拼表名、字符串加法、`%`、`format` 仍不覆盖。

检测器只对自己能解析的源码断言。发现无法静态判断的写法时，应在评审中说明，而不是
放宽规则去“通过”。
