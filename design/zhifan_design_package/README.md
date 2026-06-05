# 知返 v0.1-alpha 前端设计包

本包用于把 Stitch 已确认的 5 个页面整理成可交给 Codex 开发的前端设计资料。

## 包结构

```text
zhifan_design_package/
├── README.md
├── DESIGN.md
├── specs/
│   ├── FRONTEND_SPEC.md
│   ├── CODEX_PROMPT_FRONTEND_STATIC.md
│   └── SOURCE_MAP.md
├── mock/
│   ├── documents.ts
│   ├── qa.ts
│   ├── quiz.ts
│   ├── sources.ts
│   └── settings.ts
└── design/
    ├── screenshots/
    │   ├── 01_document_processing.png
    │   ├── 02_qa_workspace.png
    │   ├── 03_quiz_answer.png
    │   ├── 04_wrong_review.png
    │   └── 05_settings.png
    ├── stitch-export/
    │   ├── 01_document_processing/
    │   ├── 02_qa_workspace/
    │   ├── 03_quiz_answer/
    │   ├── 04_wrong_review/
    │   └── 05_settings/
    └── raw-stitch-zips/
```

## 使用规则

```text
截图：作为视觉基准
code.html：只作为 Stitch 静态参考，不作为最终工程代码
DESIGN.md：作为设计约束
FRONTEND_SPEC.md：作为前端开发规格
CODEX_PROMPT_FRONTEND_STATIC.md：复制给 Codex 生成前端静态骨架
mock/*.ts：作为第一版 mock 数据参考
```

## 当前阶段边界

第一阶段只做前端静态骨架：

```text
React + Vite + TypeScript + Tailwind CSS + shadcn/ui + lucide-react
静态页面
mock 数据
页面状态切换
组件拆分
UI 还原
```

不做：

```text
真实 PDF 解析
真实 DeepSeek 调用
真实 SQLite
真实本地检索
真实后端
Electron 打包
账号系统
通知系统
云同步
团队协作
```
