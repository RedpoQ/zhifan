import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowRight, ArrowUpRight, Check, Copy, Download, Plus, Upload } from "lucide-react";
import { DemoTabPanel, DemoTabs } from "./components/DemoTabs";
import { BrandMark } from "./components/BrandMark";
import { InteractiveVisualsSection } from "./components/InteractiveVisualsSection";
import { WorkflowVisual, type StepKey } from "./components/WorkflowVisuals";

const FEEDBACK_URL = "https://github.com/RedpoQ/zhifan";
const RELEASES_URL = `${FEEDBACK_URL}/releases`;
const NAV_SECTIONS = ["workflow", "visuals", "difference", "trust", "faq"] as const;
const ALL_TRACKED_SECTIONS = ["workflow", "visuals", "difference", "trust", "faq", "activate"] as const;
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
    label: "先理清脉络",
    heading: "把教材或资料丢进来，先看清哪里学过、哪里容易混",
    summary:
      "支持文本型 PDF、Markdown、DOCX 和 PPTX。不用上来就硬啃一整本，Agent 会帮你顺着章节理出先后关系和卡住的地方。",
    boundary: "资料就在你自己电脑里解析，随时翻回原文",
    nextLabel: "看「沉没成本」怎么拆开看",
    nextStep: "understand",
  },
  {
    key: "understand",
    label: "画图看明白",
    heading: "光看文字容易发懵，直接把关系画出来对照着看",
    summary:
      "遇到绕口的概念，不扔给你一大段总结。先画出一步步的因果流程，你再用自己的话记一句笔记，看看是不是真顺了。",
    boundary: "原文和笔记保存在本机；按需生成图解需要接模型",
    nextLabel: "不看原文，自己试一道题",
    nextStep: "train",
  },
  {
    key: "train",
    label: "自己试一遍",
    heading: "Agent 不直接替你答，而是看你哪步漏了再点破",
    summary:
      "换个生活场景让你先动一下脑子。比如「买了难看的电影票要不要走」，你漏掉了「退不回的钱不算新决策」，它只点破这一步，再让你改一遍。",
    boundary: "从资料自己练不调用模型；Agent 出题与点评需接模型",
    nextLabel: "看这道题之后会怎么提醒你",
    nextStep: "review",
  },
  {
    key: "review",
    label: "过几天再问",
    heading: "刚才踩过坑的地方早点再过一遍，稳的就少打扰你",
    summary:
      "没有打卡任务，也不会因为答对一次就默认你会了。过几天打开软件，只把今天最容易忘的那几条递到你面前。",
    boundary: "复习时间在本机安排，不用联网",
    nextLabel: "往下亲手拖三张互动图",
  },
];

const COMPARISON_ROWS = [
  {
    way: "只看书、划线、抄笔记",
    problem: "顺着读下来总觉得「看懂了」，真要用的时候脑子一片空白。",
    zhifan: "留出动手试错的一步，先用自己的话答一遍，再翻回原文对照。",
  },
  {
    way: "直接问普通 AI 聊天框",
    problem: "答案来得太快，看两眼就滑过去了；关掉窗口，下次还得从头解释背景。",
    zhifan: "学习 Agent 先让你试一步，卡哪儿点哪儿，还能留住上次的资料和进度。",
  },
  {
    way: "背词或零散刷卡软件",
    problem: "适合记单个词，很难把一整章的来龙去脉、前提条件和例子串起来。",
    zhifan: "每次练习都挂在原来的章节和笔记上，点一下就能回到当时卡住的地方。",
  },
  {
    way: "死板的闯关式 AI 课",
    problem: "不管你赶不赶时间都要反复追问，根本不让人自己掌控节奏。",
    zhifan: "节奏你说了算：赶时间就说「直接给我答案」，想琢磨就让它「一步步带我」。",
  },
];

const TRUST_PILLARS = [
  {
    label: "安静不打扰",
    title: "东西都在自己电脑上，不靠红点催你打开",
    items: [
      "不用注册账号，教材、笔记和学习记录默认都留在本地。",
      "没有连续签到、没有小红点、没有弹窗打扰，打开只看今天该顾哪几件事。",
      "免安装 Windows 64 位压缩包，不想用了直接删掉文件夹就干干净净。",
    ],
  },
  {
    label: "为什么「做」比「看」有用",
    title: "自己试过、被点破过的东西，才记得住",
    items: [
      "记忆研究（Roediger & Karpicke, 2006）早就发现：合上资料自己试着写一遍、做一遍，过几天记得比来回看十遍牢得多。",
      "我们不画「三天提分多少」的大饼，也不会把答对一次说成「彻底掌握」。",
      "答对了只记作「这次答出来了」，过阵子还会顺手再让你过一次。",
    ],
  },
  {
    label: "现在能做到哪",
    title: "把能用和还在做的，提前摊开说清楚",
    items: [
      "导入、阅读、记笔记、看历史和排复习都不联网、不花模型额度。",
      "Agent 讲解、互动图解和点评支持填自己的 API Key，也能接本地免 Key 模型（如 Ollama / LM Studio）；没配模型时直接提示，绝不瞎编。",
      "现在公开可下的是 v0.1-alpha 早期版（支持文本型 PDF、DOCX、PPTX 和 Markdown；扫描图 PDF 需要先转文字）。",
    ],
  },
] as const;

const FAQ_ITEMS = [
  {
    q: "要花钱吗？没有 API Key 能先跑起来吗？",
    a: "早期版免费下载、不用注册。不填 Key 也能导入资料、阅读、记笔记、自己练一遍和看历史；想要 Agent 陪你拆题、点评和画图，填常用 OpenAI 兼容 API Key 或连本机 Ollama / LM Studio 就行。没可用模型时会明明白白提示你。",
  },
  {
    q: "上面展示的界面，和现在能下载的 v0.1-alpha 一样吗？",
    a: "说实话，不完全一样。现在公开可下载的 v0.1-alpha 已经能跑通「导资料 → 拆单元 → 自己试答回看原文 → 错题复查」；本页示意的新版工作台、多轮 Agent 陪学和按需互动图解还在内测打磨。你可以先用下面的 1 页样例花 5 分钟感受下。",
  },
  {
    q: "我的教材和笔记会被传到网上吗？",
    a: "不会。我们没有账号系统也不做云同步，资料、笔记和记录都放在你电脑里。只有在你让 Agent 讲解或出题时，才会把这一步需要的内容发给你自己选的模型接口；如果用本地 Ollama，就完全不出本机。",
  },
  {
    q: "手里只有扫描版 PDF 怎么办？",
    a: "纯图片的扫描 PDF 目前还没法直接拆字，建议先用 OCR 工具转成文字版 PDF 或 Markdown 再导进来。如果想先看看顺不顺手，直接用本页提供的 1 页样例就能试。",
  },
  {
    q: "装到电脑上会留一堆垃圾吗？",
    a: "不会。公开的是免安装 Windows 64 位便携包（.zip），解压双击就能用，不用装 Python 或 Node，不想用了删文件夹就行。",
  },
  {
    q: "有 Mac 版吗？这个页面会偷偷跟踪我吗？",
    a: "目前只有 Windows 64 位版本，Mac 版还没测过。这个页面没有任何 Cookie 跟踪、假人数或倒计时；我们更关心你扫一眼知不知道它是干嘛的，用完觉得别扭可以直接去 GitHub Issues 吐槽。",
  },
  {
    q: "开源吗？许可证是什么？",
    a: "采用 GNU Affero General Public License version 3 or later（AGPL-3.0-or-later），是 OSI 认可的开源许可证：可以读、改、fork、自用和商用；如果把修改后的知返作为网络服务提供给他人，需要按同一许可证公开对应源码。源码、Issue 和 Release 都在 RedpoQ/zhifan。",
  },
];

const TODAY_SUGGESTIONS = [
  {
    key: "train",
    title: "接着上次：沉没成本与机会成本",
    detail: "刚才算到了后面的体验，却把退不回的票钱也算了进去。换个场景再试一次？",
    basis: "上次试答漏掉关键判断",
    completion: "分清「退不回的」和「接下来更值的」",
    ctaLabel: "再试一次",
    targetStep: "train" as StepKey,
  },
  {
    key: "understand",
    title: "先看张图：遇到要不要继续投入怎么想",
    detail: "顺着流程图把「沉没成本」和「机会成本」分开，再自己写一句总结。",
    basis: "经济学基础 · 第 2 章",
    completion: "能用自己的话讲给别人听",
    ctaLabel: "去看流程图",
    targetStep: "understand" as StepKey,
  },
] as const;

export default function App() {
  const [scrolled, setScrolled] = useState(false);
  const [scrollProgress, setScrollProgress] = useState(0);
  const [activeNav, setActiveNav] = useState<NavSectionId | null>(null);
  const [suggestionIdx, setSuggestionIdx] = useState(0);
  const [activeStep, setActiveStep] = useState<StepKey>("train");
  const [highlightFromTrain, setHighlightFromTrain] = useState(false);
  const [trainRevised, setTrainRevised] = useState(false);
  const [copyState, setCopyState] = useState<"idle" | "ok" | "error">("idle");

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
              怎么带你学
            </a>
            <a href="#visuals" className="nav-link" data-active={activeNav === "visuals"}>
              动手试一试
            </a>
            <a href="#difference" className="nav-link" data-active={activeNav === "difference"}>
              有什么不同
            </a>
            <a href="#trust" className="nav-link" data-active={activeNav === "trust"}>
              凭什么信
            </a>
            <a href="#faq" className="nav-link" data-active={activeNav === "faq"}>
              常见问题
            </a>
          </nav>

          <a
            href={RELEASES_URL}
            target="_blank"
            rel="noreferrer"
            className="cta-primary inline-flex items-center gap-tight min-h-[44px] px-region rounded-full text-[14px] font-semibold whitespace-nowrap"
          >
            <span>下载 Windows 版</span>
            <ArrowUpRight className="w-4 h-4" aria-hidden="true" />
          </a>
        </div>
      </header>

      <main id="main-content" className="flex-1">
        {/* Hero — Human, sharp, Agent learning-by-doing positioning */}
        <section className="intro mx-auto max-w-[1040px] px-region sm:px-group pt-section sm:pt-band pb-band sm:pb-band-lg">
          <div className="mx-auto max-w-[900px] text-center">
            <h1
              className="m-0 font-bold tracking-[-0.03em] leading-[1.16] heading-balance"
              style={{
                fontSize: "clamp(2.1rem, 4.5vw, 3.5rem)",
                color: "var(--ink)",
              }}
            >
              别只听 AI 讲，带着你边做边学
            </h1>
            <p
              className="mx-auto mt-region mb-0 px-inline max-w-[44em] text-[16px] heading-balance"
              style={{ color: "var(--ink-secondary)" }}
            >
              不替你答，先让你试一步，再按卡点讲解、按学习记录安排后续复习。教材、笔记和进度默认留在自己电脑上，模型随你选。
            </p>
            <div className="mt-group flex flex-wrap justify-center items-center gap-x-group gap-y-inline">
              <a
                href="#visuals"
                className="cta-primary inline-flex items-center gap-inline min-h-[44px] px-group rounded-[12px] font-semibold"
              >
                先亲手试一张互动图 <ArrowDown size={16} aria-hidden />
              </a>
              <a
                href={RELEASES_URL}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-tight min-h-[44px] font-medium text-[var(--primary)] hover:underline"
              >
                <span>
                  去 GitHub 下载 <span className="whitespace-nowrap">Windows 早期版</span>{" "}
                  <span className="whitespace-nowrap">
                    (v0.1-alpha) <ArrowUpRight size={15} aria-hidden className="inline align-[-2px]" />
                  </span>
                </span>
              </a>
            </div>
            <p className="mx-auto mt-stack mb-0 max-w-[60ch] text-[13px] heading-balance" style={{ color: "var(--ink-muted)" }}>
              解压就能开 · 不用注册 · 看书、记笔记和排复习不花模型额度；Agent 讲解与出题可填 API Key 或接本地 Ollama · 新版工作台还在打磨
            </p>
          </div>

          {/* Clean architectural workbench frame — zero decorative stock imagery */}
          <div
            className="hero-window mt-section mx-auto max-w-[820px] rounded-[16px] border overflow-hidden text-left"
            style={{
              backgroundColor: "var(--surface)",
              borderColor: "var(--border)",
            }}
          >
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
                经济学基础 · 第 2 章
              </span>
            </div>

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
                    节奏你说了算 · 随时能跳过或直接看答案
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
                    <dt className="shrink-0 font-medium" style={{ color: "var(--ink-muted)" }}>目标</dt>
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

              <div
                className="flex flex-wrap items-center justify-between gap-inline rounded-[10px] border px-region py-inline text-[14px]"
                style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
              >
                <span className="inline-flex items-center gap-inline min-w-0 flex-1" style={{ color: "var(--ink-muted)" }}>
                  <Plus className="w-4 h-4 shrink-0" aria-hidden="true" />
                  <span className="truncate">带个问题直接开始，或者拖进你的教材 / 笔记</span>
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
                        沉没成本与止损判断
                      </span>
                      <span className="shrink-0 inline-flex items-center gap-tight text-[13px] font-medium" style={{ color: "var(--accent)" }}>
                        <span>到期再试</span>
                        <ArrowRight className="hero-row-arrow w-3.5 h-3.5" aria-hidden="true" />
                      </span>
                    </button>
                    <button
                      type="button"
                      onClick={() => jumpToWorkflow("review")}
                      className="hero-row-btn min-h-[44px] py-stack px-stack flex items-center justify-between gap-inline"
                    >
                      <span className="min-w-0 text-[14px]" style={{ color: "var(--ink)" }}>
                        边际成本如何影响定价
                      </span>
                      <span className="shrink-0 inline-flex items-center gap-tight text-[13px] font-medium" style={{ color: "var(--verified)" }}>
                        <span>上次答稳</span>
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
                        经济学基础 · 第 2 章 决策原则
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
                        机会成本与最好替代方案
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
        </section>

        {/* Section 2: How the Agent teaches you by doing */}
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
                它怎么带你把一个容易混的概念，真正弄明白？
              </h2>
              <p className="mt-stack mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                拿人人都会碰到的「沉没成本」举例：不是给你背定义，而是让你做一次决定、踩个坑、看懂图，再顺手记牢。
              </p>
            </div>

            <DemoTabs
              scope="workflow"
              label="学习流程演示"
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

        {/* Section 3: Interactive Visuals — the core proof of Learning by Doing */}
        <div className="section-band border-t" style={{ borderColor: "var(--border)" }}>
          <Reveal>
            <InteractiveVisualsSection />
          </Reveal>
        </div>

        {/* Section 4: Why not another chatbot */}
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
                为什么不是又一个聊天框
              </h2>
              <p className="mt-stack mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                聊完觉得「懂了」，往往只是看顺眼了；亲手做过、踩过坑、被点破过的东西，才是你自己的。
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

        {/* Section 5: Straight talk & verifiable trust */}
        <section
          id="trust"
          className="section-band border-t section-anchor"
          style={{ borderColor: "var(--border)" }}
        >
          <Reveal className="mx-auto max-w-[1040px] px-region sm:px-group py-band sm:py-band-lg">
            <div className="max-w-[660px]">
              <h2
                className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
                style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
              >
                不摆花架子，直接把底牌摊给你看
              </h2>
              <p className="mt-stack mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                好不好学不是靠宣传图吹出来的。这里只写清楚我们怎么做、依据是什么，以及现在还做不到哪。
              </p>
            </div>

            <div className="mt-section flex flex-col divide-y border-t border-b" style={{ borderColor: "var(--border)" }}>
              {TRUST_PILLARS.map((pillar) => (
                <div
                  key={pillar.label}
                  className="py-group sm:py-section grid grid-cols-1 md:grid-cols-12 gap-region md:gap-group items-start"
                >
                  <div className="md:col-span-4 flex flex-col gap-tight">
                    <span className="text-[13px] font-semibold" style={{ color: "var(--primary)" }}>
                      {pillar.label}
                    </span>
                    <h3 className="m-0 text-[17px] font-semibold leading-snug heading-balance" style={{ color: "var(--ink)" }}>
                      {pillar.title}
                    </h3>
                  </div>
                  <ul className="md:col-span-8 m-0 p-0 list-none flex flex-col gap-stack text-[15px] leading-[1.65]" style={{ color: "var(--ink-secondary)" }}>
                    {pillar.items.map((line) => (
                      <li key={line} className="flex items-start gap-inline">
                        <Check className="w-4 h-4 shrink-0 mt-tight" style={{ color: "var(--verified)" }} aria-hidden="true" />
                        <span>{line}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </Reveal>
        </section>

        {/* Section 6: FAQ */}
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
                收费、模型、隐私、版本差别，直接说人话。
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

        {/* Closing: 5-minute hands-on start */}
        <section
          id="activate"
          className="section-band section-anchor border-t"
          style={{ borderColor: "var(--border)" }}
        >
          <Reveal className="mx-auto max-w-[1040px] px-region sm:px-group py-band sm:py-band-lg">
            <div className="max-w-[660px]">
              <h2
                className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
                style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
              >
                5 分钟，在自己电脑上动手跑一遍
              </h2>
              <p className="mt-stack mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
                不用注册，也不用先折腾 API Key。解压打开，拖进下面的 1 页样例，亲手试一遍合不合你的胃口。
              </p>
            </div>

            <div
              className="mt-section rounded-[16px] border p-region sm:p-group"
              style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
            >
              <ol className="m-0 p-0 list-none grid grid-cols-1 md:grid-cols-3 gap-group text-[14px]">
                <li className="flex flex-col gap-tight">
                  <span className="font-semibold" style={{ color: "var(--primary)" }}>
                    1. 下载解压就能开
                  </span>
                  <span style={{ color: "var(--ink-secondary)" }}>
                    打开 GitHub Releases 的最新版本（当前是 <code className="text-[13px]">v0.1-alpha</code>），展开 <code className="text-[13px]">Assets</code> 下载 Windows 64 位 <code className="text-[13px]">.zip</code>，解压双击运行。会弹「未知发布者」提示（包还没签名），点「更多信息 → 仍要运行」；SHA256 校验值见 Release 说明。
                  </span>
                </li>
                <li className="flex flex-col gap-tight">
                  <span className="font-semibold" style={{ color: "var(--primary)" }}>
                    2. 放进这 1 页样例
                  </span>
                  <span style={{ color: "var(--ink-secondary)" }}>
                    不用找自己的书，先用这页《沉没成本与机会成本》试一轮。
                    <a
                      href="./sunk-cost-mini.md"
                      download="zhifan-econ-sample.md"
                      className="mt-tight inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] font-medium hover:underline"
                      style={{ color: "var(--primary)" }}
                    >
                      <Download className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                      <span>下载 1 页样例 (.md)</span>
                    </a>
                  </span>
                </li>
                <li className="flex flex-col gap-tight">
                  <span className="font-semibold" style={{ color: "var(--primary)" }}>
                    3. 先自己试，再接模型
                  </span>
                  <span style={{ color: "var(--ink-secondary)" }}>
                    不填 Key 就能完成第一轮练习；想让 Agent 出题和点评，随时在设置里填 Key 或连本地 Ollama。
                  </span>
                </li>
              </ol>

              <div className="mt-group pt-region border-t flex flex-wrap items-center gap-stack" style={{ borderColor: "var(--border)" }}>
                <a
                  href={RELEASES_URL}
                  target="_blank"
                  rel="noreferrer"
                  className="cta-primary inline-flex items-center gap-tight min-h-[44px] px-group rounded-[12px] text-[15px] font-semibold"
                >
                  <span>去 GitHub Releases 下载最新版</span>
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
                      <span>已复制链接，回电脑打开就行</span>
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
                  <span>用完觉得哪里别扭？去 GitHub Issues 直说</span>
                  <ArrowUpRight className="w-3.5 h-3.5" aria-hidden="true" />
                </a>
                <a
                  href={FEEDBACK_URL}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] hover:underline"
                  style={{ color: "var(--ink-secondary)" }}
                >
                  <span>看看新版和 Mac 版进展</span>
                  <ArrowUpRight className="w-3.5 h-3.5" aria-hidden="true" />
                </a>
              </div>
            </div>
          </Reveal>
        </section>
      </main>

      <footer className="border-t" style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}>
        <div className="mx-auto max-w-[1040px] px-region sm:px-group py-region flex items-center justify-between gap-region flex-wrap text-[14px]">
          <div className="flex flex-col gap-tight">
            <span style={{ color: "var(--ink-muted)" }}>知返 Zhifan · 本地优先的 AI 学习 Agent 工作台</span>
            <span className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
              无 Cookie 跟踪 · 无弹窗与虚假紧迫感
            </span>
            <span className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
              许可证 AGPL-3.0-or-later（OSI 开源）· 可 fork、修改与商用；修改后作为网络服务提供时需公开对应源码
            </span>
          </div>
          <div className="flex items-center gap-group flex-wrap" style={{ color: "var(--ink-secondary)" }}>
            <a href="#workflow" className="inline-flex items-center min-h-[44px] hover:underline">
              怎么带你学
            </a>
            <a href="#visuals" className="inline-flex items-center min-h-[44px] hover:underline">
              动手试一试
            </a>
            <a href="#difference" className="inline-flex items-center min-h-[44px] hover:underline">
              有什么不同
            </a>
            <a href="#trust" className="inline-flex items-center min-h-[44px] hover:underline">
              凭什么信
            </a>
            <a href="#faq" className="inline-flex items-center min-h-[44px] hover:underline">
              常见问题
            </a>
            <a href={FEEDBACK_URL} target="_blank" rel="noreferrer" className="inline-flex items-center min-h-[44px] hover:underline">
              GitHub 仓库
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
