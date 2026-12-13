import { useMemo, useRef, useState, type KeyboardEvent } from "react";
import { ChevronLeft, ChevronRight, RotateCcw } from "lucide-react";

type VisualTab = "gradient" | "lru" | "matrix";

const VISUAL_TABS: { key: VisualTab; label: string }[] = [
  { key: "gradient", label: "参数动态模拟" },
  { key: "lru", label: "过程单步推演" },
  { key: "matrix", label: "概念边界矩阵" },
];

// --- Demo 2: Precomputed LRU Cache Step-by-Step Trace (capacity = 3) ---
interface LruFrame {
  access: string;
  cache: string[];
  hit: boolean;
  evicted: string | null;
  note: string;
}

const LRU_FRAMES: LruFrame[] = [
  { access: "A", cache: ["A"], hit: false, evicted: null, note: "首次访问 A：未命中，载入缓存队首。" },
  { access: "B", cache: ["B", "A"], hit: false, evicted: null, note: "访问 B：未命中，放入队首，A 后移一位。" },
  { access: "C", cache: ["C", "B", "A"], hit: false, evicted: null, note: "访问 C：未命中，缓存达到容量上限 3。" },
  { access: "A", cache: ["A", "C", "B"], hit: true, evicted: null, note: "再次访问 A：命中缓存，A 被提到最左侧，B 变为最久未用。" },
  { access: "D", cache: ["D", "A", "C"], hit: false, evicted: "B", note: "访问 D：容量已满，淘汰最右侧最久未用的 B，载入 D。" },
  { access: "B", cache: ["B", "D", "A"], hit: false, evicted: "C", note: "重新访问 B：因刚才已被淘汰触发缺页，淘汰 C 并重新载入 B。" },
];

// --- Demo 3: 2x2 Concept Boundary Matrix ---
type QuadrantKey = "sb" | "sn" | "an" | "ab";

interface QuadrantItem {
  key: QuadrantKey;
  title: string;
  tag: string;
  analogy: string;
  example: string;
  boundary: string;
}

const QUADRANTS: QuadrantItem[] = [
  {
    key: "sb",
    title: "同步 + 阻塞",
    tag: "调用方原地干等",
    analogy: "烧水时一直站在水壶旁盯着，水不开什么都不干。",
    example: "传统阻塞式 read()：数据未就绪时线程直接挂起。",
    boundary: "最容易混淆点：阻塞看的是「线程能不能切走」，同步看的是「结果由谁主动拿」。",
  },
  {
    key: "sn",
    title: "同步 + 非阻塞",
    tag: "不等，但要自己反复问",
    analogy: "把水烧上后回桌看书，但每过一分钟都要起身看一眼水开没。",
    example: "O_NONBLOCK 轮询：没数据时立刻返回 EAGAIN，需业务层循环再查。",
    boundary: "容易答错点：非阻塞不等于异步，主动轮询依然属于同步。",
  },
  {
    key: "an",
    title: "异步 + 非阻塞",
    tag: "发起后不管，好了通知我",
    analogy: "用响笛水壶烧水，水开了自动鸣笛提醒你去倒水。",
    example: "Linux io_uring / 异步回调：内核搬完数据后再通知用户态。",
    boundary: "高并发系统的主力模式，减少无效等待与上下文切换。",
  },
  {
    key: "ab",
    title: "异步 + 阻塞（极少使用）",
    tag: "常见边界反例",
    analogy: "买了响笛水壶，却还是搬个板凳坐水壶边干等它响。",
    example: "发起异步任务后立刻调用 future.get() 原地阻塞等待结果。",
    boundary: "面试与考研高频辨析题：逻辑上可组合，但抵消了异步的吞吐优势。",
  },
];

export function InteractiveVisualsSection() {
  const [tab, setTab] = useState<VisualTab>("gradient");
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  // Demo 1 state: Learning rate eta
  const [eta, setEta] = useState<number>(0.28);

  // Demo 2 state: LRU step index
  const [lruStep, setLruStep] = useState<number>(4);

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

  // Compute gradient descent trajectory on L(x) = x^2 starting at x0 = -0.85
  const gd = useMemo(() => {
    const pts: { x: number; y: number }[] = [];
    let x = -0.85;
    for (let i = 0; i < 8; i++) {
      pts.push({ x, y: x * x });
      // Gradient of x^2 is 2x -> next = x - eta * 2x = x * (1 - 2*eta)
      x = x * (1 - 2 * eta);
      if (Math.abs(x) > 1.12) {
        pts.push({ x: Math.sign(x) * 1.12, y: 1.12 * 1.12 });
        break;
      }
    }

    const status =
      eta < 0.14
        ? {
            label: "步长过小 · 收敛缓慢",
            color: "var(--primary)",
            hint: "方向正确，但每次挪动太小，需要很多轮迭代才能接近谷底。",
          }
        : eta <= 0.505
          ? {
              label: "步长合适 · 单调稳步收敛",
              color: "var(--verified)",
              hint: "在 0 < η ≤ 0.5 区间内不跨过谷底，误差单调稳定下降（η = 0.5 时一步直达最低点）。",
            }
          : eta < 0.995
            ? {
                label: "步长偏大 · 过冲震荡但仍收敛",
                color: "var(--primary)",
                hint: "在 0.5 < η < 1.0 区间内会跨过谷底在两侧来回弹跳，但振幅逐步缩小，最终仍会收敛。",
              }
            : eta <= 1.005
              ? {
                  label: "临界值 η = 1.0 · 等幅震荡",
                  color: "var(--accent)",
                  hint: "恰好落在稳定临界点：每一步跳到对称高度，既不收敛也不发散。",
                }
              : {
                  label: "步长过大（η > 1.0）· 震荡发散",
                  color: "var(--accent)",
                  hint: "超过临界值后每一步都冲到对岸更高处，误差越更新越大，无法收敛。",
                };

    return { pts, status };
  }, [eta]);

  // Map math coords x in [-1.15, 1.15], y in [0, 1.35] to SVG 560x210
  const mapX = (x: number) => 280 + (x / 1.15) * 230;
  const mapY = (y: number) => 186 - (y / 1.32) * 158;

  const curvePath = useMemo(() => {
    const d: string[] = [];
    for (let i = -46; i <= 46; i++) {
      const x = (i / 46) * 1.12;
      const sx = mapX(x).toFixed(1);
      const sy = mapY(x * x).toFixed(1);
      d.push(`${i === -46 ? "M" : "L"}${sx} ${sy}`);
    }
    return d.join(" ");
  }, []);

  const currentLru = LRU_FRAMES[lruStep];
  const currentQ = QUADRANTS.find((q) => q.key === quadrant) ?? QUADRANTS[1];

  return (
    <section
      id="visuals"
      className="mx-auto max-w-[1040px] px-5 sm:px-7 py-16 sm:py-24 border-t section-anchor"
      style={{ borderColor: "var(--border)" }}
    >
      <div className="flex flex-col md:flex-row md:items-end justify-between gap-6">
        <div className="max-w-[600px]">
          <h2
            className="m-0 font-bold tracking-[-0.025em] leading-[1.24] heading-balance"
            style={{ fontSize: "var(--text-heading)", color: "var(--ink)" }}
          >
            看不懂文字？直接画成能动手的图
          </h2>
          <p className="mt-3 mb-0 text-[16px]" style={{ color: "var(--ink-secondary)" }}>
            讲不清的抽象机制或易混边界，教练不只输出大段文字，而是生成可操作的交互图解。下面以三个常见难点为例，你可以直接上手试。
          </p>
        </div>

        <div
          role="tablist"
          aria-label="交互可视化形态"
          className="inline-grid grid-cols-3 sm:inline-flex p-1 rounded-[12px] border shrink-0"
          style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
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
                  backgroundColor: active ? "var(--surface)" : "transparent",
                  color: active ? "var(--ink)" : "var(--ink-secondary)",
                  boxShadow: active ? "0 1px 2px rgba(0, 0, 0, 0.08)" : "none",
                }}
              >
                {t.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Unified fixed-height interactive stage (zero layout jump) */}
      <div
        id={`visual-panel-${tab}`}
        role="tabpanel"
        aria-labelledby={`visual-tab-${tab}`}
        className="mt-8 rounded-[18px] border p-5 sm:p-8 min-h-[396px] flex flex-col justify-between"
        style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
        aria-live="polite"
      >
        {tab === "gradient" && (
          <div key="vis-gradient" className="panel-enter flex flex-col gap-6">
            <div className="flex items-baseline justify-between gap-4 flex-wrap">
              <div>
                <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                  梯度下降与学习率（拖动下方滑块实时观察收敛与发散）
                </h3>
                <p className="mt-1 mb-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                  {gd.status.hint}
                </p>
              </div>
              <span className="text-[14px] font-semibold shrink-0" style={{ color: gd.status.color }}>
                {gd.status.label}
              </span>
            </div>

            <div
              className="rounded-[12px] border px-3 py-2"
              style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
            >
              <svg viewBox="0 0 560 210" className="w-full h-auto block" role="img" aria-label="梯度下降学习率实时曲线图">
                {/* Subtle grid lines */}
                <line x1="40" y1="186" x2="520" y2="186" stroke="var(--border-strong)" strokeWidth="1.2" />
                <line x1="280" y1="22" x2="280" y2="186" stroke="var(--border-strong)" strokeWidth="1" strokeDasharray="4 4" />
                <text x="280" y="203" textAnchor="middle" fill="var(--ink-secondary)" fontSize="12.5" fontWeight="500">最优点 w*</text>

                {/* Loss parabola */}
                <path d={curvePath} fill="none" stroke="var(--ink-muted)" strokeWidth="2" />

                {/* Iteration path */}
                <path
                  d={gd.pts.map((pt, idx) => `${idx === 0 ? "M" : "L"}${mapX(pt.x).toFixed(1)} ${mapY(pt.y).toFixed(1)}`).join(" ")}
                  fill="none"
                  stroke={gd.status.color}
                  strokeWidth="2"
                  strokeDasharray="5 3"
                />

                {/* Step dots */}
                {gd.pts.map((pt, idx) => (
                  <g key={idx}>
                    <circle
                      cx={mapX(pt.x)}
                      cy={mapY(pt.y)}
                      r={idx === 0 ? 5.5 : 4.2}
                      fill={idx === 0 ? "var(--surface)" : gd.status.color}
                      stroke={gd.status.color}
                      strokeWidth="2"
                    />
                  </g>
                ))}
              </svg>
            </div>

            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <label className="flex items-center gap-4 flex-1 min-w-0">
                <span className="text-[14px] font-medium whitespace-nowrap" style={{ color: "var(--ink)" }}>
                  学习率 η = <strong>{eta.toFixed(2)}</strong>
                </span>
                <input
                  type="range"
                  min={0.06}
                  max={1.12}
                  step={0.02}
                  value={eta}
                  onChange={(e) => setEta(Number(e.target.value))}
                  className="flex-1 cursor-pointer"
                  style={{ accentColor: "var(--primary)" }}
                />
              </label>

              <div className="flex items-center gap-2 flex-wrap shrink-0">
                {[
                  { label: "太小 0.08", val: 0.08 },
                  { label: "稳步 0.28", val: 0.28 },
                  { label: "过冲 0.86", val: 0.86 },
                  { label: "临界 1.00", val: 1.0 },
                  { label: "发散 1.06", val: 1.06 },
                ].map((preset) => (
                  <button
                    key={preset.label}
                    type="button"
                    onClick={() => setEta(preset.val)}
                    className="px-2.5 py-1.5 rounded-[8px] border text-[13px] font-medium cursor-pointer transition-colors duration-150"
                    style={{
                      backgroundColor: Math.abs(eta - preset.val) < 0.015 ? "var(--surface-subtle)" : "transparent",
                      borderColor: Math.abs(eta - preset.val) < 0.015 ? "var(--border-strong)" : "var(--border)",
                      color: Math.abs(eta - preset.val) < 0.015 ? "var(--ink)" : "var(--ink-secondary)",
                    }}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}

        {tab === "lru" && (
          <div key="vis-lru" className="panel-enter flex flex-col gap-6">
            <div className="flex items-baseline justify-between gap-4 flex-wrap">
              <div>
                <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                  LRU 缓存淘汰单步推演（容量 = 3，点击下一步观察页面移位）
                </h3>
                <p className="mt-1 mb-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                  左侧为最近刚访问，右侧为最久未使用；容量满时优先淘汰最右侧。
                </p>
              </div>
              <span className="text-[14px] font-medium" style={{ color: "var(--ink-muted)" }}>
                第 {lruStep + 1} / {LRU_FRAMES.length} 步
              </span>
            </div>

            {/* Access sequence strip */}
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-[14px] mr-1" style={{ color: "var(--ink-muted)" }}>
                访问序列：
              </span>
              {LRU_FRAMES.map((frame, idx) => {
                const isCur = idx === lruStep;
                const isPast = idx < lruStep;
                return (
                  <button
                    key={`${frame.access}-${idx}`}
                    type="button"
                    onClick={() => setLruStep(idx)}
                    className="w-9 h-9 rounded-[8px] border text-[14px] font-semibold cursor-pointer transition-colors duration-150"
                    style={{
                      backgroundColor: isCur ? "var(--primary)" : isPast ? "var(--surface-subtle)" : "transparent",
                      borderColor: isCur ? "var(--primary)" : "var(--border)",
                      color: isCur ? "var(--on-primary)" : isPast ? "var(--ink)" : "var(--ink-muted)",
                    }}
                  >
                    {frame.access}
                  </button>
                );
              })}
            </div>

            {/* Cache Slots Visualization */}
            <div
              className="rounded-[12px] border p-5 flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-5"
              style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
            >
              <div className="grid grid-cols-3 gap-3 flex-1 max-w-[420px]">
                {[0, 1, 2].map((slotIdx) => {
                  const val = currentLru.cache[slotIdx];
                  const isNewest = slotIdx === 0 && Boolean(val);
                  return (
                    <div
                      key={slotIdx}
                      className="rounded-[10px] border p-4 text-center flex flex-col items-center justify-center min-h-[88px]"
                      style={{
                        backgroundColor: val ? "var(--surface)" : "transparent",
                        borderColor: isNewest ? "var(--primary)" : "var(--border)",
                        borderStyle: val ? "solid" : "dashed",
                      }}
                    >
                      <span className="text-[18px] font-bold" style={{ color: val ? "var(--ink)" : "var(--ink-muted)" }}>
                        {val ?? "空"}
                      </span>
                      <span className="mt-1 text-[13px]" style={{ color: isNewest ? "var(--primary)" : "var(--ink-secondary)" }}>
                        {slotIdx === 0 ? "最近访问" : slotIdx === 2 ? "最久未用" : "中间位"}
                      </span>
                    </div>
                  );
                })}
              </div>

              {currentLru.evicted && (
                <div
                  className="rounded-[10px] border px-4 py-3 text-center shrink-0"
                  style={{ backgroundColor: "var(--surface)", borderColor: "var(--accent)" }}
                >
                  <div className="text-[13px] font-medium" style={{ color: "var(--accent)" }}>
                    本步淘汰
                  </div>
                  <div className="text-[18px] font-bold mt-0.5" style={{ color: "var(--accent)" }}>
                    页 {currentLru.evicted}
                  </div>
                </div>
              )}
            </div>

            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <p className="m-0 text-[14px] font-medium" style={{ color: currentLru.hit ? "var(--verified)" : "var(--ink)" }}>
                {currentLru.note}
              </p>
              <div className="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  disabled={lruStep === 0}
                  onClick={() => setLruStep((s) => Math.max(0, s - 1))}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-[8px] border text-[14px] font-medium cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                  style={{ borderColor: "var(--border-strong)", color: "var(--ink)" }}
                >
                  <ChevronLeft className="w-4 h-4" />
                  <span>上一步</span>
                </button>
                <button
                  type="button"
                  disabled={lruStep === LRU_FRAMES.length - 1}
                  onClick={() => setLruStep((s) => Math.min(LRU_FRAMES.length - 1, s + 1))}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-[8px] text-[14px] font-medium cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                  style={{ backgroundColor: "var(--primary)", color: "var(--on-primary)" }}
                >
                  <span>下一步</span>
                  <ChevronRight className="w-4 h-4" />
                </button>
                <button
                  type="button"
                  onClick={() => setLruStep(0)}
                  aria-label="重置推演"
                  className="inline-flex items-center justify-center w-9 h-9 rounded-[8px] border cursor-pointer"
                  style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}
                >
                  <RotateCcw className="w-4 h-4" />
                </button>
              </div>
            </div>
          </div>
        )}

        {tab === "matrix" && (
          <div key="vis-matrix" className="panel-enter flex flex-col gap-5">
            <div>
              <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
                易混概念边界矩阵（点击任意象限查看类比与边界反例）
              </h3>
              <p className="mt-1 mb-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
                把「同步 / 异步」与「阻塞 / 非阻塞」拆到两个正交维度，5 秒分清教科书高频考点。
              </p>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-12 gap-5 items-stretch">
              <div className="md:col-span-7 grid grid-cols-2 gap-3">
                {QUADRANTS.map((q) => {
                  const selected = q.key === quadrant;
                  return (
                    <button
                      key={q.key}
                      type="button"
                      onClick={() => setQuadrant(q.key)}
                      className="text-left rounded-[12px] border p-4 cursor-pointer transition-[border-color,background-color] duration-150"
                      style={{
                        backgroundColor: selected ? "var(--surface-subtle)" : "var(--surface)",
                        borderColor: selected ? "var(--primary)" : "var(--border)",
                      }}
                    >
                      <div className="text-[15px] font-semibold" style={{ color: selected ? "var(--primary)" : "var(--ink)" }}>
                        {q.title}
                      </div>
                      <div className="mt-1 text-[13px]" style={{ color: "var(--ink-muted)" }}>
                        {q.tag}
                      </div>
                    </button>
                  );
                })}
              </div>

              <div
                className="md:col-span-5 rounded-[12px] border p-5 flex flex-col justify-between gap-3"
                style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
              >
                <div>
                  <div className="text-[14px] font-semibold" style={{ color: "var(--primary)" }}>
                    {currentQ.title}
                  </div>
                  <p className="mt-2 mb-0 text-[14px]" style={{ color: "var(--ink)" }}>
                    <strong>直观类比：</strong>
                    {currentQ.analogy}
                  </p>
                  <p className="mt-2 mb-0 text-[14px]" style={{ color: "var(--ink-secondary)" }}>
                    <strong>典型场景：</strong>
                    {currentQ.example}
                  </p>
                </div>
                <p className="m-0 pt-3 border-t text-[13px]" style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}>
                  {currentQ.boundary}
                </p>
              </div>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
