import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowRight, ArrowUpRight, Check, Copy, Download, Plus, Upload } from "lucide-react";
import { DemoTabPanel, DemoTabs } from "./components/DemoTabs";
import { BrandMark } from "./components/BrandMark";
import { InteractiveVisualsSection } from "./components/InteractiveVisualsSection";
import { WorkflowVisual, type StepKey } from "./components/WorkflowVisuals";

const FEEDBACK_URL = "https://github.com/RedpoQ/zhifan-feedback";
const NAV_SECTIONS = ["workflow", "visuals", "difference", "faq"] as const;
const ALL_TRACKED_SECTIONS = ["workflow", "visuals", "difference", "principles", "faq", "beta"] as const;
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

    const onHash = () => {
      if (checkNow()) {
        observer.disconnect();
      }
    };
    window.addEventListener("hashchange", onHash);
    const timer = window.setTimeout(onHash, 220);

    return () => {
      observer.disconnect();
      window.removeEventListener("hashchange", onHash);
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
  {
    way: "强制闯关的 AI 辅导课",
    problem: "不管你赶不赶时间都反复追问，剥夺学习节奏决定权。",
    zhifan: "随时让教练直接给答案、分步带做、先自己试或暂不提示，决定权始终在你手里。",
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
    q: "没有教材也能直接开始吗？扫描版 PDF 怎么办？",
    a: "新版工作台支持「直接提问」和「带资料陪学」共用同一空间；公开可下载的早期版 v0.1-alpha 侧重单份文本资料的主动回忆与弱点队列，可以先用页面底部提供的 1 页测试样例 5 分钟体验。如果是扫描图 PDF，建议先用 OCR 转成文本型 PDF 或 Markdown 再导入。",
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

const TODAY_SUGGESTIONS = [
  {
    key: "train",
    title: "继续「缺页异常」变式试答",
    detail: "上次答对了置换，但漏掉了覆写前的修改位判断；合上原文再试。",
    basis: "上次试答漏答关键条件",
    completion: "说清淘汰页选择与脏页写回判断",
    ctaLabel: "继续这项练习",
    targetStep: "train" as StepKey,
  },
  {
    key: "understand",
    title: "回看「缺页如何恢复现场」图解",
    detail: "对照流程图理清为什么调入页面后，必须返回并重新执行触发异常的原指令。",
    basis: "学习线程 · 缺页异常处理第 3 节",
    completion: "能用自己的话复述恢复现场的关键一步",
    ctaLabel: "查看流程图解",
    targetStep: "understand" as StepKey,
  },
] as const;

export default function App() {
  const [scrolled, setScrolled] = useState(false);
  const [scrollProgress, setScrollProgress] = useState(0);
  const [allowAmbientVideo] = useState(() => {
    if (typeof window === "undefined") return false;
    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const isDesktop = window.matchMedia("(min-width: 640px)").matches;
    return !prefersReduced && isDesktop;
  });
  const [activeNav, setActiveNav] = useState<NavSectionId | null>(null);
  const [suggestionIdx, setSuggestionIdx] = useState(0);
  const [activeStep, setActiveStep] = useState<StepKey>("train");
  const [highlightFromTrain, setHighlightFromTrain] = useState(false);
  const [trainRevised, setTrainRevised] = useState(false);
  const [copyState, setCopyState] = useState<"idle" | "ok" | "error">("idle");
  const stageRef = useRef<HTMLDivElement | null>(null);

  const currentSuggestion = TODAY_SUGGESTIONS[suggestionIdx];

  const getScrollBehavior = (): ScrollBehavior =>
    typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches
      ? "auto"
      : "smooth";

  const jumpToWorkflow = (step: StepKey, fromTrain = false) => {
    setActiveStep(step);
    setHighlightFromTrain(fromTrain);
    document.getElementById("workflow")?.scrollIntoView({ behavior: getScrollBehavior() });
  };

  const handleStepSelect = (step: StepKey, fromTrain = false) => {
    setActiveStep(step);
    setHighlightFromTrain(fromTrain && step === "review");
  };

  const handleCopyUrl = async () => {
    const cleanUrl = window.location.href.split("#")[0];
    try {
      await navigator.clipboard.writeText(cleanUrl);
      setCopyState("ok");
      window.setTimeout(() => setCopyState("idle"), 2800);
    } catch {
      setCopyState("error");
    }
  };

  useEffect(() => {
    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    if (window.location.hash.length > 1) {
      const targetId = decodeURIComponent(window.location.hash.slice(1));
      window.requestAnimationFrame(() => {
        document.getElementById(targetId)?.scrollIntoView({ behavior: "auto" });
      });
    }

    let rafId = 0;
    const updateScroll = () => {
      rafId = 0;
      const y = window.scrollY;
      setScrolled(y > 18);
      if (y < 220) {
        setActiveNav(null);
      }
      const maxScroll = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
      setScrollProgress(Math.min(1, Math.max(0, y / maxScroll)));
      if (!prefersReduced && stageRef.current) {
        const p = Math.min(1, y / 420);
        stageRef.current.style.setProperty("--hero-bg-y", `${(p * 14).toFixed(1)}px`);
        stageRef.current.style.setProperty("--hero-window-y", `${(-p * 6).toFixed(1)}px`);
      }
    };

    const onScroll = () => {
      if (rafId) return;
      rafId = window.requestAnimationFrame(updateScroll);
    };

    updateScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      if (rafId) window.cancelAnimationFrame(rafId);
    };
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
      <a href="#main-content" className="skip-link">
        跳到正文
      </a>
      <header className="sticky top-0 z-40 px-region sm:px-group pt-stack pb-inline">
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
          className={`relative mx-auto max-w-[1040px] flex items-center justify-between gap-region px-region sm:px-group py-inline rounded-full transition-[background-color,box-shadow,border-color] duration-200 ${
            scrolled ? "liquid-glass" : "border border-transparent"
          }`}
        >
          <a href="#top" className="inline-flex items-center gap-inline min-h-[44px] whitespace-nowrap">
            <BrandMark className="w-7 h-7 shrink-0" />
            <span className="text-[19px] font-bold tracking-[-0.02em]" style={{ color: "var(--ink)" }}>
              知返
            </span>
            <span className="text-[14px] font-medium" style={{ color: "var(--ink-muted)" }}>
              Zhifan
            </span>
          </a>

          <nav className="hidden md:flex items-center gap-group text-[14px] font-medium" aria-label="主导航">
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
            className="cta-primary inline-flex items-center gap-tight min-h-[44px] px-region rounded-full text-[14px] font-semibold whitespace-nowrap"
          >
            <span>体验与反馈</span>
            <ArrowDown className="w-4 h-4" />
          </a>
        </div>
      </header>

      <main id="main-content" className="flex-1">
        {/* Hero */}
        <section className="intro mx-auto max-w-[1040px] px-region sm:px-group pt-section sm:pt-band pb-band sm:pb-band-lg">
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
              className="mx-auto mt-region mb-0 px-inline max-w-[44em] text-[16px] heading-balance"
              style={{ color: "var(--ink-secondary)" }}
            >
              直接问一个问题，或放进一份资料，都在同一个工作台里。<br className="hidden sm:inline" />
              先理清现在该学什么、卡在哪里，随时可让教练直接给答案或陪你一步步想明白。
            </p>
            <div className="mt-group flex flex-wrap justify-center items-center gap-x-group gap-y-inline">
              <a
                href="#beta"
                className="cta-primary inline-flex items-center gap-inline min-h-[44px] px-group rounded-[12px] font-semibold"
              >
                体验 Windows 早期版 <ArrowDown size={16} aria-hidden />
              </a>
              <a
                href="#visuals"
                className="inline-flex items-center gap-tight min-h-[44px] font-medium text-[var(--primary)] hover:underline"
              >
                动手试一张难点图解 <ArrowDown size={15} aria-hidden />
              </a>
            </div>
            <p className="mx-auto mt-stack mb-0 max-w-[54ch] text-[13px] heading-balance" style={{ color: "var(--ink-muted)" }}>
              公开体验版为 v0.1-alpha 便携包（新版工作台内测打磨中）· 阅读与笔记无需模型；教练与出题支持自配 Key 或免 Key 本地模型（Ollama / LM Studio）
            </p>
          </div>

          {/* Atmospheric Flowing Light Canvas + Floating Today Desk Mockup aligned to TodayDeskPage.tsx */}
          <div
            ref={stageRef}
            className="intro-stage mt-section relative rounded-[24px] overflow-hidden border p-stack sm:p-section md:p-band"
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
              />
            )}
            <div aria-hidden="true" className="hero-scrim absolute inset-0 pointer-events-none" />

            <div
              className="hero-window relative z-10 mx-auto max-w-[780px] rounded-[16px] border overflow-hidden text-left"
              style={{
                backgroundColor: "var(--surface)",
                borderColor: "var(--border)",
              }}
            >
              {/* Platform-neutral slim header aligned to TodayDeskPage title "今天" */}
              <div
                className="flex flex-wrap items-center justify-between gap-inline px-region sm:px-group py-stack border-b text-[14px]"
                style={{ borderColor: "var(--border)", backgroundColor: "var(--surface)" }}
              >
                <span className="inline-flex items-center gap-inline whitespace-nowrap">
                  <BrandMark className="w-4 h-4 shrink-0" />
                  <span className="font-semibold" style={{ color: "var(--ink)" }}>
                    今天
                  </span>
                  <span className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                    · 新版工作台示意
                  </span>
                </span>
                <span className="text-[13px] whitespace-nowrap" style={{ color: "var(--ink-muted)" }}>
                  虚拟内存专题
                </span>
              </div>

              {/* Window Body: Gestalt hierarchy (outer group 24px > inner card region 16px > block stack 12px > inline 8px > tight 4px) */}
              <div className="p-stack sm:p-group flex flex-col gap-region sm:gap-group">
                <div
                  className="rounded-[12px] p-stack sm:p-region flex flex-col gap-stack"
                  style={{ backgroundColor: "var(--surface-subtle)" }}
                >
                  <div className="flex flex-wrap items-center justify-between gap-inline text-[13px]">
                    <span className="font-semibold" style={{ color: "var(--primary)" }}>
                      现在先做
                    </span>
                    <span style={{ color: "var(--ink-muted)" }}>
                      你保有决定权 · 可随时跳过或换个安排
                    </span>
                  </div>
                  <div className="space-y-tight">
                    <div className="text-[17px] font-semibold leading-snug heading-balance" style={{ color: "var(--ink)" }}>
                      {currentSuggestion.title}
                    </div>
                    <p className="m-0 text-[14px] leading-[1.6]" style={{ color: "var(--ink-secondary)" }}>
                      {currentSuggestion.detail}
                    </p>
                  </div>
                  <dl
                    className="m-0 pt-stack border-t grid grid-cols-1 sm:grid-cols-2 gap-x-region gap-y-inline text-[13px]"
                    style={{ borderColor: "var(--border)" }}
                  >
                    <div className="flex gap-inline">
                      <dt className="shrink-0 font-medium" style={{ color: "var(--ink-muted)" }}>依据</dt>
                      <dd className="m-0" style={{ color: "var(--ink-secondary)" }}>{currentSuggestion.basis}</dd>
                    </div>
                    <div className="flex gap-inline">
                      <dt className="shrink-0 font-medium" style={{ color: "var(--ink-muted)" }}>完成标准</dt>
                      <dd className="m-0" style={{ color: "var(--ink)" }}>{currentSuggestion.completion}</dd>
                    </div>
                  </dl>
                  <div className="pt-tight flex flex-wrap items-center gap-inline">
                    <button
                      type="button"
                      onClick={() => jumpToWorkflow(currentSuggestion.targetStep)}
                      className="cta-primary inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] px-region rounded-[10px] text-[14px] font-semibold cursor-pointer border-0"
                    >
                      <span>{currentSuggestion.ctaLabel}</span>
                      <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      onClick={() => setSuggestionIdx((i) => (i + 1) % TODAY_SUGGESTIONS.length)}
                      className="inline-flex items-center min-h-[44px] sm:min-h-[36px] px-stack rounded-[10px] text-[14px] font-medium cursor-pointer bg-transparent border-0 transition-colors hover:bg-[var(--surface)]"
                      style={{ color: "var(--ink-secondary)" }}
                    >
                      换个安排
                    </button>
                  </div>
                </div>

                {/* Unified Quick Start Input matching TodayDeskPage */}
                <div
                  className="flex flex-wrap items-center justify-between gap-inline rounded-[10px] border px-region py-inline text-[14px]"
                  style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
                >
                  <span className="inline-flex items-center gap-inline min-w-0 flex-1" style={{ color: "var(--ink-muted)" }}>
                    <Plus className="w-4 h-4 shrink-0" aria-hidden="true" />
                    <span className="truncate">输入问题按回车开始，或拖入 PDF / Markdown</span>
                  </span>
                  <button
                    type="button"
                    onClick={() => jumpToWorkflow("organize")}
                    className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] px-stack rounded-[8px] text-[13px] font-medium shrink-0 cursor-pointer bg-transparent border-0 transition-colors hover:bg-[var(--surface-subtle)]"
                    style={{ color: "var(--ink-secondary)" }}
                  >
                    <Upload className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>导入资料</span>
                  </button>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-group">
                  <div>
                    <div className="text-[13px] font-semibold mb-inline px-stack" style={{ color: "var(--ink-muted)" }}>
                      今日复习
                    </div>
                    <div className="border-t" style={{ borderColor: "var(--border)" }}>
                      <button
                        type="button"
                        onClick={() => jumpToWorkflow("train")}
                        className="hero-row-btn min-h-[44px] py-stack px-stack flex items-center justify-between gap-inline"
                        style={{ borderBottom: "1px solid var(--border)" }}
                      >
                        <span className="min-w-0 text-[14px]" style={{ color: "var(--ink)" }}>
                          缺页异常与脏页写回
                        </span>
                        <span className="shrink-0 inline-flex items-center gap-tight text-[13px] font-medium" style={{ color: "var(--accent)" }}>
                          <span>到期复查</span>
                          <ArrowRight className="hero-row-arrow w-3.5 h-3.5" aria-hidden="true" />
                        </span>
                      </button>
                      <button
                        type="button"
                        onClick={() => jumpToWorkflow("review")}
                        className="hero-row-btn min-h-[44px] py-stack px-stack flex items-center justify-between gap-inline"
                      >
                        <span className="min-w-0 text-[14px]" style={{ color: "var(--ink)" }}>
                          多级页表的内存压缩原理
                        </span>
                        <span className="shrink-0 inline-flex items-center gap-tight text-[13px] font-medium" style={{ color: "var(--verified)" }}>
                          <span>已有当前观察</span>
                          <ArrowRight className="hero-row-arrow w-3.5 h-3.5" aria-hidden="true" />
                        </span>
                      </button>
                    </div>
                  </div>

                  <div>
                    <div className="text-[13px] font-semibold mb-inline px-stack" style={{ color: "var(--ink-muted)" }}>
                      接着上次
                    </div>
                    <div className="border-t" style={{ borderColor: "var(--border)" }}>
                      <button
                        type="button"
                        onClick={() => jumpToWorkflow("organize")}
                        className="hero-row-btn min-h-[44px] py-stack px-stack flex items-center justify-between gap-inline"
                        style={{ borderBottom: "1px solid var(--border)" }}
                      >
                        <span className="min-w-0 text-[14px]" style={{ color: "var(--ink)" }}>
                          操作系统 · 虚拟内存第 3 节
                        </span>
                        <span className="shrink-0 inline-flex items-center gap-tight text-[13px]" style={{ color: "var(--ink-muted)" }}>
                          <span>昨天</span>
                          <ArrowRight className="hero-row-arrow w-3.5 h-3.5" aria-hidden="true" />
                        </span>
                      </button>
                      <button
                        type="button"
                        onClick={() => jumpToWorkflow("understand")}
                        className="hero-row-btn min-h-[44px] py-stack px-stack flex items-center justify-between gap-inline"
                      >
                        <span className="min-w-0 text-[14px]" style={{ color: "var(--ink)" }}>
                          缺页恢复现场与指令重执行
                        </span>
                        <span className="shrink-0 inline-flex items-center gap-tight text-[13px]" style={{ color: "var(--ink-muted)" }}>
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
          <Reveal className="mx-auto max-w-[1040px] px-region sm:px-group py-band sm:py-band-lg">
            <div className="max-w-[660px]">
              <h2
                className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
                style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
              >
                教练怎样发现你的盲点？
              </h2>
              <p className="mt-stack mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                以操作系统课上的「缺页异常」为例，看看一次漏答如何变成下一次复习。你也可以从任意一步切入。
              </p>
            </div>

            <DemoTabs
              scope="workflow"
              label="学习工作台环节"
              items={LEARNING_STEPS}
              selected={activeStep}
              onSelect={(next) => handleStepSelect(next, false)}
              className="section-tabs mt-section grid grid-cols-2 sm:inline-flex bg-[var(--surface-subtle)]"
            />

            <div className="mt-section">
              {LEARNING_STEPS.map((step) => (
                <DemoTabPanel key={step.key} scope="workflow" tab={step.key} active={step.key === activeStep}>
                  <div className="grid grid-cols-1 lg:grid-cols-12 gap-section items-center">
                    <div className="panel-enter lg:col-span-5 flex flex-col gap-region">
                      <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                        {step.heading}
                      </h3>
                      <p className="m-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                        {step.summary}
                      </p>
                      <div
                        className="pt-stack border-t text-[14px] font-medium"
                        style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}
                      >
                        {step.boundary}
                      </div>
                      <div>
                        {step.nextStep ? (
                          <button
                            type="button"
                            onClick={() => handleStepSelect(step.nextStep!, step.key === "train")}
                            className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] text-[14px] font-semibold cursor-pointer hover:underline bg-transparent border-0 p-0"
                            style={{ color: "var(--primary)" }}
                          >
                            <span>{step.nextLabel}</span>
                            <ArrowRight className="w-4 h-4" aria-hidden="true" />
                          </button>
                        ) : (
                          <a
                            href="#visuals"
                            className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] text-[14px] font-semibold hover:underline"
                            style={{ color: "var(--primary)" }}
                          >
                            <span>{step.nextLabel}</span>
                            <ArrowDown className="w-4 h-4" aria-hidden="true" />
                          </a>
                        )}
                      </div>
                    </div>

                    <div
                      className="lg:col-span-7 min-h-[432px] rounded-[16px] border p-region sm:p-group flex flex-col justify-center"
                      style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
                    >
                      <div className="panel-enter">
                        <WorkflowVisual
                          step={step.key}
                          onStepChange={handleStepSelect}
                          highlightFromTrain={highlightFromTrain}
                          revised={trainRevised}
                          onRevisedChange={setTrainRevised}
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
          <Reveal className="mx-auto max-w-[1040px] px-region sm:px-group py-band sm:py-band-lg">
            <div className="max-w-[660px]">
              <h2
                className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
                style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
              >
                为什么不是又一个聊天框或笔记软件
              </h2>
              <p className="mt-stack mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                记下来和聊过一遍都只是学习的开始，真正拉开差距的是合上资料后还能不能调出来。
              </p>
            </div>

            <div
              className="mt-section rounded-[16px] border overflow-hidden"
              style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
            >
              <div
                className="hidden md:grid grid-cols-12 gap-group px-group py-stack border-b text-[14px] font-semibold"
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
                  <li key={row.way} className="grid grid-cols-1 md:grid-cols-12 gap-stack md:gap-group px-region sm:px-group py-region sm:py-group items-baseline">
                    <div className="md:col-span-3 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                      {row.way}
                    </div>
                    <div className="md:col-span-4 text-[15px] sm:text-[16px]" style={{ color: "var(--ink-muted)" }}>
                      <span className="block md:hidden text-[13px] font-semibold mb-tight" style={{ color: "var(--ink-muted)" }}>
                        容易卡在
                      </span>
                      {row.problem}
                    </div>
                    <div
                      className="md:col-span-5 text-[15px] sm:text-[16px] md:pl-region md:border-l-2"
                      style={{ color: "var(--ink)", borderColor: "var(--primary)" }}
                    >
                      <span className="block md:hidden text-[13px] font-semibold mb-tight" style={{ color: "var(--primary)" }}>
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
          <Reveal className="mx-auto max-w-[1040px] px-region sm:px-group py-band sm:py-band-lg">
            <div className="max-w-[660px]">
              <h2
                className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
                style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
              >
                安静、克制，留在你自己的电脑上
              </h2>
              <p className="mt-stack mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                把注意力还给思考本身，不被账号墙、红点和割裂的上下文打断。
              </p>
            </div>

            {/* Borderless editorial trio directly on band surface (conforms to DESIGN.md §5) */}
            <div className="mt-section grid grid-cols-1 md:grid-cols-3 gap-section">
              {PRODUCT_FACTS.map((item) => (
                <div key={item.title} className="editorial-card flex flex-col gap-region">
                  <div
                    className="editorial-card-media aspect-[16/10] rounded-[14px] overflow-hidden"
                    style={{ backgroundColor: "var(--surface-subtle)" }}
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
                  <div className="flex flex-col gap-inline">
                    <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                      {item.title}
                    </h3>
                    <p className="m-0 text-[15px] leading-[1.65]" style={{ color: "var(--ink-secondary)" }}>
                      {item.detail}
                    </p>
                  </div>
                </div>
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
          <Reveal className="mx-auto max-w-[1040px] px-region sm:px-group py-band sm:py-band-lg">
            <div className="max-w-[660px]">
              <h2
                className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
                style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
              >
                常见问题
              </h2>
              <p className="mt-stack mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                关于收费、API Key、免安装清理与平台支持的直接回答。
              </p>
            </div>

            <div className="mt-section grid grid-cols-1 md:grid-cols-2 gap-x-section gap-y-section">
              {FAQ_ITEMS.map((item) => (
                <div key={item.q} className="pt-region border-t" style={{ borderColor: "var(--border)" }}>
                  <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                    {item.q}
                  </h3>
                  <p className="mt-inline mb-0 text-[15px] sm:text-[16px]" style={{ color: "var(--ink-secondary)" }}>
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
          <Reveal className="mx-auto max-w-[1040px] px-region sm:px-group py-band sm:py-band-lg">
            <div className="max-w-[660px]">
              <h2
                className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
                style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
              >
                在电脑上试跑知返（Windows 早期版）
              </h2>
              <p className="mt-stack mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                先把版本边界说清楚，避免下载后有落差；5 分钟就能不填 Key 跑通第一次闭卷回忆。
              </p>
            </div>

            {/* Clear version boundary without static decorative badges */}
            <div className="mt-section grid grid-cols-1 md:grid-cols-2 gap-group pt-region border-t" style={{ borderColor: "var(--border)" }}>
              <div>
                <div className="text-[13px] font-semibold mb-inline" style={{ color: "var(--verified)" }}>
                  现在可验证的核心体验 · 公开版 v0.1-alpha
                </div>
                <p className="m-0 text-[15px] leading-[1.65]" style={{ color: "var(--ink-secondary)" }}>
                  导入单份文本型 PDF / Markdown / PPTX → 拆分学习单元与地图 → 合上原文主动回忆并回看原文锚点 → 弱点队列；配置 OpenAI 兼容模型后可体验 AI 出题。
                </p>
              </div>

              <div>
                <div className="text-[13px] font-semibold mb-inline" style={{ color: "var(--primary)" }}>
                  新版工作台方向 · 内测打磨中
                </div>
                <p className="m-0 text-[15px] leading-[1.65]" style={{ color: "var(--ink-secondary)" }}>
                  上面演示的双视角「今天」工作台、可调指导方式的学习教练、互动难点图解、独立笔记与 FSRS 到期复查排期（按遗忘节奏动态安排）仍在打磨。
                </p>
              </div>
            </div>

            {/* 5-minute quickstart steps */}
            <div
              className="mt-section rounded-[16px] border p-region sm:p-group"
              style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
            >
              <div className="text-[15px] font-semibold mb-region" style={{ color: "var(--ink)" }}>
                5 分钟跑通第一次学习
              </div>
              <ol className="m-0 p-0 list-none grid grid-cols-1 md:grid-cols-3 gap-group text-[14px]">
                <li className="flex flex-col gap-tight">
                  <span className="font-semibold" style={{ color: "var(--primary)" }}>
                    1. 解压即开
                  </span>
                  <span style={{ color: "var(--ink-secondary)" }}>
                    进入 GitHub Release 页底部 <code className="text-[13px]">Assets</code>，下载便携版 <code className="text-[13px]">.zip</code> 解压双击运行，无需配环境。
                  </span>
                </li>
                <li className="flex flex-col gap-tight">
                  <span className="font-semibold" style={{ color: "var(--primary)" }}>
                    2. 用 1 份短文本试闭环
                  </span>
                  <span style={{ color: "var(--ink-secondary)" }}>
                    先导一份 3–10 页文本型 PDF 或 Markdown（避开扫描图 PDF），无需模型即可试完阅读与回忆。
                    <a
                      href="./active-recall-mini.md"
                      download="zhifan-starter-sample.md"
                      className="mt-tight inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] font-medium hover:underline"
                      style={{ color: "var(--primary)" }}
                    >
                      <Download className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                      <span>下载 1 页测试样例 (.md)</span>
                    </a>
                  </span>
                </li>
                <li className="flex flex-col gap-tight">
                  <span className="font-semibold" style={{ color: "var(--primary)" }}>
                    3. 按需接上模型
                  </span>
                  <span style={{ color: "var(--ink-secondary)" }}>
                    想试 AI 出题时，在设置中填入 OpenAI 兼容 API Key 或连接本机免 Key 服务（如 Ollama）测通即可。
                  </span>
                </li>
              </ol>

              {/* Focused Primary + Secondary Actions */}
              <div className="mt-group pt-region border-t flex flex-wrap items-center gap-stack" style={{ borderColor: "var(--border)" }}>
                <a
                  href={`${FEEDBACK_URL}/releases/tag/v0.1-alpha`}
                  target="_blank"
                  rel="noreferrer"
                  className="cta-primary inline-flex items-center gap-tight min-h-[44px] px-group rounded-[12px] text-[15px] font-semibold"
                >
                  <span>下载 Windows 便携版 (v0.1-alpha)</span>
                  <ArrowUpRight className="w-4 h-4 shrink-0" />
                </a>

                <button
                  type="button"
                  onClick={handleCopyUrl}
                  className="inline-flex items-center gap-tight min-h-[44px] px-region rounded-[12px] border text-[14px] font-medium cursor-pointer transition-colors hover:border-[var(--primary)]"
                  style={{
                    backgroundColor: "var(--surface-subtle)",
                    borderColor: "var(--border-strong)",
                    color: copyState === "ok" ? "var(--verified)" : "var(--ink)",
                  }}
                >
                  {copyState === "ok" ? (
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

              <div aria-live="polite" className="mt-inline min-h-[1.25rem]">
                {copyState === "error" && (
                  <div className="flex flex-wrap items-center gap-inline text-[13px]" style={{ color: "var(--accent)" }}>
                    <span>自动复制失败，请手动选中复制：</span>
                    <input
                      type="text"
                      readOnly
                      value={typeof window !== "undefined" ? window.location.href.split("#")[0] : ""}
                      onFocus={(e) => e.currentTarget.select()}
                      aria-label="官网地址"
                      className="min-w-[220px] max-w-full rounded-[6px] border px-inline py-tight text-[13px]"
                      style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border-strong)", color: "var(--ink)" }}
                    />
                  </div>
                )}
              </div>

              <div className="mt-inline flex flex-wrap items-center gap-x-group gap-y-tight text-[14px]">
                <a
                  href={`${FEEDBACK_URL}/issues`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] font-medium hover:underline"
                  style={{ color: "var(--primary)" }}
                >
                  <span>试用反馈或留言科目</span>
                  <ArrowUpRight className="w-3.5 h-3.5" aria-hidden="true" />
                </a>
                <a
                  href={FEEDBACK_URL}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] hover:underline"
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
        <div className="mx-auto max-w-[1040px] px-region sm:px-group py-region flex items-center justify-between gap-region flex-wrap text-[14px]">
          <span style={{ color: "var(--ink-muted)" }}>知返 Zhifan · 桌面学习教练工作台</span>
          <div className="flex items-center gap-group flex-wrap" style={{ color: "var(--ink-secondary)" }}>
            <a href="#workflow" className="inline-flex items-center min-h-[44px] hover:underline">
              如何学习
            </a>
            <a href="#visuals" className="inline-flex items-center min-h-[44px] hover:underline">
              难点图解
            </a>
            <a href="#difference" className="inline-flex items-center min-h-[44px] hover:underline">
              有什么不同
            </a>
            <a href="#faq" className="inline-flex items-center min-h-[44px] hover:underline">
              常见问题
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
