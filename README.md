<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="design/brand/zhifan-banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="design/brand/zhifan-banner-light.svg" />
    <img alt="知返 Zhifan" src="design/brand/zhifan-banner-light.svg" width="880" />
  </picture>
</p>

<p align="center">
  <strong>不替你答，先让你试一步，再按卡点讲解、按学习记录安排后续复习。</strong><br>
  导入教材或笔记，把一份资料变成今天就能完成的学习任务。
</p>

<p align="center">
  <a href="https://zhifan.redpoq.de5.net"><img src="https://img.shields.io/badge/%E2%96%B6%20%E6%89%93%E5%BC%80%E4%BA%A7%E5%93%81%E7%BD%91%E7%AB%99-%E5%85%88%E8%AF%95%E4%B8%80%E5%BC%A0%E4%BA%92%E5%8A%A8%E5%9B%BE-2B4C7E?style=for-the-badge" alt="打开产品网站，先试一张互动图" /></a>
  <a href="docs/INSTALL.md"><img src="https://img.shields.io/badge/%E2%AC%87%20%E5%AE%89%E8%A3%85%E4%B8%8E%E4%BB%8E%E6%BA%90%E7%A0%81%E8%BF%90%E8%A1%8C--161A1F?style=for-the-badge" alt="安装与从源码运行" /></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/%E6%9C%AC%E5%9C%B0%E4%BC%98%E5%85%88-%E6%95%B0%E6%8D%AE%E7%95%99%E5%9C%A8%E6%9C%AC%E6%9C%BA-2B4C7E?style=flat-square" alt="本地优先，数据留在本机" />
  <img src="https://img.shields.io/badge/%E5%85%8D%E6%B3%A8%E5%86%8C-%E5%BC%80%E7%AE%B1%E5%8D%B3%E7%94%A8-2B4C7E?style=flat-square" alt="免注册，开箱即用" />
  <img src="https://img.shields.io/badge/%E6%A8%A1%E5%9E%8B%E5%8F%AF%E9%80%89-%E4%B8%8D%E5%A1%AB%E4%B9%9F%E8%83%BD%E7%94%A8-2B4C7E?style=flat-square" alt="模型可选，不填也能用" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0--or--later-2B4C7E?style=flat-square" alt="AGPL-3.0-or-later license" /></a>
</p>

<p align="center">
  <img src="assets/screenshots/walkthrough.gif" alt="知返界面操作演示：今天、资料、学习单元、练习、笔记" width="880" />
</p>

> [!NOTE]
> 当前版本处于 early alpha。界面、数据格式和桌面体验仍在持续开发。当前唯一公开安装包 `v0.1-alpha` 早于当前主线，界面以本页截图为准。

## ✨ 它能帮你做什么

<table>
  <tr>
    <td width="50%" valign="top">
      <b>📥 导入资料</b><br>
      把 PDF、DOCX、PPTX 或 Markdown 按需组织学习单元，标出核心要点和原文位置。
    </td>
    <td width="50%" valign="top">
      <b>✍️ 先试一步</b><br>
      先写下自己的理解，保留一次真实尝试，再看讲解和反馈。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <b>🎯 按卡点练习</b><br>
      讲解、练习和后续复习围绕你的卡点和遗漏展开。
    </td>
    <td width="50%" valign="top">
      <b>🔁 后续复习</b><br>
      根据已有学习记录，回到练习巩固需要回看的内容。
    </td>
  </tr>
</table>

## 🚀 先花 5 分钟试一次

1. 打开[产品网站](https://zhifan.redpoq.de5.net)，先试一张互动图，看它怎么带你把一个概念弄明白。
2. 按[安装与从源码运行](docs/INSTALL.md)在自己电脑上启动知返。
3. 导入[1 页样例资料](docs/examples/active-recall-mini.md)，先写一句自己的理解，再按[模型配置](docs/MODELS.md)添加模型，查看讲解和反馈。

> [!TIP]
> 不想先安装也可以：产品网站上可以直接点开互动演示；样例资料只有 1 页，5 分钟能走完一轮。

<details>
<summary>从源码运行（命令）</summary>

```bash
git clone https://github.com/RedpoQ/zhifan.git
cd zhifan
python3.12 -m venv backend/.venv
backend/.venv/bin/python -m pip install -e ./backend

# 终端 A：后端 http://127.0.0.1:8010
bash scripts/dev-backend.sh

# 终端 B：前端 http://127.0.0.1:5173
cd frontend && npm install && npm run dev
```

需要 Python 3.12 和 Node.js 24；桌面窗口还需要 Go 1.27.3、GTK 4 和 WebKitGTK 6。完整说明见 [docs/INSTALL.md](docs/INSTALL.md)。

</details>

## 🧭 一次学习会怎样进行

<p align="center">
  <img src="assets/workflow.svg" alt="学习流程：导入资料 → 打开学习单元 → 先写自己的理解 → 讲解与练习 → 后续复习" width="880" />
</p>

下面三张截图来自当前主线本地运行的真实界面，使用仓库里的样例资料 `active-recall-mini.md`。

### 今天：先做什么

<p align="center">
  <img src="assets/screenshots/today.png" alt="知返今天页" width="880" />
</p>

### 资料与学习单元

<p align="center">
  <img src="assets/screenshots/learning-units.png" alt="知返资料与学习单元" width="880" />
</p>

### 练习

<p align="center">
  <img src="assets/screenshots/practice.png" alt="知返练习页" width="880" />
</p>

## 🔌 模型什么时候会被调用

> [!NOTE]
> 资料导入、解析、阅读、笔记、历史和复习调度不调用模型；题目生成、AI 学习任务、资料问答、讲解和反馈需要可用模型。

在「设置 → AI 与模型」中添加并选中一个提供商，然后进行连接测试。知返支持 OpenAI-compatible 端点、本地模型和多个远程 Provider。没有可用模型时，模型能力会明确失败，并引导你去设置页面。详见[模型配置](docs/MODELS.md)。

## 🔒 数据放在哪里

- 默认没有账号、云同步或多人协作。
- SQLite、全文索引、原始资料和学习记录默认保存在本机。
- 使用远程模型时，执行该功能所需的输入和资料片段可能发送给你配置的模型服务商。
- 不需要模型的功能不会发送学习内容。

详细说明见 [SECURITY.md](SECURITY.md)。

## 📚 安装与更多文档

| 想了解 | 文档 |
| --- | --- |
| 安装或从源码运行当前主线 | [docs/INSTALL.md](docs/INSTALL.md) |
| 配置模型提供商 | [docs/MODELS.md](docs/MODELS.md) |
| 当前限制与未完成部分 | [docs/LIMITS.md](docs/LIMITS.md) |
| 参与贡献 | [CONTRIBUTING.md](CONTRIBUTING.md) |
| 安全与隐私 | [SECURITY.md](SECURITY.md) |
| Windows 便携版（v0.1-alpha，早于当前主线） | [Releases](https://github.com/RedpoQ/zhifan/releases) |
