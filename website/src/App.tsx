import { useEffect, useState } from "react";
import { ArrowUpRight, ChevronDown, CornerDownLeft, Search } from "lucide-react";
import { BrandMark } from "./components/BrandMark";

const FEEDBACK_URL = "https://github.com/RedpoQ/zhifan-feedback";

type StepKey = "organize" | "understand" | "train" | "review";

interface StepItem {
  key: StepKey;
  label: string;
  heading: string;
  summary: string;
  boundary: string;
}

const LEARNING_STEPS: StepItem[] = [
  {
    key: "organize",
    label: "1. 组织",
    heading: "把散落各处的资料和问题，收进同一条线程",
    summary:
      "不用先搭复杂的双链或目录树。把 PDF、网页摘录、外部对话片段和卡住的问题丢进同一个学习线程，下次打开直接接回现场。",
    boundary: "本地即时运行 · 不调用模型",
  },
  {
    key: "understand",
    label: "2. 理解",
    heading: "原文、AI 摘录和你自己的笔记，始终分轨",
    summary:
      "读资料时随时对照原文段落做批注。AI 提炼的内容只作为候选参考，只有经你亲手改写确认后，才沉淀为你的正式笔记。",
    boundary: "阅读与笔记零模型依赖 · 难点拆解按需唤起",
  },
  {
    key: "train",
    label: "3. 训练",
    heading: "合上原文自己讲一遍，专查漏掉的前提和边界",
    summary:
      "一键隐去参考资料进行无提示回忆。系统重点检查前提条件、反例和易混边界，把「感觉看懂了」和「真的能用」明确分开。",
    boundary: "按需唤起模型 · 错因自动归档为薄弱项",
  },
  {
    key: "review",
    label: "4. 复习",
    heading: "不靠打卡刷进度，到期只复查真正卡壳的地方",
    summary:
      "根据你过去真实的回忆表现安排复查间隔。每天打开工作台，3 分钟过完最值得复查的几项，通过检验才记为掌握证据。",
    boundary: "本地确定性排期 · 离线完全可用",
  },
];

const COMPARISON_ROWS = [
  {
    way: "只看书、划线与记笔记",
    problem: "阅读流畅容易制造学会了的错觉，合上书依然写不出来。",
    zhifan: "把原文与笔记绑定，强制留出无提示回忆与边界复查环节。",
  },
  {
    way: "直接问通用 AI 聊天框",
    problem: "答案来得太快，对话一关上下文就散，下次还要从头解释。",
    zhifan: "学习线程持久保存上下文、来源与未解问题，AI 只按需介入。",
  },
  {
    way: "纯背词或零散刷卡工具",
    problem: "适合记孤立词条，很难串联整章概念、前提条件和推导逻辑。",
    zhifan: "保留完整资料章节脉络，复习队列直接回链到原始卡点与笔记。",
  },
];

const PRODUCT_FACTS = [
  {
    title: "数据完全留在你的设备上",
    detail: "不需要注册账号，也不强制把教材和笔记上传云端；随时以标准 Markdown 导出带走。",
  },
  {
    title: "不靠打卡和红点制造焦虑",
    detail: "没有连续签到天数、没有弹窗催促；打开软件时，只呈现今天最值得复查的几项。",
  },
  {
    title: "换天打开，直接接回现场",
    detail: "自动保留上次读到的段落、未解问题和草稿，不再因为中断几天就得从头理一遍。",
  },
];

const FAQ_ITEMS = [
  {
    q: "不配置 API 或断网时还能用吗？",
    a: "可以。资料导入、阅读批注、个人笔记、学习历史和到期复习排期全部在本地直接运行，不消耗任何模型调用。只有在需要深入拆解难点或做边界追问时，才按需调用模型。",
  },
  {
    q: "我的学习资料和笔记保存在哪里？",
    a: "默认保存在你自己的电脑本地，不强制上传云端，也不锁死在某一家模型服务里。",
  },
  {
    q: "知返最适合什么样的人？",
    a: "适合考研、考公、专业课备考的大学生，以及需要系统啃下厚书、论文或技术文档的长期自学者。",
  },
  {
    q: "目前支持哪些平台，什么时候能下载体验？",
    a: "桌面端（Windows / macOS）正在内测打磨核心体验。你可以先在公开反馈页关注更新进度，或留下你最关心的学习场景。",
  },
];

export default function App() {
  const [scrolled, setScrolled] = useState(false);
  const [activeStep, setActiveStep] = useState<StepKey>("organize");
  const [openFaq, setOpenFaq] = useState<number | null>(0);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 18);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  const currentStep = LEARNING_STEPS.find((s) => s.key === activeStep) ?? LEARNING_STEPS[0];

  return (
    <div id="top" className="min-h-dvh flex flex-col">
      <header className="sticky top-0 z-40 px-4 sm:px-6 pt-3 pb-2">
        <div
          aria-hidden="true"
          className={`header-backdrop pointer-events-none absolute inset-x-0 top-0 h-20 transition-opacity duration-200 ${
            scrolled ? "opacity-100" : "opacity-0"
          }`}
        />
        <div
          className={`relative mx-auto max-w-[1040px] flex items-center justify-between gap-4 px-4 sm:px-5 py-2.5 rounded-full transition-[background-color,box-shadow,border-color] duration-200 ${
            scrolled ? "liquid-glass" : "border border-transparent"
          }`}
        >
          <a href="#top" className="inline-flex items-center gap-2.5 whitespace-nowrap">
            <BrandMark className="w-7 h-7 shrink-0" />
            <span className="text-[19px] font-bold tracking-[-0.02em]" style={{ color: "var(--ink)" }}>
              知返
            </span>
            <span className="text-[14px] font-medium" style={{ color: "var(--ink-muted)" }}>
              Zhifan
            </span>
          </a>

          <nav className="hidden md:flex items-center gap-7 text-[14px] font-medium" aria-label="主导航">
            <a href="#workflow" className="nav-link">
              四步闭环
            </a>
            <a href="#difference" className="nav-link">
              有什么不同
            </a>
            <a href="#faq" className="nav-link">
              常见问题
            </a>
          </nav>

          <a
            href={FEEDBACK_URL}
            target="_blank"
            rel="noreferrer"
            className="cta-primary inline-flex items-center gap-1 min-h-[38px] px-4 rounded-full text-[14px] font-semibold whitespace-nowrap"
          >
            <span>内测与反馈</span>
            <ArrowUpRight className="w-4 h-4" />
          </a>
        </div>
      </header>

      <main className="flex-1">
        {/* Hero */}
        <section className="mx-auto max-w-[1040px] px-5 sm:px-7 pt-12 sm:pt-18 pb-16 sm:pb-24">
          <div className="mx-auto max-w-[900px] text-center">
            <h1
              className="m-0 font-bold tracking-[-0.03em] leading-[1.16] heading-balance"
              style={{
                fontSize: "clamp(2.1rem, 4.2vw, 3.45rem)",
                color: "var(--ink)",
              }}
            >
              把读过的资料，变成真正会用的东西
            </h1>
            <p
              className="mx-auto mt-5 mb-0 max-w-[44em] text-[16px] heading-balance"
              style={{ color: "var(--ink-secondary)" }}
            >
              安静的个人桌面学习工具。整理资料、写笔记、不看原文试着讲一遍，到期提醒你复查。
            </p>
            <div className="mt-7 flex justify-center">
              <a
                href={FEEDBACK_URL}
                target="_blank"
                rel="noreferrer"
                className="cta-primary inline-flex items-center gap-1.5 min-h-[44px] px-6 rounded-[12px] text-[16px] font-semibold"
              >
                <span>关注内测进展</span>
                <ArrowUpRight className="w-4 h-4" />
              </a>
            </div>
          </div>

          {/* Atmospheric Backdrop Canvas + Floating Quiet TodayDesk Window */}
          <div
            className="mt-10 sm:mt-14 relative rounded-[24px] overflow-hidden border p-4 sm:p-10 md:p-14"
            style={{
              borderColor: "var(--border)",
              boxShadow: "var(--stage-shadow)",
            }}
          >
            <img
              src="./hero-studio.jpg"
              alt=""
              aria-hidden="true"
              className="hero-wallpaper absolute inset-0 w-full h-full object-cover scale-[1.03] select-none pointer-events-none"
            />
            <div aria-hidden="true" className="hero-scrim absolute inset-0 pointer-events-none" />

            <div
              className="hero-window relative z-10 mx-auto max-w-[760px] rounded-[16px] border overflow-hidden text-left"
              style={{
                backgroundColor: "var(--surface)",
                borderColor: "var(--border)",
              }}
            >
              <div
                className="flex items-center justify-between px-4 sm:px-5 py-3 border-b text-[14px]"
                style={{ borderColor: "var(--border)", backgroundColor: "var(--surface)" }}
              >
                <div className="flex items-center gap-3">
                  <span className="hidden sm:inline-flex items-center gap-1.5" aria-hidden="true">
                    <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: "var(--border-strong)" }} />
                    <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: "var(--border-strong)" }} />
                    <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: "var(--border-strong)" }} />
                  </span>
                  <span className="inline-flex items-center gap-2">
                    <BrandMark className="w-4 h-4 shrink-0" />
                    <span className="font-semibold" style={{ color: "var(--ink)" }}>
                      今日学习台
                    </span>
                  </span>
                </div>
                <span className="inline-flex items-center gap-1.5 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                  <Search className="w-3.5 h-3.5" />
                  <span className="hidden sm:inline">搜索资料或笔记</span>
                </span>
              </div>

              <div className="p-5 sm:p-8 flex flex-col gap-6">
                <div
                  className="rounded-[10px] border p-4 sm:p-5 flex flex-col gap-4"
                  style={{
                    backgroundColor: "var(--surface-subtle)",
                    borderColor: "var(--border)",
                  }}
                >
                  <p className="m-0 text-[16px]" style={{ color: "var(--ink)" }}>
                    为什么缺页异常返回后，必须重新执行触发异常的那条指令？
                  </p>
                  <div className="flex items-center justify-between gap-4 pt-3 border-t text-[14px]" style={{ borderColor: "var(--border)" }}>
                    <span className="truncate" style={{ color: "var(--ink-muted)" }}>
                      输入问题，或拖入 PDF / Markdown 资料
                    </span>
                    <span
                      className="inline-flex items-center gap-1.5 px-3 py-1 rounded-[8px] font-medium shrink-0"
                      style={{
                        backgroundColor: "var(--primary)",
                        color: "var(--on-primary)",
                      }}
                    >
                      <span>开始</span>
                      <CornerDownLeft className="w-3.5 h-3.5" />
                    </span>
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-6 pt-1">
                  <div>
                    <div className="text-[14px] font-semibold mb-2.5" style={{ color: "var(--ink-muted)" }}>
                      今日 3 分钟复查
                    </div>
                    <div className="divide-y border-t" style={{ borderColor: "var(--border)" }}>
                      <div className="py-2.5 flex items-baseline justify-between gap-3">
                        <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                          缺页异常与脏页写回条件
                        </span>
                        <span className="shrink-0 text-[14px] font-medium" style={{ color: "var(--accent)" }}>
                          待回忆
                        </span>
                      </div>
                      <div className="py-2.5 flex items-baseline justify-between gap-3">
                        <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                          多级页表的内存压缩原理
                        </span>
                        <span className="shrink-0 text-[14px]" style={{ color: "var(--verified)" }}>
                          已验证
                        </span>
                      </div>
                    </div>
                  </div>

                  <div>
                    <div className="text-[14px] font-semibold mb-2.5" style={{ color: "var(--ink-muted)" }}>
                      接着上次继续
                    </div>
                    <div className="divide-y border-t" style={{ borderColor: "var(--border)" }}>
                      <div className="py-2.5 flex items-baseline justify-between gap-3">
                        <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                          操作系统 · 虚拟内存第 3 节
                        </span>
                        <span className="shrink-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                          昨天
                        </span>
                      </div>
                      <div className="py-2.5 flex items-baseline justify-between gap-3">
                        <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                          实践与认识的辩证关系笔记
                        </span>
                        <span className="shrink-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                          3 天前
                        </span>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Section 2: Four-step Learning Loop (Focused Single-Moment View) */}
        <section
          id="workflow"
          className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-24 border-t section-anchor"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="max-w-[660px]">
            <h2
              className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
              style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
            >
              一件事，四步真正学会
            </h2>
            <p className="mt-3 mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
              学习不必被拆散在五六个软件里。知返围绕「组织、理解、训练、复习」四个动作收拢流程，每一步都能随时停下、随时继续。
            </p>
          </div>

          <div
            role="tablist"
            aria-label="四步学习流程"
            className="mt-8 inline-grid grid-cols-4 sm:inline-flex p-1 rounded-[12px] border w-full sm:w-auto"
            style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
          >
            {LEARNING_STEPS.map((step) => {
              const selected = step.key === activeStep;
              return (
                <button
                  key={step.key}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() => setActiveStep(step.key)}
                  className="min-h-[40px] px-3 sm:px-5 rounded-[8px] text-[14px] font-medium whitespace-nowrap cursor-pointer transition-[background-color,color,box-shadow] duration-150"
                  style={{
                    backgroundColor: selected ? "var(--surface)" : "transparent",
                    color: selected ? "var(--ink)" : "var(--ink-secondary)",
                    boxShadow: selected ? "0 1px 2px rgba(0, 0, 0, 0.08)" : "none",
                  }}
                >
                  {step.label}
                </button>
              );
            })}
          </div>

          <div className="mt-8 grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-12 items-center">
            <div key={`copy-${activeStep}`} className="panel-enter lg:col-span-5 flex flex-col gap-4">
              <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                {currentStep.heading}
              </h3>
              <p className="m-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                {currentStep.summary}
              </p>
              <div className="pt-3 border-t text-[14px] font-medium" style={{ borderColor: "var(--border)", color: "var(--primary)" }}>
                {currentStep.boundary}
              </div>
            </div>

            <div
              className="lg:col-span-7 min-h-[308px] rounded-[16px] border p-5 sm:p-7 flex flex-col justify-center"
              style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
              aria-live="polite"
            >
              <div key={`panel-${activeStep}`} className="panel-enter">
              {activeStep === "organize" && (
                <div className="flex flex-col gap-4">
                  <div className="text-[14px] font-semibold" style={{ color: "var(--ink-muted)" }}>
                    学习线程 · 操作系统：虚拟内存
                  </div>
                  <ul className="m-0 p-0 list-none divide-y border-t" style={{ borderColor: "var(--border)" }}>
                    <li className="py-3 flex items-baseline justify-between gap-4">
                      <span className="text-[16px]" style={{ color: "var(--ink)" }}>
                        教材 PDF · 第 3 节 缺页处理流程
                      </span>
                      <span className="shrink-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                        原始资料
                      </span>
                    </li>
                    <li className="py-3 flex items-baseline justify-between gap-4">
                      <span className="text-[16px]" style={{ color: "var(--ink)" }}>
                        未解问题：缺页后为什么不能执行下一条指令？
                      </span>
                      <span className="shrink-0 text-[14px]" style={{ color: "var(--accent)" }}>
                        待理解
                      </span>
                    </li>
                    <li className="py-3 flex items-baseline justify-between gap-4">
                      <span className="text-[16px]" style={{ color: "var(--ink)" }}>
                        外部对话摘录 · TLB 与多级页表查询开销
                      </span>
                      <span className="shrink-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                        已保存来源
                      </span>
                    </li>
                  </ul>
                </div>
              )}

              {activeStep === "understand" && (
                <div className="flex flex-col gap-4">
                  <div
                    className="rounded-[10px] p-4 border"
                    style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
                  >
                    <div className="text-[14px] font-medium mb-1.5" style={{ color: "var(--ink-muted)" }}>
                      原文片段 · 第 3 节
                    </div>
                    <p className="m-0 text-[16px]" style={{ color: "var(--ink)" }}>
                      页表项有效位为 0 时，硬件触发缺页异常并陷入内核；操作系统换入页面并更新页表后返回用户态。
                    </p>
                  </div>
                  <div className="rounded-[10px] p-4 border" style={{ borderColor: "var(--border)" }}>
                    <div className="flex items-center justify-between gap-3 mb-1.5 text-[14px]">
                      <span className="font-semibold" style={{ color: "var(--verified)" }}>
                        我确认的笔记
                      </span>
                      <span style={{ color: "var(--ink-muted)" }}>已关联原文锚点</span>
                    </div>
                    <p className="m-0 text-[16px]" style={{ color: "var(--ink)" }}>
                      和普通系统调用不同，缺页异常处理完成后必须把 PC 回调并重新执行触发异常的那一条指令。
                    </p>
                  </div>
                </div>
              )}

              {activeStep === "train" && (
                <div className="flex flex-col gap-4">
                  <div
                    className="rounded-[10px] p-4 border"
                    style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
                  >
                    <div className="text-[14px] font-medium mb-1.5" style={{ color: "var(--ink-muted)" }}>
                      无提示回忆 · 原文已遮蔽
                    </div>
                    <p className="m-0 text-[16px]" style={{ color: "var(--ink)" }}>
                      如果物理内存已经没有空闲页框，缺页处理会多出哪两个关键判断？
                    </p>
                  </div>
                  <div className="divide-y border-t" style={{ borderColor: "var(--border)" }}>
                    <div className="py-3 flex items-baseline justify-between gap-4">
                      <span className="text-[16px]" style={{ color: "var(--ink)" }}>
                        主干流程：使用置换算法选出牺牲页
                      </span>
                      <span className="shrink-0 text-[14px] font-medium" style={{ color: "var(--verified)" }}>
                        答对
                      </span>
                    </div>
                    <div className="py-3 flex items-baseline justify-between gap-4">
                      <span className="text-[16px]" style={{ color: "var(--ink)" }}>
                        边界条件：未判断是否修改位（脏页写回）
                      </span>
                      <span className="shrink-0 text-[14px] font-medium" style={{ color: "var(--accent)" }}>
                        记入薄弱项
                      </span>
                    </div>
                  </div>
                </div>
              )}

              {activeStep === "review" && (
                <div className="flex flex-col gap-4">
                  <div className="flex items-baseline justify-between gap-4 text-[14px]">
                    <span className="font-semibold" style={{ color: "var(--ink-muted)" }}>
                      今日到期复查 · 预计 3 分钟
                    </span>
                    <span style={{ color: "var(--verified)" }}>本地离线调度</span>
                  </div>
                  <ul className="m-0 p-0 list-none divide-y border-t" style={{ borderColor: "var(--border)" }}>
                    <li className="py-3 flex items-baseline justify-between gap-4">
                      <span className="text-[16px]" style={{ color: "var(--ink)" }}>
                        缺页异常后的脏页写回与指令重执行
                      </span>
                      <span className="shrink-0 text-[14px] font-medium" style={{ color: "var(--accent)" }}>
                        48 小时复查
                      </span>
                    </li>
                    <li className="py-3 flex items-baseline justify-between gap-4">
                      <span className="text-[16px]" style={{ color: "var(--ink)" }}>
                        多级页表如何压缩常驻内存占用
                      </span>
                      <span className="shrink-0 text-[14px]" style={{ color: "var(--verified)" }}>
                        已通过 · 7 天后
                      </span>
                    </li>
                  </ul>
                </div>
              )}
              </div>
            </div>
          </div>
        </section>

        {/* Section 3: Comparison Table (1px Architectural Grid) */}
        <section
          id="difference"
          className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-24 border-t section-anchor"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="max-w-[660px]">
            <h2
              className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
              style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
            >
              为什么不是又一个聊天框或笔记软件
            </h2>
            <p className="mt-3 mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
              记下来和聊过一遍都只是学习的开始，真正拉开差距的是合上资料后还能不能调出来。
            </p>
          </div>

          <div
            className="mt-9 rounded-[16px] border overflow-hidden"
            style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
          >
            <div
              className="hidden md:grid grid-cols-12 gap-6 px-6 py-3.5 border-b text-[14px] font-semibold"
              style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)", color: "var(--ink-muted)" }}
            >
              <span className="col-span-3">常见方式</span>
              <span className="col-span-4">容易卡在哪里</span>
              <span className="col-span-5" style={{ color: "var(--ink)" }}>
                知返的做法
              </span>
            </div>
            <ul className="m-0 p-0 list-none divide-y" style={{ borderColor: "var(--border)" }}>
              {COMPARISON_ROWS.map((row) => (
                <li key={row.way} className="grid grid-cols-1 md:grid-cols-12 gap-3 md:gap-6 px-5 sm:px-6 py-5 items-baseline">
                  <div className="md:col-span-3 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                    {row.way}
                  </div>
                  <div className="md:col-span-4 text-[16px]" style={{ color: "var(--ink-muted)" }}>
                    {row.problem}
                  </div>
                  <div className="md:col-span-5 text-[16px]" style={{ color: "var(--ink)" }}>
                    {row.zhifan}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* Section 4: Three Core Principles */}
        <section
          className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-20 border-t"
          style={{ borderColor: "var(--border)" }}
        >
          <ul className="m-0 p-0 list-none divide-y" style={{ borderColor: "var(--border)" }}>
            {PRODUCT_FACTS.map((item) => (
              <li
                key={item.title}
                className="py-7 first:pt-0 last:pb-0 grid grid-cols-1 md:grid-cols-12 gap-3 md:gap-8 items-baseline"
              >
                <h2 className="m-0 md:col-span-4 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                  {item.title}
                </h2>
                <p className="m-0 md:col-span-8 text-[16px] max-w-[54ch]" style={{ color: "var(--ink-secondary)" }}>
                  {item.detail}
                </p>
              </li>
            ))}
          </ul>
        </section>

        {/* Section 5: FAQ Accordion */}
        <section
          id="faq"
          className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-24 border-t section-anchor"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-12 items-start">
            <div className="lg:col-span-4">
              <h2
                className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
                style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
              >
                常见问题
              </h2>
              <p className="mt-3 mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                关于离线可用、数据存放和内测进度的直接回答。
              </p>
            </div>

            <div className="lg:col-span-8 divide-y border-t border-b" style={{ borderColor: "var(--border)" }}>
              {FAQ_ITEMS.map((item, idx) => {
                const isOpen = openFaq === idx;
                return (
                  <div key={item.q}>
                    <button
                      type="button"
                      aria-expanded={isOpen}
                      onClick={() => setOpenFaq(isOpen ? null : idx)}
                      className="w-full py-5 flex items-center justify-between gap-4 text-left cursor-pointer"
                    >
                      <span className="text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                        {item.q}
                      </span>
                      <ChevronDown
                        className="w-4 h-4 shrink-0 transition-transform duration-200"
                        style={{
                          color: "var(--ink-muted)",
                          transform: isOpen ? "rotate(180deg)" : "rotate(0deg)",
                        }}
                      />
                    </button>
                    <div className="faq-panel" data-open={isOpen}>
                      <div className="faq-panel-inner">
                        <p className="m-0 pb-5 text-[16px] max-w-[58ch]" style={{ color: "var(--ink-secondary)" }}>
                          {item.a}
                        </p>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* Closing */}
        <section
          className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-22 border-t text-center"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="mx-auto max-w-[560px]">
            <h2
              className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
              style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
            >
              内测开发中
            </h2>
            <p className="mx-auto mt-3 mb-7 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
              桌面端与学习体验正在持续打磨，欢迎在公开反馈页关注更新或告诉我们你最常用的学习场景。
            </p>
            <a
              href={FEEDBACK_URL}
              target="_blank"
              rel="noreferrer"
              className="cta-primary inline-flex items-center gap-1.5 min-h-[44px] px-6 rounded-[12px] text-[16px] font-semibold"
            >
              <span>前往公开反馈页</span>
              <ArrowUpRight className="w-4 h-4" />
            </a>
          </div>
        </section>
      </main>

      <footer className="border-t" style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}>
        <div className="mx-auto max-w-[1040px] px-5 sm:px-7 py-6 flex items-center justify-between gap-6 flex-wrap text-[14px]">
          <span style={{ color: "var(--ink-muted)" }}>知返 Zhifan · 个人主动学习工作台</span>
          <div className="flex items-center gap-6" style={{ color: "var(--ink-secondary)" }}>
            <a href="#workflow" className="hover:underline">
              四步闭环
            </a>
            <a href="#difference" className="hover:underline">
              有什么不同
            </a>
            <a href={FEEDBACK_URL} target="_blank" rel="noreferrer" className="hover:underline">
              公开反馈
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
