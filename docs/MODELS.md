# 模型配置

资料导入、解析、阅读、笔记、历史和复习调度不调用模型。题目生成、AI 学习任务、资料问答、讲解和反馈需要可用模型。

## 添加提供商

打开「设置 → AI 与模型」，选择一个预设或自定义 OpenAI-compatible 端点，填写 API Key 和模型名，保存后做一次连接测试，并选中为当前模型。本地模型不需要 API Key。

支持的预设：

- 国内主流：DeepSeek、通义千问（Qwen）、智谱 GLM、Moonshot（Kimi）、硅基流动（SiliconFlow）
- 国际主流：OpenCode Go、OpenAI、Anthropic（Claude）、Google Gemini
- 本地模型：Ollama（默认 `http://127.0.0.1:11434/v1`）、LM Studio（默认 `http://127.0.0.1:1234/v1`）
- 自定义：任何 OpenAI-compatible 端点

## 没有可用模型时

模型能力会明确失败，并引导你去设置页面；知返不会伪造题目、反馈或学习结论。资料导入、阅读、笔记和复习调度不受影响。
