# 学习单元 release 读取契约

> 状态：ACTIVE

`GET /api/learning-units/release?ids=unit-a,unit-b` 读取一批学习单元的 release 投影。HTTP 和 Desktop IPC 共用此路由契约。

`ids` 是逗号分隔的学习单元 ID。服务端去除每项的首尾空白并忽略空白项。剩余项须为 1 至 50 个，重复项也计入上限。通过校验后再去重。

| 状态码 | 响应 |
| --- | --- |
| 200 | 以学习单元 ID 为键的 JSON 对象。每个值与 `GET /api/learning-units/{learning_unit_id}/release` 的响应形状一致。存在的历史或隐藏单元也返回。未知 ID 省略，全部未知时返回 `{}`。 |
| 422 | `detail.code` 为 `RELEASE_IDS_REQUIRED`（省略参数或无非空项）或 `RELEASE_BATCH_TOO_LARGE`（超过 50 个非空项）。`detail.message` 为错误提示。 |

单条读取在单元不存在时返回 404 `LEARNING_UNIT_NOT_FOUND`。批量客户端把缺席的单元呈现为同样的「释放状态不可用」。

字段与错误响应模型见应用的 `/openapi.json` 及[路由源码](../backend/app/api/release.py)。
