<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="design/brand/zhifan-banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="design/brand/zhifan-banner-light.svg" />
    <img alt="知返 Zhifan" src="design/brand/zhifan-banner-light.svg" width="720" />
  </picture>
</p>

<h1 align="center">知返 Zhifan</h1>

<p align="center">
  <strong>给想真正掌握一份材料的人：导入教材或笔记，先自己试答一步，再按卡点获得讲解、练习和隔天复习。</strong>
</p>

<p align="center">
  <a href="https://zhifan.redpoq.de5.net"><strong>打开产品网站，先试一张互动图 →</strong></a>
</p>

<p align="center">
  <a href="docs/INSTALL.md">安装或从源码运行</a> ·
  <a href="docs/MODELS.md">配置模型</a> ·
  <a href="https://github.com/RedpoQ/zhifan/issues">反馈问题</a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0--or--later-blue.svg" alt="AGPL-3.0-or-later license" /></a>
  <a href="https://github.com/RedpoQ/zhifan/releases"><img src="https://img.shields.io/github/v/release/RedpoQ/zhifan?include_prereleases&label=release" alt="Latest release" /></a>
  <a href="https://github.com/RedpoQ/zhifan/issues"><img src="https://img.shields.io/github/issues/RedpoQ/zhifan" alt="Open issues" /></a>
</p>

<p align="center">
  <img src="assets/screenshots/learning-units.png" alt="知返资料与学习单元" width="760" />
</p>

本地优先的 AI 学习工作台：资料、笔记和学习进度默认保存在自己的电脑上；不配置模型也能阅读、记笔记和安排复习。

> 当前版本处于 early alpha。界面、数据格式和桌面体验仍在持续开发。

## 它能帮你做什么

- 导入 PDF、DOCX、PPTX 或 Markdown，拆成学习单元
- 先写下自己的理解，再查看讲解和反馈
- 按卡点生成练习、讲解和后续复习
- 记录笔记、学习历史和需要回看的内容
- 资料、笔记和进度默认保存在本机

## 先花 5 分钟试一次

1. 打开[产品网站](https://zhifan.redpoq.de5.net)，先试一张互动图，看它怎么带你把一个概念弄明白。
2. 按[安装与从源码运行](docs/INSTALL.md)在自己电脑上启动知返。
3. 导入[1 页样例资料](docs/examples/active-recall-mini.md)，先写一句自己的理解，再看讲解和反馈。

## 一次学习会怎样进行

1. 导入一份资料，或输入一个想弄懂的问题。
2. 在「资料」中打开文件，查看资料与学习单元。
3. 先写下自己的理解，保留一次真实尝试。
4. 使用 AI 讲解、练习和反馈处理卡点。
5. 之后回到「练习」，继续巩固需要复习的内容。

下面两张截图来自当前主线本地运行的真实界面，使用仓库里的样例资料 `active-recall-mini.md`。

### 今天学习台

<p align="center">
  <img src="assets/screenshots/today.png" alt="知返今天学习台" width="760" />
</p>

### 练习

<p align="center">
  <img src="assets/screenshots/practice.png" alt="知返练习页" width="760" />
</p>

## 模型什么时候会被调用

资料导入、解析、阅读、笔记、历史和复习调度不调用模型。题目生成、AI 学习任务、资料问答、讲解和反馈需要可用模型，在「设置 → AI 与模型」中添加并测试。详见[模型配置](docs/MODELS.md)。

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
