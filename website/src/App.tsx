import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowUpRight, CornerDownLeft, FileText } from "lucide-react";
import { DemoTabs } from "./components/DemoTabs";
import { BrandMark } from "./components/BrandMark";
import { InteractiveVisualsSection } from "./components/InteractiveVisualsSection";
import { WorkflowVisual, type StepKey } from "./components/WorkflowVisuals";

const FEEDBACK_URL = "https://github.com/RedpoQ/zhifan-feedback";
const NAV_SECTIONS = ["workflow", "visuals", "difference", "faq"] as const;
type NavSectionId = (typeof NAV_SECTIONS)[number];
type EntryMode = "question" | "material";

const ENTRY_TABS = [
  { key: "question", label: "直接提问" },
  { key: "material", label: "带份资料" },
] as const;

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
      "导入 PDF、Word、Markdown 或 PPT 就能阅读。按章节整理后，可以看到先学什么、哪些内容需要补习。",
    boundary: "资料在本机解析，随时回到教材原文",
  },
  {
    key: "understand",
    label: "拆解理解",
    heading: "把难懂的机制画成图，与原文和笔记并排对照",
    summary:
      "顺着图看一遍缺页处理流程，再用自己的话记下为什么要重新执行那条指令。",
    boundary: "原文和笔记保存在本机，生成图解需要模型",
  },
  {
    key: "train",
    label: "主动训练",
    heading: "合上资料试答，让教练帮你定位卡点",
    summary:
      "你记得要换掉一个页面，却漏了一个关键判断。教练指出漏掉的条件，再换个问法让你试一次。",
    boundary: "出题和点评需要配置 AI 模型",
  },
  {
    key: "review",
    label: "间隔复习",
    heading: "看得见的掌握进度与间隔复查时间轴",
    summary:
      "越容易忘的内容，越早安排复习。下次打开知返，先花几分钟看看上次漏掉的条件还能不能想起来。",
    boundary: "复习时间在本机安排",
  },
];

const COMPARISON_ROWS = [
  {
    way: "只看书、划线与记笔记",
    problem: "阅读流畅容易制造学会了的错觉，合上书依然写不出来。",
    zhifan: "合上原文试着回忆，卡住时能从笔记回到对应段落。",
  },
  {
    way: "直接问通用 AI 聊天框",
    problem: "答案来得太快，对话一关上下文就散，下次还要从头解释。",
    zhifan: "留住上次的对话、资料和没弄懂的问题，下次接着学。",
  },
  {
    way: "纯背词或零散刷卡工具",
    problem: "适合记孤立词条，很难串联整章概念、前提条件和推导逻辑。",
    zhifan: "保留完整资料章节脉络，复习队列直接回链到原始卡点与笔记。",
  },
];

const PRODUCT_FACTS = [
  {
    image: "./card-local.webp",
    alt: "瓷白桌面上摆放着哑光金属方块与一叠空白纸页，象征本地掌控",
    title: "资料与记录默认保存在本地",
    detail:
      "无需注册账号，教材、笔记与学习历史默认存在你的电脑本地；仅在需要教练讲解、出题或诊断时，才按需请求你自行配置的模型服务。",
  },
  {
    image: "./card-calm.webp",
    alt: "清晨阳光穿过百叶投在瓷白墙面与一枚深蓝色陶瓷镇纸上，象征安静专注",
    title: "不靠打卡和红点制造焦虑",
    detail:
      "没有连续签到天数、没有弹窗催促；打开软件时，只呈现今天最值得复查的几项。",
  },
  {
    image: "./card-resume.webp",
    alt: "平摊在瓷白桌面上的空白精装书与深蓝色丝带书签，象征随时接回上次现场",
    title: "换天打开，直接接回现场",
    detail:
      "自动保留上次的对话、读到的段落、未解问题和草稿，不再因为中断几天就得从头理一遍。",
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
    a: "GitHub 上有 Windows 64 位便携版 v0.1-alpha。新版仍在内测，本页演示的界面和功能可能与早期版本不同。",
  },
];

export default function App() {
  const [scrolled, setScrolled] = useState(false);
  const [scrollProgress, setScrollProgress] = useState(0);
  const [heroParallax, setHeroParallax] = useState(0);
  const [allowAmbientVideo, setAllowAmbientVideo] = useState(false);
  const [activeNav, setActiveNav] = useState<NavSectionId | null>(null);
  const [entryMode, setEntryMode] = useState<EntryMode>("question");
  const [activeStep, setActiveStep] = useState<StepKey>("train");

  useEffect(() => {
    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const isDesktop = window.matchMedia("(min-width: 640px)").matches;
    setAllowAmbientVideo(!prefersReduced && isDesktop);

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
            href="#beta"
            className="cta-primary inline-flex items-center gap-1 min-h-[44px] px-3.5 sm:px-4 rounded-full text-[14px] font-semibold whitespace-nowrap"
          >
            <span>体验与反馈</span>
            <ArrowDown className="w-4 h-4" />
          </a>
        </div>
      </header>

      <main className="flex-1">
        {/* Hero */}
        <section className="intro mx-auto max-w-[1040px] px-4 sm:px-7 pt-9 sm:pt-14 pb-16 sm:pb-24">
          <div className="mx-auto max-w-[900px] text-center">
            <h1
              className="m-0 font-bold tracking-[-0.03em] leading-[1.16] heading-balance"
              style={{
                fontSize: "clamp(2.2rem, 4.5vw, 3.6rem)",
                color: "var(--ink)",
              }}
            >
              你的桌面学习教练
            </h1>
            <p
              className="mx-auto mt-5 mb-0 px-2 max-w-[42em] text-[16px] heading-balance"
              style={{ color: "var(--ink-secondary)" }}
            >
              直接问一个问题，或放进一份资料，都在同一个工作台里。<br className="hidden sm:inline" />
              帮你讲清卡住的地方，合上书检验是否真懂，再按节奏提醒复习。
            </p>
            <div className="mt-6 flex flex-wrap justify-center items-center gap-x-6 gap-y-2">
              <a
                href="#beta"
                className="cta-primary inline-flex items-center gap-2 min-h-[44px] px-5 rounded-[12px] font-semibold"
              >
                体验 Windows 早期版 <ArrowDown size={16} aria-hidden />
              </a>
              <a
                href="#visuals"
                className="inline-flex items-center gap-1 min-h-[44px] font-medium text-[var(--primary)] hover:underline"
              >
                动手试一张难点图解 <ArrowDown size={15} aria-hidden />
              </a>
            </div>
          </div>

          {/* Atmospheric Flowing Light Canvas + Floating Quiet TodayDesk Window */}
          <div
            className="intro-stage mt-9 sm:mt-12 relative rounded-[24px] overflow-hidden border p-3 sm:p-10 md:p-14"
            style={{
              borderColor: "var(--border)",
              boxShadow: "var(--stage-shadow)",
            }}
          >
            {allowAmbientVideo ? (
              <video
                src="./hero-ambient.mp4"
                poster="./studio-wide.webp"
                autoPlay
                loop
                muted
                playsInline
                aria-hidden="true"
                className="hero-wallpaper absolute inset-0 w-full h-full object-cover select-none pointer-events-none"
                style={{
                  transform: `scale(1.06) translate3d(0, ${(heroParallax * 14).toFixed(1)}px, 0)`,
                }}
              />
            ) : (
              <img
                src="./studio-wide.webp"
                srcSet="./studio-small.webp 640w, ./studio-wide.webp 1280w"
                sizes="(max-width: 640px) 95vw, 984px"
                fetchPriority="high"
                alt=""
                aria-hidden="true"
                className="hero-wallpaper absolute inset-0 w-full h-full object-cover select-none pointer-events-none"
                style={{
                  transform: `scale(1.06) translate3d(0, ${(heroParallax * 14).toFixed(1)}px, 0)`,
                }}
              />
            )}
            <div aria-hidden="true" className="hero-scrim absolute inset-0 pointer-events-none" />

            <div
              className="hero-window relative z-10 mx-auto max-w-[760px] rounded-[16px] border overflow-hidden text-left"
              style={{
                backgroundColor: "var(--surface)",
                borderColor: "var(--border)",
                transform: `translate3d(0, ${(-heroParallax * 6).toFixed(1)}px, 0)`,
              }}
            >
              {/* Window Top Bar */}
              <div
                className="flex items-center justify-between gap-3 px-4 sm:px-5 py-2.5 border-b text-[14px]"
                style={{ borderColor: "var(--border)", backgroundColor: "var(--surface)" }}
              >
                <div className="flex items-center gap-3 min-w-0">
                  <span className="hidden sm:inline-flex items-center gap-1.5" aria-hidden="true">
                    <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: "var(--border-strong)" }} />
                    <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: "var(--border-strong)" }} />
                    <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: "var(--border-strong)" }} />
                  </span>
                  <span className="inline-flex items-center gap-2 min-w-0">
                    <BrandMark className="w-4 h-4 shrink-0" />
                    <span className="font-semibold truncate" style={{ color: "var(--ink)" }}>
                      今日学习台
                    </span>
                    <span className="hidden sm:inline text-[13px]" style={{ color: "var(--ink-muted)" }}>
                      · 界面示意
                    </span>
                  </span>
                </div>

                <DemoTabs
                  scope="hero-entry"
                  label="切换工作台入口示意"
                  items={ENTRY_TABS}
                  selected={entryMode}
                  onSelect={setEntryMode}
                  className="section-tabs hero-entry-tabs inline-flex shrink-0 bg-[var(--surface-subtle)] !p-[3px] !rounded-[10px]"
                />
              </div>

              {/* Window Content */}
              <div
                id={`hero-entry-panel-${entryMode}`}
                role="tabpanel"
                aria-labelledby={`hero-entry-tab-${entryMode}`}
                className="p-4 sm:p-7 min-h-[296px] flex flex-col justify-between gap-6"
              >
                {entryMode === "question" ? (
                  <div key="entry-q" className="panel-enter flex flex-col gap-6">
                    <div
                      className="rounded-[12px] border p-4 sm:p-5 flex flex-col gap-4"
                      style={{
                        backgroundColor: "var(--surface-subtle)",
                        borderColor: "var(--border)",
                      }}
                    >
                      <p className="m-0 text-[16px]" style={{ color: "var(--ink)" }}>
                        为什么缺页异常返回后，必须重新执行触发异常的那条指令？
                      </p>
                      <div
                        className="flex items-center justify-between gap-4 pt-3 border-t text-[14px]"
                        style={{ borderColor: "var(--border)" }}
                      >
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

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-6">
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
                            <span className="shrink-0 text-[14px] font-medium" style={{ color: "var(--verified)" }}>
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
                ) : (
                  <div key="entry-m" className="panel-enter flex flex-col gap-6">
                    <div
                      className="rounded-[12px] border p-4 sm:p-5 flex flex-col gap-4"
                      style={{
                        backgroundColor: "var(--surface-subtle)",
                        borderColor: "var(--border)",
                      }}
                    >
                      <div className="flex items-center justify-between gap-3">
                        <div className="inline-flex items-center gap-2.5 min-w-0">
                          <FileText className="w-5 h-5 shrink-0" style={{ color: "var(--primary)" }} aria-hidden="true" />
                          <span className="text-[16px] font-medium truncate" style={{ color: "var(--ink)" }}>
                            深入理解计算机系统 · 第 9 章 虚拟内存.pdf
                          </span>
                        </div>
                        <span className="shrink-0 text-[13px] font-medium" style={{ color: "var(--verified)" }}>
                          本地解析就绪
                        </span>
                      </div>
                      <div
                        className="flex items-center justify-between gap-4 pt-3 border-t text-[14px]"
                        style={{ borderColor: "var(--border)" }}
                      >
                        <span className="truncate" style={{ color: "var(--ink-muted)" }}>
                          导入后可直接阅读原文，需要时再按章节整理学习单元
                        </span>
                        <span
                          aria-hidden="true"
                          className="shrink-0 text-[13px] font-medium"
                          style={{ color: "var(--ink-secondary)" }}
                        >
                          PDF / Word / MD
                        </span>
                      </div>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-6">
                      <div>
                        <div className="text-[14px] font-semibold mb-2.5" style={{ color: "var(--ink-muted)" }}>
                          章节脉络（按需整理）
                        </div>
                        <div className="divide-y border-t" style={{ borderColor: "var(--border)" }}>
                          <div className="py-2.5 flex items-baseline justify-between gap-3">
                            <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                              01 物理与虚拟寻址
                            </span>
                            <span className="shrink-0 text-[14px] font-medium" style={{ color: "var(--verified)" }}>
                              已验证
                            </span>
                          </div>
                          <div className="py-2.5 flex items-baseline justify-between gap-3">
                            <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                              03 缺页异常处理
                            </span>
                            <span className="shrink-0 text-[14px] font-medium" style={{ color: "var(--primary)" }}>
                              学到这里
                            </span>
                          </div>
                        </div>
                      </div>

                      <div>
                        <div className="text-[14px] font-semibold mb-2.5" style={{ color: "var(--ink-muted)" }}>
                          共用同一工作台
                        </div>
                        <div className="divide-y border-t" style={{ borderColor: "var(--border)" }}>
                          <div className="py-2.5 flex items-baseline justify-between gap-3">
                            <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                              原文段落锚点与个人改写笔记
                            </span>
                            <span className="shrink-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                              随时回链
                            </span>
                          </div>
                          <div className="py-2.5 flex items-baseline justify-between gap-3">
                            <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                              与自由提问共享一套复习队列
                            </span>
                            <span className="shrink-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                              不割裂
                            </span>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                )}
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
                教练怎样发现你的盲点？
              </h2>
              <p className="mt-3 mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                以操作系统课上的「缺页异常」为例，看看一次漏答如何变成下一次复习。你也可以从任意一步切入。
              </p>
            </div>

            <DemoTabs
              scope="workflow"
              label="学习工作台环节"
              items={LEARNING_STEPS}
              selected={activeStep}
              onSelect={setActiveStep}
              className="section-tabs mt-8 grid grid-cols-2 sm:inline-flex bg-[var(--surface-subtle)]"
            />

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

        {/* Section 3: Interactive Visuals (Full 3-View Flashlight Lab as Primary Tab) */}
        <div className="section-band border-t" style={{ borderColor: "var(--border)" }}>
          <Reveal>
            <InteractiveVisualsSection />
          </Reveal>
        </div>

        {/* Section 4: Editorial Visual Principle Cards (Flow Porcelain Still-Life Trio) */}
        <section
          className="border-t"
          style={{ borderColor: "var(--border)" }}
        >
          <Reveal className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-24">
            <div className="max-w-[660px]">
              <h2
                className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
                style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
              >
                安静、克制，留在你自己的电脑上
              </h2>
              <p className="mt-3 mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                把注意力还给思考本身，不被账号墙、红点和割裂的上下文打断。
              </p>
            </div>

            <div className="mt-10 grid grid-cols-1 md:grid-cols-3 gap-6">
              {PRODUCT_FACTS.map((item) => (
                <article
                  key={item.title}
                  className="editorial-card rounded-[16px] border overflow-hidden flex flex-col"
                  style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
                >
                  <div
                    className="aspect-[16/10] overflow-hidden border-b"
                    style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
                  >
                    <img
                      src={item.image}
                      alt={item.alt}
                      loading="lazy"
                      className="editorial-card-img w-full h-full object-cover block"
                    />
                  </div>
                  <div className="p-5 sm:p-6 flex-1 flex flex-col gap-2.5">
                    <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                      {item.title}
                    </h3>
                    <p className="m-0 text-[15px] leading-[1.65]" style={{ color: "var(--ink-secondary)" }}>
                      {item.detail}
                    </p>
                  </div>
                </article>
              ))}
            </div>
          </Reveal>
        </section>

        {/* Section 5: Comparison Table (1px Architectural Grid) */}
        <section
          id="difference"
          className="section-band border-t section-anchor"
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

        {/* Section 6: FAQ Static Architectural Grid (zero bounce, immediate scan) */}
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
          id="beta"
          className="section-band section-anchor border-t text-center"
          style={{ borderColor: "var(--border)" }}
        >
          <Reveal className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-22">
            <div className="mx-auto max-w-[560px]">
              <h2
                className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
                style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
              >
                体验知返 Windows 早期版
              </h2>
              <p className="mx-auto mt-3 mb-7 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                新版正在内测。公开的 v0.1-alpha 为 Windows 64 位便携版，功能与本页演示可能不同。
              </p>
              <a
                href={`${FEEDBACK_URL}/releases/tag/v0.1-alpha`}
                target="_blank"
                rel="noreferrer"
                className="cta-primary inline-flex items-center gap-1.5 min-h-[44px] px-6 rounded-[12px] text-[16px] font-semibold"
              >
                <span>查看 Windows 早期版</span>
                <ArrowUpRight className="w-4 h-4" />
              </a>
              <a
                className="block mx-auto mt-4 w-fit py-2 text-[var(--primary)] hover:underline"
                href={`${FEEDBACK_URL}/issues`}
                target="_blank"
                rel="noreferrer"
              >
                在 GitHub 反馈问题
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
            <a href="#visuals" className="hover:underline">
              难点图解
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
