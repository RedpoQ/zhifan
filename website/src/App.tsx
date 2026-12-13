import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ArrowUpRight, CornerDownLeft } from "lucide-react";
import { BrandMark } from "./components/BrandMark";
import { InteractiveVisualsSection } from "./components/InteractiveVisualsSection";
import { WorkflowVisual, type StepKey } from "./components/WorkflowVisuals";

const FEEDBACK_URL = "https://github.com/RedpoQ/zhifan-feedback";
const NAV_SECTIONS = ["workflow", "visuals", "difference", "faq"] as const;
type NavSectionId = (typeof NAV_SECTIONS)[number];

function Reveal({
  children,
  className = "",
  delay = 0,
}: {
  children: ReactNode;
  className?: string;
  delay?: number;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { threshold: 0.1, rootMargin: "0px 0px -40px 0px" },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  return (
    <div
      ref={ref}
      className={`reveal ${visible ? "is-visible" : ""} ${className}`}
      style={delay > 0 ? { transitionDelay: `${delay}ms` } : undefined}
    >
      {children}
    </div>
  );
}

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
    label: "组织资料",
    heading: "导入后直接阅读，需要时再整理成学习单元",
    summary:
      "支持导入 PDF、Word、Markdown 或 PPT 资料并立即阅读；想系统推进时，再按章节显式整理出学习单元与前置脉络，随时标出当前停靠点。",
    boundary: "本地解析与阅读 · 教学组织按需触发",
  },
  {
    key: "understand",
    label: "拆解理解",
    heading: "把难懂的机制画成图，与原文和笔记并排对照",
    summary:
      "遇到抽象流程或易混概念，教练可以画成图解帮你看清逻辑；你随时写下自己的改写笔记，AI 候选提炼只作参考，不替你假装学会。",
    boundary: "阅读与笔记本地可用 · 教练图解按需唤起",
  },
  {
    key: "train",
    label: "主动训练",
    heading: "合上资料试答，让教练帮你定位卡点",
    summary:
      "不看原文完成无提示作答或变式练习，教练不只给标准答案，而是帮你找出漏掉的前提、反例或边界条件，避免盲目重读。",
    boundary: "出题与诊断按需调用模型 · 薄弱项留痕可查",
  },
  {
    key: "review",
    label: "间隔复习",
    heading: "看得见的掌握进度与间隔复查时间轴",
    summary:
      "薄弱项自动收紧复查间隔，连续通过检验则拉长周期。每天打开工作台，用几分钟过完今天最值得复查的内容。",
    boundary: "本地确定性排期 · 离线照常安排",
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
    title: "资料与记录默认保存在本地",
    detail:
      "无需注册账号，教材、笔记与学习历史默认存在你的电脑本地；仅在需要教练讲解、出题或诊断时，才按需请求你自行配置的模型服务。",
  },
  {
    title: "不靠打卡和红点制造焦虑",
    detail: "没有连续签到天数、没有弹窗催促；打开软件时，只呈现今天最值得复查的几项。",
  },
  {
    title: "换天打开，直接接回现场",
    detail: "自动保留上次的对话、读到的段落、未解问题和草稿，不再因为中断几天就得从头理一遍。",
  },
];

const FAQ_ITEMS = [
  {
    q: "没有教材，或者没配置模型时还能用吗？",
    a: "没有教材完全可以，直接输入一个问题就能开始学习。如果没有配置可用模型，资料阅读、个人笔记、历史记录与已有内容的复习排期仍可本地运行；教练讲解、出题与诊断则会明确提示配置模型，不会伪造结果。",
  },
  {
    q: "我的学习资料和笔记保存在哪里？",
    a: "默认保存在你自己的电脑本地，不建账号也不强制上传云端；调用云端模型时只发送当前教学所需上下文，你也可以接入自己信任的网关或本地模型。",
  },
  {
    q: "知返最适合什么样的人？",
    a: "适合考研、专业课备考的大学生，以及平时从具体问题出发、或需要啃下教材与技术文档的长期自学者。",
  },
  {
    q: "目前支持哪些平台，什么时候能下载体验？",
    a: "桌面端（优先 Windows）正在内测打磨核心体验。你可以先在公开反馈页关注更新进度，或留下你最关心的学习场景。",
  },
];

export default function App() {
  const [scrolled, setScrolled] = useState(false);
  const [scrollProgress, setScrollProgress] = useState(0);
  const [heroParallax, setHeroParallax] = useState(0);
  const [activeNav, setActiveNav] = useState<NavSectionId | null>(null);
  const [activeStep, setActiveStep] = useState<StepKey>("organize");
  const stepTabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  useEffect(() => {
    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const onScroll = () => {
      const y = window.scrollY;
      setScrolled(y > 18);
      if (y < 220) {
        setActiveNav(null);
      }
      const maxScroll = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
      setScrollProgress(Math.min(1, Math.max(0, y / maxScroll)));
      if (!prefersReduced) {
        setHeroParallax(Math.min(1, y / 420));
      }
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    const elements = NAV_SECTIONS.map((id) => document.getElementById(id)).filter(
      (el): el is HTMLElement => el !== null,
    );
    if (elements.length === 0) return;

    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible.length > 0) {
          setActiveNav(visible[0].target.id as NavSectionId);
        } else if (window.scrollY < 260) {
          setActiveNav(null);
        }
      },
      { rootMargin: "-22% 0px -58% 0px", threshold: 0.05 },
    );

    elements.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, []);

  const currentStep = LEARNING_STEPS.find((s) => s.key === activeStep) ?? LEARNING_STEPS[0];

  const handleStepKeyDown = (e: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let nextIndex: number | null = null;
    if (e.key === "ArrowRight") nextIndex = (index + 1) % LEARNING_STEPS.length;
    else if (e.key === "ArrowLeft") nextIndex = (index - 1 + LEARNING_STEPS.length) % LEARNING_STEPS.length;
    else if (e.key === "Home") nextIndex = 0;
    else if (e.key === "End") nextIndex = LEARNING_STEPS.length - 1;
    if (nextIndex !== null) {
      e.preventDefault();
      setActiveStep(LEARNING_STEPS[nextIndex].key);
      stepTabRefs.current[nextIndex]?.focus();
    }
  };

  return (
    <div id="top" className="min-h-dvh flex flex-col">
      <header className="sticky top-0 z-40 px-4 sm:px-6 pt-3 pb-2">
        <div
          aria-hidden="true"
          className="pointer-events-none fixed top-0 left-0 right-0 z-50 h-[2px] origin-left transition-opacity duration-200"
          style={{
            backgroundColor: "var(--primary)",
            opacity: scrolled ? 0.55 : 0,
            transform: `scaleX(${scrollProgress})`,
          }}
        />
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
            <a href="#workflow" className="nav-link" data-active={activeNav === "workflow"}>
              如何学习
            </a>
            <a href="#visuals" className="nav-link" data-active={activeNav === "visuals"}>
              难点图解
            </a>
            <a href="#difference" className="nav-link" data-active={activeNav === "difference"}>
              有什么不同
            </a>
            <a href="#faq" className="nav-link" data-active={activeNav === "faq"}>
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
                fontSize: "clamp(2.25rem, 4.5vw, 3.6rem)",
                color: "var(--ink)",
              }}
            >
              你的桌面学习教练
            </h1>
            <p
              className="mx-auto mt-5 mb-0 max-w-[44em] text-[16px] heading-balance"
              style={{ color: "var(--ink-secondary)" }}
            >
              直接问一个问题，或放进一份资料，都在同一个工作台里。帮你讲清卡住的地方，检验是否真懂，再按节奏提醒复习。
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
              className="hero-wallpaper absolute inset-0 w-full h-full object-cover select-none pointer-events-none"
              style={{
                transform: `scale(1.06) translate3d(0, ${(heroParallax * 14).toFixed(1)}px, 0)`,
              }}
            />
            <div aria-hidden="true" className="hero-scrim absolute inset-0 pointer-events-none" />

            <div
              className="hero-window relative z-10 mx-auto max-w-[760px] rounded-[16px] border overflow-hidden text-left"
              style={{
                backgroundColor: "var(--surface)",
                borderColor: "var(--border)",
                transform: `translate3d(0, ${(-heroParallax * 6).toFixed(1)}px, 0)`,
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
                <span
                  className="inline-flex items-center px-2.5 py-0.5 rounded-full border text-[13px] font-medium select-none"
                  style={{
                    backgroundColor: "var(--surface-subtle)",
                    borderColor: "var(--border)",
                    color: "var(--ink-muted)",
                  }}
                >
                  界面示意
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
                      直接问一个问题，或拖入 PDF / Markdown 资料
                    </span>
                    <span
                      aria-hidden="true"
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[8px] border text-[13px] font-medium shrink-0 select-none"
                      style={{
                        backgroundColor: "var(--surface)",
                        borderColor: "var(--border)",
                        color: "var(--ink-muted)",
                      }}
                    >
                      <span>回车开始</span>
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

        {/* Section 2: Learning Moments (Focused Single-Moment View) */}
        <section
          id="workflow"
          className="border-t section-anchor"
          style={{ borderColor: "var(--border)" }}
        >
          <Reveal className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-24">
          <div className="max-w-[660px]">
            <h2
              className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
              style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
            >
              一次学习可以这样展开
            </h2>
            <p className="mt-3 mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
              不必按固定顺序走完四步。你可以从一句提问直接开始理解，也可以导入资料按需整理，或打开软件先过一遍到期复查。
            </p>
          </div>

          <div
            role="tablist"
            aria-label="学习工作台环节"
            className="mt-8 grid grid-cols-2 sm:inline-flex p-1 rounded-[12px] border w-full sm:w-auto gap-1 sm:gap-0"
            style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
          >
            {LEARNING_STEPS.map((step, index) => {
              const selected = step.key === activeStep;
              return (
                <button
                  key={step.key}
                  ref={(el) => {
                    stepTabRefs.current[index] = el;
                  }}
                  id={`workflow-tab-${step.key}`}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  aria-controls={`workflow-panel-${step.key}`}
                  tabIndex={selected ? 0 : -1}
                  onClick={() => setActiveStep(step.key)}
                  onKeyDown={(e) => handleStepKeyDown(e, index)}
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

          <div
            id={`workflow-panel-${activeStep}`}
            role="tabpanel"
            aria-labelledby={`workflow-tab-${activeStep}`}
            className="mt-8 grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-12 items-center"
          >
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
              className="lg:col-span-7 min-h-[416px] rounded-[16px] border p-5 sm:p-7 flex flex-col justify-center"
              style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
              aria-live="polite"
            >
              <div key={`panel-${activeStep}`} className="panel-enter">
                <WorkflowVisual step={activeStep} />
              </div>
            </div>
          </div>
          </Reveal>
        </section>

        <div className="section-band border-t" style={{ borderColor: "var(--border)" }}>
          <Reveal>
            <InteractiveVisualsSection />
          </Reveal>
        </div>

        {/* Section 3: Comparison Table (1px Architectural Grid) */}
        <section
          id="difference"
          className="border-t section-anchor"
          style={{ borderColor: "var(--border)" }}
        >
          <Reveal className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-24">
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
          </Reveal>
        </section>

        {/* Section 4: Three Core Principles */}
        <section
          className="section-band border-t"
          style={{ borderColor: "var(--border)" }}
        >
          <Reveal className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-20">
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
          </Reveal>
        </section>

        {/* Section 5: FAQ Static Architectural Grid (zero bounce, immediate scan) */}
        <section
          id="faq"
          className="border-t section-anchor"
          style={{ borderColor: "var(--border)" }}
        >
          <Reveal className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-24">
          <div className="max-w-[660px]">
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

          <div className="mt-10 grid grid-cols-1 md:grid-cols-2 gap-x-12 gap-y-9">
            {FAQ_ITEMS.map((item) => (
              <div key={item.q} className="pt-5 border-t" style={{ borderColor: "var(--border)" }}>
                <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                  {item.q}
                </h3>
                <p className="mt-2.5 mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                  {item.a}
                </p>
              </div>
            ))}
          </div>
          </Reveal>
        </section>

        {/* Closing */}
        <section
          className="section-band border-t text-center"
          style={{ borderColor: "var(--border)" }}
        >
          <Reveal className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-22">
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
          </Reveal>
        </section>
      </main>

      <footer className="border-t" style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}>
        <div className="mx-auto max-w-[1040px] px-5 sm:px-7 py-6 flex items-center justify-between gap-6 flex-wrap text-[14px]">
          <span style={{ color: "var(--ink-muted)" }}>知返 Zhifan · 桌面学习教练工作台</span>
          <div className="flex items-center gap-6" style={{ color: "var(--ink-secondary)" }}>
            <a href="#workflow" className="hover:underline">
              如何学习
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
