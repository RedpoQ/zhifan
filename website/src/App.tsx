import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, Pause, Play } from "lucide-react";
import { BrandMark } from "./components/BrandMark";
import { LiquidGlassPill, type PillOption } from "./components/LiquidGlassPill";

type ThemeMode = "paper" | "sage" | "ink";

const THEME_OPTIONS: PillOption<ThemeMode>[] = [
  { value: "paper", label: "纸白" },
  { value: "sage", label: "青松" },
  { value: "ink", label: "墨夜" },
];

const GITHUB_URL = "https://github.com/RedpoQ/zhifan-learning";

const PRODUCT_FACTS = [
  {
    title: "资料和笔记留在本机",
    detail: "导入资料、阅读批注、写笔记、查历史和复习排期都不调用模型，离线也能照常用。",
  },
  {
    title: "不把看过当成学会",
    detail: "原文、AI 摘录和你亲手改写的笔记分开存放；合上资料能讲清楚，才算真的掌握。",
  },
  {
    title: "打开就知道今天做什么",
    detail: "自动接回上次停下的位置，到期只挑最值得复查的几项，减少重新开始的阻力。",
  },
];

export default function App() {
  const [theme, setTheme] = useState<ThemeMode>(() => {
    try {
      const saved = localStorage.getItem("zhifan-site-theme");
      if (saved === "paper" || saved === "sage" || saved === "ink") return saved;
    } catch {
      // ignore
    }
    return "paper";
  });
  const [scrolled, setScrolled] = useState(false);
  const [playing, setPlaying] = useState(true);
  const videoRef = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("zhifan-site-theme", theme);
    } catch {
      // ignore
    }
  }, [theme]);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 18);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      video.pause();
      setPlaying(false);
    }
  }, []);

  const togglePlay = () => {
    const video = videoRef.current;
    if (!video) return;
    if (video.paused) {
      video.play().catch(() => {});
      setPlaying(true);
    } else {
      video.pause();
      setPlaying(false);
    }
  };

  return (
    <div id="top" className="min-h-dvh flex flex-col">
      <header className="sticky top-0 z-40 px-4 sm:px-6 pt-3">
        <div
          className={`mx-auto max-w-[1080px] flex items-center justify-between gap-4 px-4 sm:px-5 py-2.5 rounded-full transition-[background-color,box-shadow,border-color] duration-200 ${
            scrolled ? "liquid-glass" : "border border-transparent"
          }`}
        >
          <a href="#top" className="inline-flex items-center gap-2.5 whitespace-nowrap">
            <BrandMark className="w-7 h-7 shrink-0" />
            <span className="text-[19px] font-bold tracking-[-0.02em]" style={{ color: "var(--ink)" }}>
              知返
            </span>
            <span className="hidden sm:inline text-[14px] font-medium" style={{ color: "var(--ink-muted)" }}>
              Zhifan
            </span>
          </a>

          <div className="flex items-center gap-3">
            <LiquidGlassPill
              options={THEME_OPTIONS}
              value={theme}
              onChange={setTheme}
              ariaLabel="切换阅读主题"
              roleType="radiogroup"
              size="sm"
            />
            <a
              href={GITHUB_URL}
              target="_blank"
              rel="noreferrer"
              className="hidden sm:inline-flex items-center gap-1 min-h-[38px] px-4 rounded-full text-[14px] font-semibold whitespace-nowrap transition-colors duration-150"
              style={{
                backgroundColor: "var(--primary)",
                color: "var(--on-primary)",
              }}
            >
              <span>GitHub</span>
              <ArrowUpRight className="w-4 h-4" />
            </a>
          </div>
        </div>
      </header>

      <main className="flex-1">
        {/* Draft A: Centered Architectural Hero + Clean Modern Studio Film */}
        <section className="mx-auto max-w-[1080px] px-5 sm:px-7 pt-12 sm:pt-18 pb-16 sm:pb-24">
          <div className="mx-auto max-w-[920px] text-center">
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
              className="mx-auto mt-5 mb-0 max-w-[36em] text-[16px]"
              style={{ color: "var(--ink-secondary)" }}
            >
              知返是一个安静的桌面学习工具。整理资料、写笔记、不看原文试着讲一遍，到期提醒你复查。
            </p>
            <div className="mt-7 flex justify-center">
              <a
                href={GITHUB_URL}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 min-h-[44px] px-6 rounded-[12px] text-[16px] font-semibold transition-transform duration-150 hover:-translate-y-0.5"
                style={{
                  backgroundColor: "var(--primary)",
                  color: "var(--on-primary)",
                }}
              >
                <span>在 GitHub 关注进展</span>
                <ArrowUpRight className="w-4 h-4" />
              </a>
            </div>
          </div>

          {/* Concentric frame (outer 22px, pad 6px, inner 16px) */}
          <div
            className="mt-10 sm:mt-14 rounded-[22px] p-1.5 border"
            style={{
              backgroundColor: "var(--surface-subtle)",
              borderColor: "var(--border)",
              boxShadow: "var(--stage-shadow)",
            }}
          >
            <div className="relative rounded-[16px] overflow-hidden" style={{ backgroundColor: "var(--surface)" }}>
              <video
                ref={videoRef}
                src="./hero-studio.mp4"
                poster="./hero-studio.jpg"
                autoPlay
                muted
                loop
                playsInline
                preload="metadata"
                className="block w-full aspect-video object-cover"
              />
              <button
                type="button"
                onClick={togglePlay}
                aria-label={playing ? "暂停背景画面" : "播放背景画面"}
                className="liquid-glass absolute right-4 bottom-4 inline-flex items-center gap-1.5 min-h-[36px] px-3.5 rounded-full text-[14px] font-medium cursor-pointer"
                style={{ color: "var(--ink)" }}
              >
                {playing ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                <span>{playing ? "暂停" : "播放"}</span>
              </button>
            </div>
          </div>
        </section>

        {/* Three direct, plain-language product facts */}
        <section
          className="mx-auto max-w-[1080px] px-5 sm:px-7 py-16 sm:py-20 border-t"
          style={{ borderColor: "var(--border)" }}
        >
          <ul className="m-0 p-0 list-none divide-y" style={{ borderColor: "var(--border)" }}>
            {PRODUCT_FACTS.map((item) => (
              <li
                key={item.title}
                className="py-7 first:pt-0 last:pb-0 grid grid-cols-1 md:grid-cols-12 gap-3 md:gap-8 items-baseline"
              >
                <h2
                  className="m-0 md:col-span-4 text-[16px] font-semibold"
                  style={{ color: "var(--ink)" }}
                >
                  {item.title}
                </h2>
                <p
                  className="m-0 md:col-span-8 text-[16px] max-w-[54ch]"
                  style={{ color: "var(--ink-secondary)" }}
                >
                  {item.detail}
                </p>
              </li>
            ))}
          </ul>
        </section>

        {/* Quiet open-source status */}
        <section
          className="mx-auto max-w-[1080px] px-5 sm:px-7 py-16 sm:py-22 border-t text-center"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="mx-auto max-w-[560px]">
            <h2
              className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
              style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
            >
              开源开发中
            </h2>
            <p className="mx-auto mt-3 mb-7 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
              桌面端与交互体验正在持续打磨，真实界面完成后将直接同步到这里。
            </p>
            <a
              href={GITHUB_URL}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 min-h-[44px] px-6 rounded-[12px] text-[16px] font-semibold transition-transform duration-150 hover:-translate-y-0.5"
              style={{
                backgroundColor: "var(--primary)",
                color: "var(--on-primary)",
              }}
            >
              <span>前往 GitHub</span>
              <ArrowUpRight className="w-4 h-4" />
            </a>
          </div>
        </section>
      </main>

      <footer className="border-t" style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}>
        <div className="mx-auto max-w-[1080px] px-5 sm:px-7 py-6 flex items-center justify-between gap-6 flex-wrap text-[14px]">
          <span style={{ color: "var(--ink-muted)" }}>知返 Zhifan · 个人主动学习工作台</span>
          <div className="flex items-center gap-6" style={{ color: "var(--ink-secondary)" }}>
            <a href={GITHUB_URL} target="_blank" rel="noreferrer" className="hover:underline">
              源码仓库
            </a>
            <a
              href={`${GITHUB_URL}/blob/main/docs/PRODUCT_CHARTER.md`}
              target="_blank"
              rel="noreferrer"
              className="hover:underline"
            >
              产品宪章
            </a>
            <a
              href={`${GITHUB_URL}/blob/main/docs/LEARNING_MODEL_V1.md`}
              target="_blank"
              rel="noreferrer"
              className="hover:underline"
            >
              学习模型
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
