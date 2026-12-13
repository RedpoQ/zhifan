import { useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Sparkles } from "lucide-react";

type VisualTab = "light" | "bayes" | "matrix";

const VISUAL_TABS: { key: VisualTab; label: string }[] = [
  { key: "light", label: "手电筒照墙" },
  { key: "bayes", label: "99% 检测一定准？" },
  { key: "matrix", label: "概念边界矩阵" },
];

// --- Demo 3: 2x2 Concept Boundary Matrix ---
type QuadrantKey = "sb" | "sn" | "an" | "ab";

interface QuadrantItem {
  key: QuadrantKey;
  title: string;
  tag: string;
  analogy: string;
  example: string;
  coachPoint: string;
}

const QUADRANTS: QuadrantItem[] = [
  {
    key: "sb",
    title: "同步 + 阻塞",
    tag: "原地干等结果",
    analogy: "烧水时一直站在水壶旁盯着，水不开什么都不干。",
    example: "传统阻塞式 read()：数据未就绪时线程直接挂起。",
    coachPoint: "别把阻塞和同步混成一个词：阻塞看的是「线程能不能切走干别的」，同步看的是「结果由谁主动来拿」。",
  },
  {
    key: "sn",
    title: "同步 + 非阻塞",
    tag: "不等，但要反复问",
    analogy: "把水烧上后回桌看书，但每过一分钟都要起身看一眼水开没。",
    example: "O_NONBLOCK 轮询：没数据时立刻返回 EAGAIN，需业务层循环再查。",
    coachPoint: "最容易答反的一格：线程没卡死（非阻塞），不代表就是异步——只要还在自己反复问，依然属于同步。",
  },
  {
    key: "an",
    title: "异步 + 非阻塞",
    tag: "好了主动通知我",
    analogy: "用响笛水壶烧水，水开了自动鸣笛提醒你去倒水。",
    example: "Linux io_uring / 异步回调：内核搬完数据后再通知用户态。",
    coachPoint: "真正把等待交给系统：既不占着线程干等，也不用自己反复轮询，是高并发系统的主力组合。",
  },
  {
    key: "ab",
    title: "异步 + 阻塞（反例）",
    tag: "逻辑可行但浪费",
    analogy: "买了响笛水壶，却还是搬个板凳坐水壶边干等它响。",
    example: "发起异步任务后立刻调用 future.get() 原地阻塞等待结果。",
    coachPoint: "考研与面试高频辨析题：两个维度正交，所以这格逻辑上存在，只是在工程上抵消了异步的优势。",
  },
];

function CoachCallout({ text }: { text: string }) {
  return (
    <div
      className="rounded-[12px] border px-4 py-3.5 flex items-start gap-3"
      style={{
        backgroundColor: "var(--surface-subtle)",
        borderColor: "var(--border)",
        borderLeftWidth: "3px",
        borderLeftColor: "var(--primary)",
      }}
    >
      <Sparkles className="w-4 h-4 shrink-0 mt-1" style={{ color: "var(--primary)" }} aria-hidden="true" />
      <p className="m-0 text-[14px] leading-[1.6]" style={{ color: "var(--ink)" }}>
        <strong className="font-semibold mr-1.5" style={{ color: "var(--primary)" }}>
          教练点破
        </strong>
        {text}
      </p>
    </div>
  );
}

export function InteractiveVisualsSection() {
  const [tab, setTab] = useState<VisualTab>("light");
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  // Demo 1 state: Flashlight distance (1, 2, 3 m) & power (1x, 2x)
  const [distance, setDistance] = useState<1 | 2 | 3>(2);
  const [power, setPower] = useState<1 | 2>(1);

  // Demo 2 state: Base rate (1%, 5%, 20%) & test accuracy (95%, 99%)
  const [prevalencePct, setPrevalencePct] = useState<1 | 5 | 20>(1);
  const [accuracyPct, setAccuracyPct] = useState<95 | 99>(99);

  // Demo 3 state: Active quadrant
  const [quadrant, setQuadrant] = useState<QuadrantKey>("sn");

  const handleTabKeyDown = (e: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let nextIndex: number | null = null;
    if (e.key === "ArrowRight") nextIndex = (index + 1) % VISUAL_TABS.length;
    else if (e.key === "ArrowLeft") nextIndex = (index - 1 + VISUAL_TABS.length) % VISUAL_TABS.length;
    else if (e.key === "Home") nextIndex = 0;
    else if (e.key === "End") nextIndex = VISUAL_TABS.length - 1;
    if (nextIndex !== null) {
      e.preventDefault();
      setTab(VISUAL_TABS[nextIndex].key);
      tabRefs.current[nextIndex]?.focus();
    }
  };

  // Demo 1 derived values: area = d^2, intensity per tile = power / d^2
  const light = useMemo(() => {
    const areaTiles = distance * distance;
    const relativeIntensity = power / areaTiles;
    const pct = Math.round(relativeIntensity * 100);
    const barPct = Math.min(100, Math.round((relativeIntensity / 2) * 100));

    let coachText = "";
    if (distance === 1) {
      coachText =
        power === 1
          ? "现在手电筒离墙 1 米，光集中在 1 块砖上。试着把距离切到 2 米——直觉常以为亮度只掉一半，看看实际掉成多少。"
          : "亮度加倍后，1 块砖上得到 200% 光强。再把距离切到 2 米试试，看看加倍的亮度够不够抵消距离翻倍。";
    } else if (distance === 2) {
      coachText =
        power === 1
          ? "很多人以为距离翻倍，亮度只减半。其实光斑的宽和高同时翻倍，面积变成 4 块砖，同一束光摊给 4 块砖，每块只剩 1/4（25%）。"
          : "即使把灯泡功率翻倍（200%），距离翻倍后光斑面积变成 4 倍，单格亮度仍只有原来 1 米基准的一半（50%）——距离的影响比直觉大得多。";
    } else {
      coachText =
        power === 1
          ? "距离拉到 3 倍时，宽和高各扩大 3 倍，光斑摊到 9 块砖上，单格亮度直接跌到 1/9（11%）。这就是平方反比定律的直觉来源。"
          : "距离变成 3 倍、面积扩大到 9 倍，即便功率翻倍，每块砖也只分到 2/9（22%）。想照亮远处，拉近距离往往比盲目加功率更有效。";
    }

    return { areaTiles, pct, barPct, coachText };
  }, [distance, power]);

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

    // Map to 100 visual cells (each cell ~10 people, minimum 1 cell if > 0)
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
      className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-24 section-anchor"
    >
      <div className="flex flex-col md:flex-row md:items-end justify-between gap-6">
        <div className="max-w-[580px]">
          <h2
            className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
            style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
          >
            把抽象原理，变成能动手试的图
          </h2>
          <p className="mt-3 mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
            遇到一听就绕的概念，教练不只给一段结论，而是陪你调两个条件，用不同视角看清同一件事，再点破最容易想偏的那一步。
          </p>
        </div>

        <div
          role="tablist"
          aria-label="交互图解示例"
          className="inline-grid grid-cols-3 sm:inline-flex p-1 rounded-[12px] border shrink-0"
          style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
        >
          {VISUAL_TABS.map((t, index) => {
            const active = tab === t.key;
            return (
              <button
                key={t.key}
                ref={(el) => {
                  tabRefs.current[index] = el;
                }}
                id={`visual-tab-${t.key}`}
                type="button"
                role="tab"
                aria-selected={active}
                aria-controls={`visual-panel-${t.key}`}
                tabIndex={active ? 0 : -1}
                onClick={() => setTab(t.key)}
                onKeyDown={(e) => handleTabKeyDown(e, index)}
                className="min-h-[38px] px-3 sm:px-4 rounded-[8px] text-[14px] font-medium whitespace-nowrap cursor-pointer transition-[background-color,color,box-shadow] duration-150"
                style={{
                  backgroundColor: active ? "var(--surface-subtle)" : "transparent",
                  color: active ? "var(--ink)" : "var(--ink-secondary)",
                  boxShadow: active ? "0 1px 2px rgba(0, 0, 0, 0.06)" : "none",
                }}
              >
                {t.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Unified fixed-height interactive stage */}
      <div
        id={`visual-panel-${tab}`}
        role="tabpanel"
        aria-labelledby={`visual-tab-${tab}`}
        className="mt-8 rounded-[18px] border p-5 sm:p-8 min-h-[430px] flex flex-col justify-between"
        style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
        aria-live="polite"
      >
        {tab === "light" && (
          <div key="vis-light" className="panel-enter flex flex-col gap-6">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <div>
                <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                  手电筒离墙越远，为什么暗得这么快？
                </h3>
                <p className="mt-1 mb-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                  改两个条件：离墙距离和手电亮度，对比左侧光斑面积与右侧单格亮度。
                </p>
              </div>

              <div className="flex items-center gap-3 flex-wrap shrink-0">
                <div className="inline-flex items-center gap-1.5 text-[13px]">
                  <span style={{ color: "var(--ink-muted)" }}>离墙</span>
                  {([1, 2, 3] as const).map((d) => (
                    <button
                      key={d}
                      type="button"
                      onClick={() => setDistance(d)}
                      className="px-2.5 py-1 rounded-[8px] border font-medium cursor-pointer transition-colors duration-150"
                      style={{
                        backgroundColor: distance === d ? "var(--primary)" : "transparent",
                        borderColor: distance === d ? "var(--primary)" : "var(--border)",
                        color: distance === d ? "var(--on-primary)" : "var(--ink-secondary)",
                      }}
                    >
                      {d} 米
                    </button>
                  ))}
                </div>

                <div className="inline-flex items-center gap-1.5 text-[13px]">
                  <span style={{ color: "var(--ink-muted)" }}>亮度</span>
                  {([1, 2] as const).map((p) => (
                    <button
                      key={p}
                      type="button"
                      onClick={() => setPower(p)}
                      className="px-2.5 py-1 rounded-[8px] border font-medium cursor-pointer transition-colors duration-150"
                      style={{
                        backgroundColor: power === p ? "var(--surface-subtle)" : "transparent",
                        borderColor: power === p ? "var(--border-strong)" : "var(--border)",
                        color: power === p ? "var(--ink)" : "var(--ink-secondary)",
                      }}
                    >
                      {p === 1 ? "标准 1×" : "加倍 2×"}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {/* Dual View: Wall Grid (Spatial) + Intensity Readout (Quantitative) */}
            <div className="grid grid-cols-1 md:grid-cols-12 gap-5 items-stretch">
              <div
                className="md:col-span-6 rounded-[12px] border p-5 flex flex-col items-center justify-center gap-3"
                style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
              >
                <div className="w-full flex items-center justify-between text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                  <span>墙面光斑视图（1 格 = 1 块标准瓷砖）</span>
                  <span className="font-semibold" style={{ color: "var(--ink)" }}>
                    照亮 {light.areaTiles} 格
                  </span>
                </div>

                <div className="grid grid-cols-3 gap-2 w-[186px] h-[186px] p-2 rounded-[10px] border" style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}>
                  {Array.from({ length: 9 }).map((_, idx) => {
                    const row = Math.floor(idx / 3);
                    const col = idx % 3;
                    const lit = row < distance && col < distance;
                    const alpha = lit ? Math.min(0.95, 0.16 + (power / light.areaTiles) * 0.45) : 0;
                    return (
                      <div
                        key={idx}
                        className="rounded-[6px] border flex items-center justify-center text-[13px] font-semibold transition-all duration-300"
                        style={{
                          borderColor: lit ? "var(--primary)" : "var(--border)",
                          backgroundColor: lit ? `color-mix(in srgb, var(--primary) ${Math.round(alpha * 100)}%, var(--surface))` : "var(--surface-subtle)",
                          color: lit && alpha > 0.45 ? "var(--on-primary)" : lit ? "var(--ink)" : "var(--ink-muted)",
                        }}
                      >
                        {lit ? `${light.pct}%` : ""}
                      </div>
                    );
                  })}
                </div>
              </div>

              <div
                className="md:col-span-6 rounded-[12px] border p-5 flex flex-col justify-between gap-4"
                style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
              >
                <div className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                  同一束光的分摊结果
                </div>

                <div className="grid grid-cols-2 gap-4">
                  <div className="rounded-[10px] border p-3.5" style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}>
                    <div className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                      光斑覆盖面积
                    </div>
                    <div className="mt-1 text-[26px] font-bold tracking-[-0.02em]" style={{ color: "var(--ink)" }}>
                      {light.areaTiles}×
                    </div>
                    <div className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                      宽 {distance}× 高 {distance}
                    </div>
                  </div>

                  <div className="rounded-[10px] border p-3.5" style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}>
                    <div className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                      单格实际亮度
                    </div>
                    <div className="mt-1 text-[26px] font-bold tracking-[-0.02em]" style={{ color: "var(--primary)" }}>
                      {light.pct}%
                    </div>
                    <div className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                      总光量 {power * 100}% ÷ {light.areaTiles} 格
                    </div>
                  </div>
                </div>

                <div>
                  <div className="flex items-center justify-between text-[13px] mb-1.5" style={{ color: "var(--ink-secondary)" }}>
                    <span>相对 1 米标准亮度</span>
                    <span className="font-semibold" style={{ color: "var(--ink)" }}>
                      {power === 1 ? `1 / ${light.areaTiles}` : `${power} / ${light.areaTiles}`}
                    </span>
                  </div>
                  <div className="h-2.5 w-full rounded-full overflow-hidden" style={{ backgroundColor: "var(--border)" }}>
                    <div
                      className="h-full rounded-full transition-all duration-300"
                      style={{ width: `${Math.max(5, light.barPct)}%`, backgroundColor: "var(--primary)" }}
                    />
                  </div>
                </div>
              </div>
            </div>

            <CoachCallout text={light.coachText} />
          </div>
        )}

        {tab === "bayes" && (
          <div key="vis-bayes" className="panel-enter flex flex-col gap-6">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <div>
                <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                  99% 准的检测，测出阳性就一定生病吗？
                </h3>
                <p className="mt-1 mb-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                  假设给 1000 人做检测。调整真实患病率与检测准确率，看阳性人群的真实构成。
                </p>
              </div>

              <div className="flex items-center gap-3 flex-wrap shrink-0">
                <div className="inline-flex items-center gap-1.5 text-[13px]">
                  <span style={{ color: "var(--ink-muted)" }}>患病率</span>
                  {([1, 5, 20] as const).map((r) => (
                    <button
                      key={r}
                      type="button"
                      onClick={() => setPrevalencePct(r)}
                      className="px-2.5 py-1 rounded-[8px] border font-medium cursor-pointer transition-colors duration-150"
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

                <div className="inline-flex items-center gap-1.5 text-[13px]">
                  <span style={{ color: "var(--ink-muted)" }}>准确率</span>
                  {([95, 99] as const).map((a) => (
                    <button
                      key={a}
                      type="button"
                      onClick={() => setAccuracyPct(a)}
                      className="px-2.5 py-1 rounded-[8px] border font-medium cursor-pointer transition-colors duration-150"
                      style={{
                        backgroundColor: accuracyPct === a ? "var(--surface-subtle)" : "transparent",
                        borderColor: accuracyPct === a ? "var(--border-strong)" : "var(--border)",
                        color: accuracyPct === a ? "var(--ink)" : "var(--ink-secondary)",
                      }}
                    >
                      {a}%
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-12 gap-5 items-stretch">
              {/* Left: 100-dot population view (each dot = 10 people) */}
              <div
                className="md:col-span-6 rounded-[12px] border p-5 flex flex-col justify-between gap-3"
                style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
              >
                <div className="flex items-center justify-between text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                  <span>1000 人分布图（每格约 10 人）</span>
                  <span>共 {bayes.totalPos} 人测出阳性</span>
                </div>

                <div className="grid grid-cols-10 gap-1.5 py-1" aria-label={`1000人中真阳性${bayes.truePos}人，健康误报${bayes.falsePos}人`}>
                  {Array.from({ length: 100 }).map((_, idx) => {
                    const isTp = idx < bayes.tpCells;
                    const isFp = idx >= bayes.tpCells && idx < bayes.tpCells + bayes.fpCells;
                    return (
                      <span
                        key={idx}
                        className="h-3.5 rounded-[3px] transition-colors duration-200"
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

                <div className="flex items-center gap-4 flex-wrap text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="w-2.5 h-2.5 rounded-[2px]" style={{ backgroundColor: "var(--accent)" }} />
                    真生病且阳性：{bayes.truePos} 人
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="w-2.5 h-2.5 rounded-[2px]" style={{ backgroundColor: "var(--primary)" }} />
                    健康但误报：{bayes.falsePos} 人
                  </span>
                </div>
              </div>

              {/* Right: Posterior Probability Readout */}
              <div
                className="md:col-span-6 rounded-[12px] border p-5 flex flex-col justify-between gap-4"
                style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
              >
                <div className="text-[13px]" style={{ color: "var(--ink-secondary)" }}>
                  拿到「阳性」报告后，真正生病的概率
                </div>

                <div className="flex items-baseline gap-3">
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

                <div className="space-y-2.5">
                  <div className="h-3 w-full rounded-full overflow-hidden flex" style={{ backgroundColor: "var(--border)" }}>
                    <div
                      className="h-full transition-all duration-300"
                      style={{ width: `${bayes.posteriorPct}%`, backgroundColor: "var(--accent)" }}
                    />
                    <div
                      className="h-full transition-all duration-300"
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

            <CoachCallout text={bayes.coachText} />
          </div>
        )}

        {tab === "matrix" && (
          <div key="vis-matrix" className="panel-enter flex flex-col gap-5">
            <div>
              <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                易混概念边界矩阵（点击任意象限，看教练怎么拆开类比）
              </h3>
              <p className="mt-1 mb-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                面对专业课里名字很像的概念，拆成两个正交维度并排对照，避免死记硬背。
              </p>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-12 gap-5 items-stretch">
              <div className="md:col-span-6 grid grid-cols-2 gap-3">
                {QUADRANTS.map((q) => {
                  const selected = q.key === quadrant;
                  return (
                    <button
                      key={q.key}
                      type="button"
                      onClick={() => setQuadrant(q.key)}
                      className="rounded-[12px] border p-4 text-left cursor-pointer transition-[border-color,background-color] duration-150 flex flex-col justify-between gap-2"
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

              <div
                className="md:col-span-6 rounded-[12px] border p-5 flex flex-col justify-between gap-3"
                style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
              >
                <div>
                  <div className="text-[15px] font-semibold" style={{ color: "var(--ink)" }}>
                    {currentQ.title}
                  </div>
                  <p className="mt-2.5 mb-0 text-[14px]" style={{ color: "var(--ink)" }}>
                    <strong>生活类比：</strong>
                    {currentQ.analogy}
                  </p>
                  <p className="mt-2 mb-0 text-[14px]" style={{ color: "var(--ink-secondary)" }}>
                    <strong>对应机制：</strong>
                    {currentQ.example}
                  </p>
                </div>
              </div>
            </div>

            <CoachCallout text={currentQ.coachPoint} />
          </div>
        )}
      </div>
    </section>
  );
}
