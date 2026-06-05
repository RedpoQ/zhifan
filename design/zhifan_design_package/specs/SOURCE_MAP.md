# Stitch 导出文件映射

| 规范命名 | 原始文件 | 页面 |
|---|---|---|
| 01_document_processing | stitch_v0.1_alpha.zip | 文档处理中页 |
| 02_qa_workspace | stitch_local_knowledge_studio_v0.1_alpha.zip | 问答与溯源页 |
| 03_quiz_answer | stitch_.zip | 知识测验页 |
| 04_wrong_review | stitch_v0.1_alpha (2).zip | 答题反馈 / 错题复习页 |
| 05_settings | stitch_v0.1_alpha (1).zip | 设置页 |

## 已做整理

```text
1. 把 5 个 Stitch zip 解包。
2. 按页面顺序重命名截图。
3. 保留每个页面的 code.html + screen.png。
4. 复制原始 Stitch zip 到 raw-stitch-zips 作为备份。
5. 对设置页参考 HTML 做轻微文案修正：
   - 设置 (Settings) → 设置
   - 向量索引存储位置 → 本地索引存储位置
6. 对处理中页参考 HTML 做轻微文案修正：
   - 文档解析完成后，这里将显示可追溯的原文出处。
```

## 注意

```text
screen.png 是设计截图，不主动修改像素。
code.html 是参考代码，不作为最终 React 工程代码。
最终开发应由 Codex 按 FRONTEND_SPEC.md 重写。
```
