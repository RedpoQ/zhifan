import { useMemo, useState } from "react";
import { ArrowDown, ArrowRight, Lightbulb } from "lucide-react";
import { DemoTabPanel, DemoTabs } from "./DemoTabs";
import { FlashlightLab } from "./FlashlightLab";

type VisualTab = "light" | "bayes" | "matrix";

const VISUAL_TABS: { key: VisualTab; label: string }[] = [
  { key: "light", label: "手电筒照墙" },
  { key: "bayes", label: "检测概率" },
  { key: "matrix", label: "同步与异步" },
];

// --- Demo 3: 2x2 Concept Boundary Matrix ---
type QuadrantKey = "sb" | "sn" | "ab" | "an";

interface QuadrantItem {
  key: QuadrantKey;
  title: string;
  tag: string;
  threadState: string;
  resultWay: string;
  analogy: string;
  example: string;
  coachPoint: string;
}

const QUADRANTS: QuadrantItem[] = [
  {
    key: "sb",
    title: "同步 + 阻塞",
    tag: "原地干等结果",
    threadState: "线程挂起等待",
    resultWay: "调用方自己拿结果",
    analogy: "烧水时一直站在水壶旁盯着，水不开什么都不干。",
    example: "传统阻塞式 read()：数据未就绪时线程直接挂起。",
    coachPoint: "别把阻塞和同步混成一个词：阻塞看的是「线程能不能切走干别的」，同步看的是「结果由谁主动来拿」。",
  },
  {
    key: "sn",
    title: "同步 + 非阻塞",
    tag: "不等，但要反复问",
    threadState: "线程不挂起",
    resultWay: "业务层主动轮询",
    analogy: "把水烧上后回桌看书，但每过一分钟都要起身看一眼水开没。",
    example: "O_NONBLOCK 轮询：没数据时立刻返回 EAGAIN，需业务层循环再查。",
    coachPoint: "最容易答反的一格：线程没卡死（非阻塞），不代表就是异步——只要还在自己反复问，依然属于同步。",
  },
  {
    key: "ab",
    title: "异步 + 阻塞",
    tag: "逻辑可行但浪费",
    threadState: "线程仍被卡住",
    resultWay: "系统完成后通知",
    analogy: "买了响笛水壶，却还是搬个板凳坐水壶边干等它响。",
    example: "发起异步任务后立刻调用 future.get() 原地阻塞等待结果。",
    coachPoint: "考研与面试高频辨析题：两个维度正交，所以这格逻辑上存在，只是在工程上抵消了异步的优势。",
  },
  {
    key: "an",
    title: "异步 + 非阻塞",
    tag: "好了主动通知我",
    threadState: "线程自由切走",
    resultWay: "内核搬完主动回调",
    analogy: "用响笛水壶烧水，水开了自动鸣笛提醒你去倒水。",
    example: "Linux io_uring / 异步回调：内核搬完数据后再通知用户态。",
    coachPoint: "真正把等待交给系统：既不占着线程干等，也不用自己反复轮询，是高并发系统的主力组合。",
  },
];

function CoachCallout({
  text,
  action,
}: {
  text: string;
  action?: { label: string; onClick: () => void };
}) {
  return (
    <div
      className="rounded-[12px] border px-region py-stack flex flex-col sm:flex-row sm:items-center justify-between gap-stack"
      style={{
        backgroundColor: "var(--surface-subtle)",
        borderColor: "var(--border)",
      }}
    >
      <div className="flex items-start gap-inline min-w-0">
        <Lightbulb className="w-4 h-4 shrink-0 mt-tight" style={{ color: "var(--primary)" }} aria-hidden="true" />
        <p className="m-0 text-[14px] leading-[1.6]" style={{ color: "var(--ink)" }}>
          <strong className="font-semibold mr-inline" style={{ color: "var(--primary)" }}>
            教练点破
          </strong>
          {text}
        </p>
      </div>
      {action && (
        <button
          type="button"
          onClick={action.onClick}
          className="shrink-0 inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] text-[13px] font-semibold cursor-pointer hover:underline bg-transparent border-0 p-0 self-start sm:self-center"
          style={{ color: "var(--primary)" }}
        >
          <span>{action.label}</span>
          <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
        </button>
      )}
    </div>
  );
}

export function InteractiveVisualsSection() {
  const [tab, setTab] = useState<VisualTab>("light");

  // Demo 2 state: Base rate (1%, 5%, 20%) & test accuracy (95%, 99%)
  const [prevalencePct, setPrevalencePct] = useState<1 | 5 | 20>(1);
  const [accuracyPct, setAccuracyPct] = useState<95 | 99>(99);

  // Demo 3 state: Active quadrant
  const [quadrant, setQuadrant] = useState<QuadrantKey>("sn");

  // Demo 2 derived values: 1000 people population, visualized as 100 dots (1 dot = 10 people)
  const bayes = useMemo(() => {
    const total = 1000;
    const sick = Math.round((total * prevalencePct) / 100);
    const healthy = total - sick;
    const acc = accuracyPct / 100;
    const truePos = Math.round(sick * acc);
    const falsePos = Math.round(healthy * (1 - acc));
    const totalPos = Math.max(1, truePos + falsePos);
    const posteriorPct = Math.round((truePos / totalPos) * 100);

    const tpCells = truePos > 0 ? Math.max(1, Math.round(truePos / 10)) : 0;
    const fpCells = falsePos > 0 ? Math.max(1, Math.round(falsePos / 10)) : 0;

    const coachText =
      posteriorPct <= 55
        ? `准确率高达 ${accuracyPct}%，为什么阳性里只有 ${posteriorPct}% 真的生病？因为健康人基数太大（${healthy} 人），哪怕只有 ${100 - accuracyPct}% 误报，也有 ${falsePos} 个健康人被误判，几乎追平甚至超过 ${truePos} 个真病人。`
        : `当真实患病率升到 ${prevalencePct}% 时，真阳性人数（${truePos} 人）明显拉开差距，阳性结果里真生病的比例升到 ${posteriorPct}%。直觉最容易漏掉的，就是「这件事本身有多常见」。`;

    return { sick, healthy, truePos, falsePos, totalPos, posteriorPct, tpCells, fpCells, coachText };
  }, [prevalencePct, accuracyPct]);

  const currentQ = QUADRANTS.find((q) => q.key === quadrant) ?? QUADRANTS[1];

  return (
    <section
      id="visuals"
      className="mx-auto max-w-[1040px] px-region sm:px-group py-band sm:py-band-lg section-anchor"
    >
      <div className="flex flex-col gap-group">
        <div className="max-w-[600px]">
          <h2
            className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
            style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
          >
            把抽象原理，做成能动手试的图
          </h2>
          <p className="mt-stack mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
            同一个教练跨物理、概率与计算机：遇到绕口概念时，陪你调两个条件看清同一件事，再点破最容易想偏的那一步。
          </p>
        </div>

        <div className="flex items-center justify-between gap-region flex-wrap">
          <DemoTabs
            scope="visual"
            label="交互图解示例"
            items={VISUAL_TABS}
            selected={tab}
            onSelect={setTab}
            className="section-tabs inline-grid grid-cols-3 sm:inline-flex shrink-0 bg-[var(--surface)]"
          />
          <span className="hidden sm:inline text-[13px]" style={{ color: "var(--ink-muted)" }}>
            切换 3 个跨学科互动切片
          </span>
        </div>
      </div>

      {/* Unified stable-height interactive stage (outer group 24px > inner region 16px > block stack 12px) */}
      <div
        className="mt-region rounded-[16px] border p-region sm:p-group md:min-h-[640px] flex flex-col justify-between gap-region"
        style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div className="flex-1 flex flex-col justify-center">
          <DemoTabPanel scope="visual" tab="light" active={tab === "light"}>
            <div className="panel-enter">
              <FlashlightLab onNextDemo={() => setTab("bayes")} />
            </div>
          </DemoTabPanel>

          <DemoTabPanel scope="visual" tab="bayes" active={tab === "bayes"}>
            <div className="panel-enter flex flex-col gap-region">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-region">
                <div>
                  <h3 className="m-0 text-[16px] font-semibold heading-balance" style={{ color: "var(--ink)" }}>
                    准确率 {accuracyPct}% 的检测，阳性代表什么？
                  </h3>
                  <p className="mt-tight mb-0 text-[14px] heading-balance" style={{ color: "var(--ink-muted)" }}>
                    以 1000 人举例，两组准确率相同，人数取整。
                  </p>
                </div>

                <div className="flex items-center gap-stack flex-wrap shrink-0">
                  <div className="inline-flex items-center gap-inline text-[13px]">
                    <span style={{ color: "var(--ink-muted)" }}>患病率</span>
                    {([1, 5, 20] as const).map((r) => (
                      <button
                        key={r}
                        type="button"
                        aria-pressed={prevalencePct === r}
                        onClick={() => setPrevalencePct(r)}
                        className="min-w-[44px] min-h-[44px] sm:min-h-[36px] px-stack py-tight rounded-[8px] border font-medium cursor-pointer transition-colors duration-150"
                        style={{
                          backgroundColor: prevalencePct === r ? "var(--primary)" : "transparent",
                          borderColor: prevalencePct === r ? "var(--primary)" : "var(--border)",
                          color: prevalencePct === r ? "var(--on-primary)" : "var(--ink-secondary)",
                        }}
                      >
                        {r}%
                      </button>
                    ))}
                  </div>

                  <div className="inline-flex items-center gap-inline text-[13px]">
                    <span style={{ color: "var(--ink-muted)" }}>准确率</span>
                    {([95, 99] as const).map((a) => (
                      <button
                        key={a}
                        type="button"
                        aria-pressed={accuracyPct === a}
                        onClick={() => setAccuracyPct(a)}
                        className="min-w-[44px] min-h-[44px] sm:min-h-[36px] px-stack py-tight rounded-[8px] border font-medium cursor-pointer transition-colors duration-150"
                        style={{
                          backgroundColor: accuracyPct === a ? "var(--primary)" : "transparent",
                          borderColor: accuracyPct === a ? "var(--primary)" : "var(--border)",
                          color: accuracyPct === a ? "var(--on-primary)" : "var(--ink-secondary)",
                        }}
                      >
                        {a}%
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-12 gap-region items-stretch">
                {/* Left: 100-dot population view (flat tint, role="img") */}
                <div
                  className="md:col-span-6 rounded-[12px] p-region flex flex-col justify-between gap-region"
                  style={{ backgroundColor: "var(--surface-subtle)" }}
                >
                  <div className="flex flex-wrap items-center justify-between gap-inline text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                    <span className="whitespace-nowrap">1000 人分布（每格 10 人）</span>
                    <span className="whitespace-nowrap font-medium">共 {bayes.totalPos} 人阳性</span>
                  </div>

                  <div
                    className="grid grid-cols-10 gap-tight py-inline"
                    role="img"
                    aria-label={`1000人中真阳性${bayes.truePos}人，健康误报${bayes.falsePos}人`}
                  >
                    {Array.from({ length: 100 }).map((_, idx) => {
                      const isTp = idx < bayes.tpCells;
                      const isFp = idx >= bayes.tpCells && idx < bayes.tpCells + bayes.fpCells;
                      return (
                        <span
                          key={idx}
                          className="h-4 rounded-[3px] transition-colors duration-200"
                          style={{
                            backgroundColor: isTp
                              ? "var(--accent)"
                              : isFp
                                ? "var(--primary)"
                                : "var(--border)",
                            opacity: isTp || isFp ? 1 : 0.65,
                          }}
                        />
                      );
                    })}
                  </div>

                  <div className="flex items-center gap-region flex-wrap text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                    <span className="inline-flex items-center gap-tight whitespace-nowrap">
                      <span className="w-2.5 h-2.5 rounded-[2px]" style={{ backgroundColor: "var(--accent)" }} />
                      真生病且阳性：{bayes.truePos} 人
                    </span>
                    <span className="inline-flex items-center gap-tight whitespace-nowrap">
                      <span className="w-2.5 h-2.5 rounded-[2px]" style={{ backgroundColor: "var(--primary)" }} />
                      健康但误报：{bayes.falsePos} 人
                    </span>
                  </div>
                </div>

                {/* Right: Posterior Probability Readout */}
                <div
                  className="md:col-span-6 rounded-[12px] p-region flex flex-col justify-between gap-region"
                  style={{ backgroundColor: "var(--surface-subtle)" }}
                >
                  <div className="flex items-center justify-between gap-inline flex-wrap text-[13px]">
                    <span style={{ color: "var(--ink-secondary)" }}>阳性报告中真正生病的概率</span>
                    <span style={{ color: "var(--ink-muted)" }}>直觉常误以为接近 {accuracyPct}%</span>
                  </div>

                  <div className="flex items-baseline gap-stack">
                    <span
                      className="text-[42px] font-bold tracking-[-0.03em] leading-none"
                      style={{ color: bayes.posteriorPct <= 55 ? "var(--accent)" : "var(--verified)" }}
                    >
                      {bayes.posteriorPct}%
                    </span>
                    <span className="text-[14px]" style={{ color: "var(--ink-secondary)" }}>
                      = {bayes.truePos} ÷ ({bayes.truePos} + {bayes.falsePos})
                    </span>
                  </div>

                  <div className="space-y-inline">
                    <div className="h-3 w-full rounded-full overflow-hidden flex" style={{ backgroundColor: "var(--border)" }}>
                      <div
                        className="h-full transition-[width] duration-300"
                        style={{ width: `${bayes.posteriorPct}%`, backgroundColor: "var(--accent)" }}
                      />
                      <div
                        className="h-full transition-[width] duration-300"
                        style={{ width: `${100 - bayes.posteriorPct}%`, backgroundColor: "var(--primary)" }}
                      />
                    </div>
                    <div className="flex items-center justify-between text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                      <span>真阳性占 {bayes.posteriorPct}%</span>
                      <span>健康误报占 {100 - bayes.posteriorPct}%</span>
                    </div>
                  </div>
                </div>
              </div>

              <CoachCallout
                text={bayes.coachText}
                action={
                  accuracyPct === 99 && prevalencePct === 1
                    ? { label: "把准确率微降到 95% 试试", onClick: () => setAccuracyPct(95) }
                    : accuracyPct === 95 && prevalencePct === 1
                      ? { label: "把患病率调到 20% 对比", onClick: () => setPrevalencePct(20) }
                      : undefined
                }
              />
            </div>
          </DemoTabPanel>

          <DemoTabPanel scope="visual" tab="matrix" active={tab === "matrix"}>
            <div className="panel-enter flex flex-col gap-region">
              <div>
                <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                  同步和阻塞是一回事吗？
                </h3>
                <p className="mt-tight mb-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                  上下对照同步与异步，左右比较阻塞与非阻塞。选一格，看看烧水的例子。
                </p>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-12 gap-region items-stretch">
                <div className="md:col-span-6 flex flex-col gap-inline">
                  {/* Column axis headers */}
                  <div className="hidden sm:grid grid-cols-[64px_1fr_1fr] gap-inline text-[13px] font-medium px-tight" style={{ color: "var(--ink-muted)" }}>
                    <span />
                    <span className="text-center">阻塞 · 原地等</span>
                    <span className="text-center">非阻塞 · 可切走</span>
                  </div>

                  {/* Row 1: Sync */}
                  <div className="grid grid-cols-2 sm:grid-cols-[64px_1fr_1fr] gap-inline items-stretch">
                    <div className="hidden sm:flex flex-col items-center justify-center text-[13px] font-medium leading-snug text-center" style={{ color: "var(--ink-muted)" }}>
                      <span>同步</span>
                      <span>自己拿</span>
                    </div>
                    {QUADRANTS.slice(0, 2).map((q) => {
                      const selected = q.key === quadrant;
                      return (
                        <button
                          key={q.key}
                          type="button"
                          aria-pressed={selected}
                          onClick={() => setQuadrant(q.key)}
                          className="rounded-[12px] border p-stack sm:p-region text-left cursor-pointer transition-[border-color,background-color] duration-150 flex flex-col justify-between gap-inline min-h-[96px]"
                          style={{
                            backgroundColor: selected ? "var(--surface-subtle)" : "var(--surface)",
                            borderColor: selected ? "var(--primary)" : "var(--border)",
                            borderWidth: selected ? "1.5px" : "1px",
                          }}
                        >
                          <span className="text-[15px] font-semibold" style={{ color: selected ? "var(--primary)" : "var(--ink)" }}>
                            {q.title}
                          </span>
                          <span className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                            {q.tag}
                          </span>
                        </button>
                      );
                    })}
                  </div>

                  {/* Row 2: Async */}
                  <div className="grid grid-cols-2 sm:grid-cols-[64px_1fr_1fr] gap-inline items-stretch">
                    <div className="hidden sm:flex flex-col items-center justify-center text-[13px] font-medium leading-snug text-center" style={{ color: "var(--ink-muted)" }}>
                      <span>异步</span>
                      <span>通知我</span>
                    </div>
                    {QUADRANTS.slice(2, 4).map((q) => {
                      const selected = q.key === quadrant;
                      return (
                        <button
                          key={q.key}
                          type="button"
                          aria-pressed={selected}
                          onClick={() => setQuadrant(q.key)}
                          className="rounded-[12px] border p-stack sm:p-region text-left cursor-pointer transition-[border-color,background-color] duration-150 flex flex-col justify-between gap-inline min-h-[96px]"
                          style={{
                            backgroundColor: selected ? "var(--surface-subtle)" : "var(--surface)",
                            borderColor: selected ? "var(--primary)" : "var(--border)",
                            borderWidth: selected ? "1.5px" : "1px",
                          }}
                        >
                          <span className="text-[15px] font-semibold" style={{ color: selected ? "var(--primary)" : "var(--ink)" }}>
                            {q.title}
                          </span>
                          <span className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                            {q.tag}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div
                  className="md:col-span-6 rounded-[12px] p-region flex flex-col justify-center gap-region"
                  style={{ backgroundColor: "var(--surface-subtle)" }}
                >
                  <div>
                    <span className="text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                      {currentQ.title}
                    </span>
                    <dl className="mt-stack mb-0 grid grid-cols-1 sm:grid-cols-2 gap-stack pt-stack border-t text-[13px]" style={{ borderColor: "var(--border)" }}>
                      <div>
                        <dt className="font-medium" style={{ color: "var(--ink-muted)" }}>线程状态</dt>
                        <dd className="m-0 mt-tight font-medium" style={{ color: "var(--ink)" }}>{currentQ.threadState}</dd>
                      </div>
                      <div>
                        <dt className="font-medium" style={{ color: "var(--ink-muted)" }}>获取结果</dt>
                        <dd className="m-0 mt-tight font-medium" style={{ color: "var(--ink)" }}>{currentQ.resultWay}</dd>
                      </div>
                    </dl>
                    <p className="mt-region mb-0 text-[14px]" style={{ color: "var(--ink)" }}>
                      <strong>生活类比：</strong>
                      {currentQ.analogy}
                    </p>
                    <p className="mt-inline mb-0 text-[14px]" style={{ color: "var(--ink-secondary)" }}>
                      <strong>对应机制：</strong>
                      {currentQ.example}
                    </p>
                  </div>
                </div>
              </div>

              <CoachCallout text={currentQ.coachPoint} />
            </div>
          </DemoTabPanel>
        </div>

        {/* Quiet stage footer bridging interactive delight to desktop adoption */}
        <div
          className="pt-region border-t flex flex-col sm:flex-row sm:items-center justify-between gap-stack text-[13px]"
          style={{ borderColor: "var(--border)" }}
        >
          <span style={{ color: "var(--ink-muted)" }}>
            交互讲解演示示意 · 新版内测打磨中（在桌面版按需生成需配置模型）
          </span>
          {tab === "light" && (
            <button
              type="button"
              onClick={() => setTab("bayes")}
              className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] font-semibold cursor-pointer hover:underline bg-transparent border-0 p-0 self-start sm:self-auto"
              style={{ color: "var(--primary)" }}
            >
              <span>下一张：检测概率</span>
              <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {tab === "bayes" && (
            <button
              type="button"
              onClick={() => setTab("matrix")}
              className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] font-semibold cursor-pointer hover:underline bg-transparent border-0 p-0 self-start sm:self-auto"
              style={{ color: "var(--primary)" }}
            >
              <span>下一张：同步与异步</span>
              <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {tab === "matrix" && (
            <a
              href="#beta"
              className="shrink-0 whitespace-nowrap inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] font-semibold hover:underline self-start sm:self-auto"
              style={{ color: "var(--primary)" }}
            >
              <span>去电脑上试跑 Windows 早期版</span>
              <ArrowDown className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            </a>
          )}
        </div>
      </div>
    </section>
  );
}
