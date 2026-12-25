<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="design/brand/zhifan-banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="design/brand/zhifan-banner-light.svg" />
    <img alt="知返 Zhifan" src="design/brand/zhifan-banner-light.svg" width="760" />
  </picture>
</p>

<p align="center">
  <strong>把一份教材变成今天就能完成的学习任务。</strong><br>
  导入教材或笔记，先自己试答一步，再按卡点获得讲解、练习和后续复习。
</p>

<p align="center">
  <a href="https://zhifan.redpoq.de5.net"><b>产品网站：先试一张互动图</b></a> ·
  <a href="docs/INSTALL.md">安装与源码运行</a> ·
  <a href="docs/MODELS.md">模型配置</a> ·
  <a href="https://github.com/RedpoQ/zhifan/issues">反馈问题</a>
</p>

<p align="center">
  <img src="assets/screenshots/walkthrough.gif" alt="知返界面演示：今天、资料、学习单元、练习、笔记" width="760" />
</p>

当前版本处于 early alpha，界面、数据格式和桌面体验还在开发。

## 它能做什么

- 导入 PDF、DOCX、PPTX 或 Markdown，按需组织学习单元，标出核心要点和原文位置
- 先写下自己的理解，保留一次真实尝试，再看讲解和反馈
- 讲解、练习和后续复习围绕卡点和遗漏展开
- 根据学习记录安排后续复习，回到练习巩固需要回看的内容
- 资料、笔记和学习进度默认保存在本机

## 先花 5 分钟试一次

1. 打开[产品网站](https://zhifan.redpoq.de5.net)，先试一张互动图，看它怎么带你把一个概念弄明白。
2. 按[安装与从源码运行](docs/INSTALL.md)在自己电脑上启动知返。
3. 导入[1 页样例资料](docs/examples/active-recall-mini.md)，先写一句自己的理解，再按[模型配置](docs/MODELS.md)添加模型查看讲解和反馈。

## 一次学习会怎样进行

1. 导入一份资料，或输入一个想弄懂的问题。
2. 在「资料」中打开文件；需要时点「组织教学」，把资料拆成学习单元。
3. 先写下自己的理解，保留一次真实尝试。
4. 使用 AI 讲解、练习和反馈处理卡点（需要先配置模型）。
5. 之后回到「练习」，继续巩固需要复习的内容。

两张截图来自当前主线本地运行的真实界面，使用仓库里的样例资料 `active-recall-mini.md`。

### 资料与学习单元

<p align="center">
  <img src="assets/screenshots/learning-units.png" alt="知返资料与学习单元" width="760" />
</p>

### 练习

<p align="center">
  <img src="assets/screenshots/practice.png" alt="知返练习页" width="760" />
</p>

## 模型什么时候会被调用

资料导入、解析、阅读、笔记、历史和复习调度不调用模型。题目生成、AI 学习任务、资料问答、讲解和反馈需要可用模型，在「设置 → AI 与模型」中添加并选中一个提供商，然后进行连接测试。

知返支持 OpenAI-compatible 端点、本地模型和多个远程 Provider。没有可用模型时，模型能力会明确失败，并引导你去设置页面。详见[模型配置](docs/MODELS.md)。

## 数据放在哪里

- 默认没有账号、云同步或多人协作。
- SQLite、全文索引、原始资料和学习记录默认保存在本机。
- 使用远程模型时，执行该功能所需的输入和资料片段可能发送给你配置的模型服务商。
- 不需要模型的功能不会发送学习内容。

详细说明见 [SECURITY.md](SECURITY.md)。

## 安装与更多文档

- [安装与从源码运行](docs/INSTALL.md)
- [模型配置](docs/MODELS.md)
- [当前限制](docs/LIMITS.md)
- [参与贡献](CONTRIBUTING.md)
- [安全与隐私](SECURITY.md)
- [许可证（AGPL-3.0-or-later）](LICENSE)
