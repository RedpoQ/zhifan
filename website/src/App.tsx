import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowRight, ArrowUpRight, Check, Copy, CornerDownLeft, Download, FileText } from "lucide-react";
import { DemoTabPanel, DemoTabs } from "./components/DemoTabs";
import { BrandMark } from "./components/BrandMark";
import { InteractiveVisualsSection } from "./components/InteractiveVisualsSection";
import { WorkflowVisual, type StepKey } from "./components/WorkflowVisuals";

const FEEDBACK_URL = "https://github.com/RedpoQ/zhifan-feedback";
const NAV_SECTIONS = ["workflow", "visuals", "difference", "faq"] as const;
const ALL_TRACKED_SECTIONS = ["workflow", "visuals", "difference", "principles", "faq", "beta"] as const;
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

    const checkNow = () => {
      const rect = el.getBoundingClientRect();
      if (rect.top <= window.innerHeight + 80) {
        setVisible(true);
        return true;
      }
      return false;
    };

    if (checkNow()) return;

    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting || checkNow()) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { threshold: 0.01 },
    );
    observer.observe(el);

    const onCheck = () => {
      if (checkNow()) {
        observer.disconnect();
      }
    };
    window.addEventListener("hashchange", onCheck);
    window.addEventListener("scroll", onCheck, { passive: true });
    const timer = window.setTimeout(onCheck, 180);

    return () => {
      observer.disconnect();
      window.removeEventListener("hashchange", onCheck);
      window.removeEventListener("scroll", onCheck);
      window.clearTimeout(timer);
    };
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
  nextLabel: string;
  nextStep?: StepKey;
}

const LEARNING_STEPS: StepItem[] = [
  {
    key: "organize",
    label: "组织资料",
    heading: "导入后直接阅读，需要时再整理成学习单元",
    summary:
      "导入 PDF、Word、Markdown 或 PPT 就能阅读。按章节整理后，可以看到先学什么、哪些内容需要补习。",
    boundary: "资料在本机解析，随时回到教材原文",
    nextLabel: "看「03 缺页异常处理」如何拆解",
    nextStep: "understand",
  },
  {
    key: "understand",
    label: "拆解理解",
    heading: "把难懂的机制画成图，与原文和笔记并排对照",
    summary:
      "顺着图看一遍缺页处理流程，再用自己的话记下为什么要重新执行那条指令。",
    boundary: "原文和笔记保存在本机，生成图解需要模型",
    nextLabel: "合上原文，看教练如何定位盲点",
    nextStep: "train",
  },
  {
    key: "train",
    label: "主动训练",
    heading: "合上资料试答，让教练帮你定位卡点",
    summary:
      "你记得要换掉一个页面，却漏了一个关键判断。教练指出漏掉的条件，再换个问法让你试一次。",
    boundary: "出题和点评需要配置 AI 模型",
    nextLabel: "看这次漏答如何排进复习队列",
    nextStep: "review",
  },
  {
    key: "review",
    label: "间隔复习",
    heading: "看得见的掌握进度与间隔复查时间轴",
    summary:
      "越容易忘的内容，越早安排复习。下次打开知返，先花几分钟看看上次漏掉的条件还能不能想起来。",
    boundary: "复习时间在本机安排",
    nextLabel: "动手试一张难点图解",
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
    title: "无账号、默认留在你的电脑上",
    detail:
      "不用注册账号，教材、笔记与学习记录默认存在本机；你决定何时接入哪一家模型服务。",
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
    q: "要收费吗？没有 API Key 能不能先跑起来？",
    a: "早期体验版免注册下载，软件本身不设付费墙。不配置模型时，资料导入、阅读、笔记、历史与已有内容的复习排期都在本地运行；需要教练讲解、出题或点评时，可填常用 OpenAI 兼容 API Key 或接入本机免 Key 服务（如 Ollama / LM Studio），无可用模型时会明确提示，绝不伪造结果。",
  },
  {
    q: "便携版会污染电脑吗？需要自己配环境吗？",
    a: "不会。公开的是免安装 Windows 64 位便携包（.zip），解压双击即可运行，不需要单独装 Python 或 Node；不想用时直接删掉文件夹即可清理。",
  },
  {
    q: "没有教材也能直接开始吗？",
    a: "新版工作台支持「直接提问」和「带资料陪学」两条入口共用同一空间；公开可下载的早期版 v0.1-alpha 侧重单份文本资料的主动回忆与弱点队列，可以先用页面底部提供的 1 页测试样例 5 分钟体验。",
  },
  {
    q: "我的学习资料和笔记保存在哪里？",
    a: "默认保存在你自己的电脑本地，不建账号也不强制上传云端；调用云端模型时只发送当前教学所需上下文，你也可以接入自己信任的网关或本机模型。",
  },
  {
    q: "知返最适合什么样的人？",
    a: "适合考研、专业课备考的大学生，以及平时从具体问题出发、或需要啃下教材与技术文档的长期自学者。",
  },
  {
    q: "目前支持 macOS 吗？什么时候能体验新版？",
    a: "目前仅发布 Windows 64 位便携版 v0.1-alpha，macOS 尚未验证。新版仍在内测，可以在 GitHub 反馈仓库点 Watch 关注发版，或留一句你最常学的科目。",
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
  const [highlightFromTrain, setHighlightFromTrain] = useState(false);
  const [copiedLink, setCopiedLink] = useState(false);

  const jumpToWorkflow = (step: StepKey, fromTrain = false) => {
    setActiveStep(step);
    setHighlightFromTrain(fromTrain);
    document.getElementById("workflow")?.scrollIntoView({ behavior: "smooth" });
  };

  const handleStepSelect = (step: StepKey, fromTrain = false) => {
    setActiveStep(step);
    setHighlightFromTrain(fromTrain && step === "review");
  };

  const handleCopyUrl = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href.split("#")[0]);
      setCopiedLink(true);
      window.setTimeout(() => setCopiedLink(false), 2600);
    } catch {
      setCopiedLink(false);
    }
  };

  useEffect(() => {
    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const isDesktop = window.matchMedia("(min-width: 640px)").matches;
    setAllowAmbientVideo(!prefersReduced && isDesktop);

    if (window.location.hash.length > 1) {
      const targetId = decodeURIComponent(window.location.hash.slice(1));
      window.requestAnimationFrame(() => {
        document.getElementById(targetId)?.scrollIntoView({ behavior: "auto" });
      });
    }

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
    const elements = ALL_TRACKED_SECTIONS.map((id) => document.getElementById(id)).filter(
      (el): el is HTMLElement => el !== null,
    );
    if (elements.length === 0) return;

    const navSet = new Set<string>(NAV_SECTIONS);
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible.length > 0) {
          const id = visible[0].target.id;
          setActiveNav(navSet.has(id) ? (id as NavSectionId) : null);
        } else if (window.scrollY < 260) {
          setActiveNav(null);
        }
      },
      { rootMargin: "-22% 0px -55% 0px", threshold: 0.04 },
    );

    elements.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, []);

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
          className={`relative mx-auto max-w-[1040px] flex items-center justify-between gap-4 px-4 sm:px-5 py-2 rounded-full transition-[background-color,box-shadow,border-color] duration-200 ${
            scrolled ? "liquid-glass" : "border border-transparent"
          }`}
        >
          <a href="#top" className="inline-flex items-center gap-2.5 min-h-[44px] whitespace-nowrap">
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
                fontSize: "clamp(2.15rem, 4.5vw, 3.6rem)",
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
            <p className="mx-auto mt-3.5 mb-0 text-[13px] heading-balance" style={{ color: "var(--ink-muted)" }}>
              Windows 64 位免安装便携包 · 无需注册 · 阅读、笔记与复习本机可用，教练与出题需自配模型
            </p>
          </div>

          {/* Atmospheric Flowing Light Canvas + Floating Interactive TodayDesk Window */}
          <div
            className="intro-stage mt-8 sm:mt-11 relative rounded-[24px] overflow-hidden border p-3 sm:p-10 md:p-14"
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
                width={1280}
                height={720}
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
              {/* Window Top Bar — never clips "今日学习台" on narrow 320px screens */}
              <div
                className="flex flex-wrap items-center justify-between gap-2.5 px-4 sm:px-5 py-2.5 border-b text-[14px]"
                style={{ borderColor: "var(--border)", backgroundColor: "var(--surface)" }}
              >
                <div className="flex items-center gap-3 shrink-0">
                  <span className="hidden sm:inline-flex items-center gap-1.5" aria-hidden="true">
                    <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: "var(--border-strong)" }} />
                    <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: "var(--border-strong)" }} />
                    <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: "var(--border-strong)" }} />
                  </span>
                  <span className="inline-flex items-center gap-2 whitespace-nowrap">
                    <BrandMark className="w-4 h-4 shrink-0" />
                    <span className="font-semibold" style={{ color: "var(--ink)" }}>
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

              {/* Window Body: Swappable Entry Card + Shared Persistent Workbench Below */}
              <div className="p-4 sm:p-7 flex flex-col gap-5">
                <div className="min-h-[124px]">
                  <DemoTabPanel scope="hero-entry" tab="question" active={entryMode === "question"}>
                    <div
                      className="panel-enter rounded-[12px] border p-4 sm:p-5 flex flex-col gap-3.5"
                      style={{
                        backgroundColor: "var(--surface-subtle)",
                        borderColor: "var(--border)",
                      }}
                    >
                      <p className="m-0 text-[15px] sm:text-[16px]" style={{ color: "var(--ink)" }}>
                        为什么缺页异常返回后，必须重新执行触发异常的那条指令？
                      </p>
                      <div
                        className="flex items-center justify-between gap-3 pt-3 border-t text-[13px] sm:text-[14px]"
                        style={{ borderColor: "var(--border)" }}
                      >
                        <span style={{ color: "var(--ink-muted)" }}>
                          <span className="sm:hidden">问一个问题，或拖入资料</span>
                          <span className="hidden sm:inline">直接问一个问题，或拖入 PDF / Markdown 资料</span>
                        </span>
                        <button
                          type="button"
                          onClick={() => jumpToWorkflow("understand")}
                          className="inline-flex items-center gap-1.5 min-h-[34px] px-3 py-1 rounded-[8px] border text-[13px] font-semibold shrink-0 cursor-pointer transition-colors hover:border-[var(--primary)]"
                          style={{
                            backgroundColor: "var(--surface)",
                            borderColor: "var(--border-strong)",
                            color: "var(--primary)",
                          }}
                        >
                          <span>看教练怎么拆</span>
                          <CornerDownLeft className="w-3.5 h-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                  </DemoTabPanel>

                  <DemoTabPanel scope="hero-entry" tab="material" active={entryMode === "material"}>
                    <div
                      className="panel-enter rounded-[12px] border p-4 sm:p-5 flex flex-col gap-3.5"
                      style={{
                        backgroundColor: "var(--surface-subtle)",
                        borderColor: "var(--border)",
                      }}
                    >
                      <div className="flex items-center justify-between gap-3">
                        <div className="inline-flex items-center gap-2.5 min-w-0">
                          <FileText className="w-5 h-5 shrink-0" style={{ color: "var(--primary)" }} aria-hidden="true" />
                          <span className="text-[15px] sm:text-[16px] font-medium truncate" style={{ color: "var(--ink)" }}>
                            深入理解计算机系统 · 第 9 章 虚拟内存.pdf
                          </span>
                        </div>
                        <span className="shrink-0 text-[13px] font-medium" style={{ color: "var(--verified)" }}>
                          本地就绪
                        </span>
                      </div>
                      <div
                        className="flex items-center justify-between gap-3 pt-3 border-t text-[13px] sm:text-[14px]"
                        style={{ borderColor: "var(--border)" }}
                      >
                        <span style={{ color: "var(--ink-muted)" }}>
                          <span className="sm:hidden">直接阅读，按需整理单元</span>
                          <span className="hidden sm:inline">导入后直接阅读原文，需要时再按章节整理学习单元</span>
                        </span>
                        <button
                          type="button"
                          onClick={() => jumpToWorkflow("organize")}
                          className="inline-flex items-center gap-1.5 min-h-[34px] px-3 py-1 rounded-[8px] border text-[13px] font-semibold shrink-0 cursor-pointer transition-colors hover:border-[var(--primary)]"
                          style={{
                            backgroundColor: "var(--surface)",
                            borderColor: "var(--border-strong)",
                            color: "var(--primary)",
                          }}
                        >
                          <span>看章节脉络</span>
                          <CornerDownLeft className="w-3.5 h-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                  </DemoTabPanel>
                </div>

                {/* Shared workbench convergence cue + persistent lists (zero height shift) */}
                <div
                  className="flex items-center justify-between gap-2 text-[12px] px-1"
                  style={{ color: "var(--ink-muted)" }}
                >
                  <span>两条入口共用同一份工作台 · 虚拟内存专题</span>
                  <span className="hidden sm:inline">点下方任一项查看对应环节</span>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-5">
                  <div>
                    <div className="text-[13px] font-semibold mb-2 px-2" style={{ color: "var(--ink-muted)" }}>
                      今日 3 分钟复查
                    </div>
                    <div className="border-t" style={{ borderColor: "var(--border)" }}>
                      <button
                        type="button"
                        onClick={() => jumpToWorkflow("train")}
                        className="hero-row-btn relative py-2.5 px-2.5 flex items-center justify-between gap-3"
                        style={{ borderBottom: "1px solid var(--border)" }}
                      >
                        {entryMode === "question" && (
                          <span
                            aria-hidden="true"
                            className="absolute left-0 top-2 bottom-2 w-[2px] rounded-full"
                            style={{ backgroundColor: "var(--primary)" }}
                          />
                        )}
                        <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                          缺页异常与脏页写回条件
                        </span>
                        <span className="shrink-0 inline-flex items-center gap-1 text-[13px] font-medium" style={{ color: "var(--accent)" }}>
                          <span>待回忆</span>
                          <ArrowRight className="hero-row-arrow w-3.5 h-3.5" aria-hidden="true" />
                        </span>
                      </button>
                      <button
                        type="button"
                        onClick={() => jumpToWorkflow("review")}
                        className="hero-row-btn relative py-2.5 px-2.5 flex items-center justify-between gap-3"
                      >
                        <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                          多级页表的内存压缩原理
                        </span>
                        <span className="shrink-0 inline-flex items-center gap-1 text-[13px] font-medium" style={{ color: "var(--verified)" }}>
                          <span>已验证</span>
                          <ArrowRight className="hero-row-arrow w-3.5 h-3.5" aria-hidden="true" />
                        </span>
                      </button>
                    </div>
                  </div>

                  <div>
                    <div className="text-[13px] font-semibold mb-2 px-2" style={{ color: "var(--ink-muted)" }}>
                      接着上次继续
                    </div>
                    <div className="border-t" style={{ borderColor: "var(--border)" }}>
                      <button
                        type="button"
                        onClick={() => jumpToWorkflow(entryMode === "material" ? "organize" : "understand")}
                        className="hero-row-btn relative py-2.5 px-2.5 flex items-center justify-between gap-3"
                        style={{ borderBottom: "1px solid var(--border)" }}
                      >
                        {entryMode === "material" && (
                          <span
                            aria-hidden="true"
                            className="absolute left-0 top-2 bottom-2 w-[2px] rounded-full"
                            style={{ backgroundColor: "var(--primary)" }}
                          />
                        )}
                        <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                          操作系统 · 虚拟内存第 3 节
                        </span>
                        <span className="shrink-0 inline-flex items-center gap-1 text-[13px]" style={{ color: "var(--ink-muted)" }}>
                          <span>昨天</span>
                          <ArrowRight className="hero-row-arrow w-3.5 h-3.5" aria-hidden="true" />
                        </span>
                      </button>
                      <button
                        type="button"
                        onClick={() => jumpToWorkflow("understand")}
                        className="hero-row-btn relative py-2.5 px-2.5 flex items-center justify-between gap-3"
                      >
                        <span className="truncate text-[14px]" style={{ color: "var(--ink)" }}>
                          实践与认识的辩证关系笔记
                        </span>
                        <span className="shrink-0 inline-flex items-center gap-1 text-[13px]" style={{ color: "var(--ink-muted)" }}>
                          <span>3 天前</span>
                          <ArrowRight className="hero-row-arrow w-3.5 h-3.5" aria-hidden="true" />
                        </span>
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Section 2: Learning Moments (Focused Single-Moment View + Causal Relay) */}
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
              onSelect={(next) => handleStepSelect(next, false)}
              className="section-tabs mt-8 grid grid-cols-2 sm:inline-flex bg-[var(--surface-subtle)]"
            />

            <div className="mt-8">
              {LEARNING_STEPS.map((step) => (
                <DemoTabPanel key={step.key} scope="workflow" tab={step.key} active={step.key === activeStep}>
                  <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-12 items-center">
                    <div className="panel-enter lg:col-span-5 flex flex-col gap-4">
                      <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                        {step.heading}
                      </h3>
                      <p className="m-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                        {step.summary}
                      </p>
                      <div
                        className="pt-3 border-t text-[14px] font-medium"
                        style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}
                      >
                        {step.boundary}
                      </div>
                      <div>
                        {step.nextStep ? (
                          <button
                            type="button"
                            onClick={() => handleStepSelect(step.nextStep!, step.key === "train")}
                            className="inline-flex items-center gap-1.5 min-h-[40px] text-[14px] font-semibold cursor-pointer hover:underline bg-transparent border-0 p-0"
                            style={{ color: "var(--primary)" }}
                          >
                            <span>{step.nextLabel}</span>
                            <ArrowRight className="w-4 h-4" aria-hidden="true" />
                          </button>
                        ) : (
                          <a
                            href="#visuals"
                            className="inline-flex items-center gap-1.5 min-h-[40px] text-[14px] font-semibold hover:underline"
                            style={{ color: "var(--primary)" }}
                          >
                            <span>{step.nextLabel}</span>
                            <ArrowDown className="w-4 h-4" aria-hidden="true" />
                          </a>
                        )}
                      </div>
                    </div>

                    <div
                      className="lg:col-span-7 min-h-[416px] rounded-[16px] border p-5 sm:p-7 flex flex-col justify-center"
                      style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
                      aria-live="polite"
                    >
                      <div className="panel-enter">
                        <WorkflowVisual
                          step={step.key}
                          onStepChange={handleStepSelect}
                          highlightFromTrain={highlightFromTrain}
                        />
                      </div>
                    </div>
                  </div>
                </DemoTabPanel>
              ))}
            </div>
          </Reveal>
        </section>

        {/* Section 3: Interactive Visuals (Full 3-View Flashlight Lab as Primary Tab) */}
        <div className="section-band border-t" style={{ borderColor: "var(--border)" }}>
          <Reveal>
            <InteractiveVisualsSection />
          </Reveal>
        </div>

        {/* Section 4: Comparison Table (immediately follows visuals while curiosity is high) */}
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
                <span className="col-span-5" style={{ color: "var(--primary)" }}>
                  知返的做法
                </span>
              </div>
              <ul className="m-0 p-0 list-none divide-y" style={{ borderColor: "var(--border)" }}>
                {COMPARISON_ROWS.map((row) => (
                  <li key={row.way} className="grid grid-cols-1 md:grid-cols-12 gap-3 md:gap-6 px-5 sm:px-6 py-5 items-baseline">
                    <div className="md:col-span-3 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                      {row.way}
                    </div>
                    <div className="md:col-span-4 text-[15px] sm:text-[16px]" style={{ color: "var(--ink-muted)" }}>
                      <span className="block md:hidden text-[12px] font-semibold mb-0.5" style={{ color: "var(--ink-muted)" }}>
                        容易卡在
                      </span>
                      {row.problem}
                    </div>
                    <div
                      className="md:col-span-5 text-[15px] sm:text-[16px] md:pl-4 md:border-l-2"
                      style={{ color: "var(--ink)", borderColor: "var(--primary)" }}
                    >
                      <span className="block md:hidden text-[12px] font-semibold mb-0.5" style={{ color: "var(--primary)" }}>
                        知返的做法
                      </span>
                      {row.zhifan}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          </Reveal>
        </section>

        {/* Section 5: Editorial Visual Principle Cards (Flow Porcelain Still-Life Trio on subtle band) */}
        <section
          id="principles"
          className="section-band border-t"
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
                    className="editorial-card-media aspect-[16/10] overflow-hidden border-b"
                    style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
                  >
                    <img
                      src={item.image}
                      alt={item.alt}
                      width={960}
                      height={536}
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

        {/* Section 6: FAQ Static Architectural Grid (2x3, zero bounce, directly answers adoption doubts) */}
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
                关于收费、API Key、免安装清理与平台支持的直接回答。
              </p>
            </div>

            <div className="mt-10 grid grid-cols-1 md:grid-cols-2 gap-x-12 gap-y-9">
              {FAQ_ITEMS.map((item) => (
                <div key={item.q} className="pt-5 border-t" style={{ borderColor: "var(--border)" }}>
                  <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                    {item.q}
                  </h3>
                  <p className="mt-2.5 mb-0 text-[15px] sm:text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                    {item.a}
                  </p>
                </div>
              ))}
            </div>
          </Reveal>
        </section>

        {/* Closing: Honest Version Scope + 5-Minute Starter Guide + Cross-Device Copy */}
        <section
          id="beta"
          className="section-band section-anchor border-t"
          style={{ borderColor: "var(--border)" }}
        >
          <Reveal className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-24">
            <div className="max-w-[660px]">
              <h2
                className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
                style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
              >
                在电脑上试跑知返（Windows 早期版）
              </h2>
              <p className="mt-3 mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                先把版本边界说清楚，避免下载后有落差；5 分钟就能不填 Key 跑通第一次闭卷回忆。
              </p>
            </div>

            {/* Honest version boundary comparison */}
            <div className="mt-8 grid grid-cols-1 md:grid-cols-2 gap-5">
              <div
                className="rounded-[14px] border p-5 sm:p-6"
                style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
              >
                <div className="flex items-center justify-between gap-2">
                  <h3 className="m-0 text-[15px] font-semibold" style={{ color: "var(--ink)" }}>
                    现在可下载体验：v0.1-alpha 便携版
                  </h3>
                  <span className="text-[12px] font-semibold px-2 py-0.5 rounded-full" style={{ backgroundColor: "var(--surface-subtle)", color: "var(--verified)" }}>
                    当前公开
                  </span>
                </div>
                <p className="mt-2.5 mb-0 text-[14px] leading-[1.65]" style={{ color: "var(--ink-secondary)" }}>
                  导入单份文本型 PDF / Markdown / PPTX → 拆分学习单元与地图 → 合上原文主动回忆并回看原文锚点 → 弱点队列；配置 OpenAI 兼容模型后可体验 AI 出题。
                </p>
              </div>

              <div
                className="rounded-[14px] border p-5 sm:p-6"
                style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
              >
                <div className="flex items-center justify-between gap-2">
                  <h3 className="m-0 text-[15px] font-semibold" style={{ color: "var(--ink)" }}>
                    正在内测的新版（本页演示方向）
                  </h3>
                  <span className="text-[12px] font-semibold px-2 py-0.5 rounded-full" style={{ backgroundColor: "var(--surface-subtle)", color: "var(--primary)" }}>
                    打磨中
                  </span>
                </div>
                <p className="mt-2.5 mb-0 text-[14px] leading-[1.65]" style={{ color: "var(--ink-secondary)" }}>
                  直接提问 + 资料陪学双入口今日学习台、统一学习教练多轮对话、按需生成的互动难点图解、独立笔记与 FSRS 到期复习排期。
                </p>
              </div>
            </div>

            {/* 5-minute quickstart steps */}
            <div
              className="mt-5 rounded-[14px] border p-5 sm:p-6"
              style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
            >
              <div className="text-[14px] font-semibold mb-4" style={{ color: "var(--ink)" }}>
                5 分钟跑通第一次学习
              </div>
              <ol className="m-0 p-0 list-none grid grid-cols-1 md:grid-cols-3 gap-5 text-[14px]">
                <li className="flex flex-col gap-1">
                  <span className="font-semibold" style={{ color: "var(--primary)" }}>
                    1. 解压即开
                  </span>
                  <span style={{ color: "var(--ink-secondary)" }}>
                    进入 GitHub Release 页底部 <code className="text-[13px]">Assets</code>，下载便携版 <code className="text-[13px]">.zip</code> 解压双击运行，无需配环境。
                  </span>
                </li>
                <li className="flex flex-col gap-1">
                  <span className="font-semibold" style={{ color: "var(--primary)" }}>
                    2. 用 1 份短文本试闭环
                  </span>
                  <span style={{ color: "var(--ink-secondary)" }}>
                    先导一份 3–10 页文本型 PDF 或 Markdown（避开扫描图 PDF），不填 API Key 就能试完阅读与回忆。{" "}
                    <a
                      href="./active-recall-mini.md"
                      download="zhifan-starter-sample.md"
                      className="inline-flex items-center gap-1 font-medium hover:underline"
                      style={{ color: "var(--primary)" }}
                    >
                      <Download className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>下载 1 页测试样例 (.md)</span>
                    </a>
                  </span>
                </li>
                <li className="flex flex-col gap-1">
                  <span className="font-semibold" style={{ color: "var(--primary)" }}>
                    3. 按需接上模型
                  </span>
                  <span style={{ color: "var(--ink-secondary)" }}>
                    想试 AI 出题时，在设置中填入 OpenAI 兼容 API Key 或连接本机 Ollama 测通即可。
                  </span>
                </li>
              </ol>

              {/* Primary + Cross-device Actions */}
              <div className="mt-6 pt-5 border-t flex flex-wrap items-center gap-3.5" style={{ borderColor: "var(--border)" }}>
                <a
                  href={`${FEEDBACK_URL}/releases/tag/v0.1-alpha`}
                  target="_blank"
                  rel="noreferrer"
                  className="cta-primary inline-flex items-center gap-1.5 min-h-[44px] px-5 rounded-[12px] text-[15px] font-semibold"
                >
                  <span>前往 GitHub 下载 Windows 便携版 (v0.1-alpha)</span>
                  <ArrowUpRight className="w-4 h-4 shrink-0" />
                </a>

                <button
                  type="button"
                  onClick={handleCopyUrl}
                  className="inline-flex items-center gap-1.5 min-h-[44px] px-4 rounded-[12px] border text-[14px] font-medium cursor-pointer transition-colors hover:border-[var(--primary)]"
                  style={{
                    backgroundColor: "var(--surface-subtle)",
                    borderColor: "var(--border-strong)",
                    color: copiedLink ? "var(--verified)" : "var(--ink)",
                  }}
                >
                  {copiedLink ? (
                    <>
                      <Check className="w-4 h-4" aria-hidden="true" />
                      <span>已复制链接，回电脑打开即可</span>
                    </>
                  ) : (
                    <>
                      <Copy className="w-4 h-4" aria-hidden="true" />
                      <span>复制网址发到电脑</span>
                    </>
                  )}
                </button>
              </div>

              <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-1 text-[14px]">
                <a
                  href={`${FEEDBACK_URL}/issues`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 py-1.5 font-medium hover:underline"
                  style={{ color: "var(--primary)" }}
                >
                  <span>试用报错、或想留一句你在啃什么科目？去反馈仓留言</span>
                  <ArrowUpRight className="w-3.5 h-3.5" aria-hidden="true" />
                </a>
                <a
                  href={FEEDBACK_URL}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 py-1.5 hover:underline"
                  style={{ color: "var(--ink-secondary)" }}
                >
                  <span>关注新版与 macOS 进展</span>
                  <ArrowUpRight className="w-3.5 h-3.5" aria-hidden="true" />
                </a>
              </div>
            </div>
          </Reveal>
        </section>
      </main>

      <footer className="border-t" style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}>
        <div className="mx-auto max-w-[1040px] px-5 sm:px-7 py-5 flex items-center justify-between gap-4 flex-wrap text-[14px]">
          <span style={{ color: "var(--ink-muted)" }}>知返 Zhifan · 桌面学习教练工作台</span>
          <div className="flex items-center gap-5 flex-wrap" style={{ color: "var(--ink-secondary)" }}>
            <a href="#workflow" className="inline-flex items-center min-h-[44px] hover:underline">
              如何学习
            </a>
            <a href="#visuals" className="inline-flex items-center min-h-[44px] hover:underline">
              难点图解
            </a>
            <a href="#difference" className="inline-flex items-center min-h-[44px] hover:underline">
              有什么不同
            </a>
            <a href={FEEDBACK_URL} target="_blank" rel="noreferrer" className="inline-flex items-center min-h-[44px] hover:underline">
              公开反馈
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
