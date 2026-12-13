import { useEffect, useState } from "react";
import { ArrowUpRight, CornerDownLeft, Search } from "lucide-react";
import { BrandMark } from "./components/BrandMark";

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
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 18);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  return (
    <div id="top" className="min-h-dvh flex flex-col">
      <header className="sticky top-0 z-40 px-4 sm:px-6 pt-3">
        <div
          className={`mx-auto max-w-[1040px] flex items-center justify-between gap-4 px-4 sm:px-5 py-2.5 rounded-full transition-[background-color,box-shadow,border-color] duration-200 ${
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

          <a
            href={GITHUB_URL}
            target="_blank"
            rel="noreferrer"
            className="cta-primary inline-flex items-center gap-1 min-h-[38px] px-4 rounded-full text-[14px] font-semibold whitespace-nowrap"
          >
            <span>GitHub</span>
            <ArrowUpRight className="w-4 h-4" />
          </a>
        </div>
      </header>

      <main className="flex-1">
        {/* Centered Architectural Hero + Atmospheric Desktop Wallpaper with Quiet TodayDesk Window */}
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
              className="mx-auto mt-5 mb-0 max-w-[40em] text-[16px] heading-balance"
              style={{ color: "var(--ink-secondary)" }}
            >
              知返是一个安静的桌面学习工具。整理资料、写笔记、不看原文试着讲一遍，到期提醒你复查。
            </p>
            <div className="mt-7 flex justify-center">
              <a
                href={GITHUB_URL}
                target="_blank"
                rel="noreferrer"
                className="cta-primary inline-flex items-center gap-1.5 min-h-[44px] px-6 rounded-[12px] text-[16px] font-semibold"
              >
                <span>在 GitHub 关注进展</span>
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
            <div
              aria-hidden="true"
              className="hero-scrim absolute inset-0 pointer-events-none"
            />

            {/* Quiet, authentic Zhifan TodayDesk desktop window */}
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
                <div className="flex items-center gap-2.5">
                  <BrandMark className="w-4 h-4 shrink-0" />
                  <span className="font-semibold" style={{ color: "var(--ink)" }}>
                    今日学习台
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

        {/* Three direct, plain-language product facts */}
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
          className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-22 border-t text-center"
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
              className="cta-primary inline-flex items-center gap-1.5 min-h-[44px] px-6 rounded-[12px] text-[16px] font-semibold"
            >
              <span>前往 GitHub</span>
              <ArrowUpRight className="w-4 h-4" />
            </a>
          </div>
        </section>
      </main>

      <footer className="border-t" style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}>
        <div className="mx-auto max-w-[1040px] px-5 sm:px-7 py-6 flex items-center justify-between gap-6 flex-wrap text-[14px]">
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
