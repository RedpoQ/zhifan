import { useRef, useState } from "react";
import { RotateCcw, Sparkles } from "lucide-react";
import { DemoTabPanel, DemoTabs } from "./DemoTabs";

const VIEWS = [
  { key: "front", label: "正面光斑" },
  { key: "side", label: "为什么会变？" },
  { key: "match", label: "找同样大的光斑" },
] as const;

type View = (typeof VIEWS)[number]["key"];

const START_DISTANCE = 1;
const START_WIDTH = 24;
const MIN_DISTANCE = 0.75;
const MAX_DISTANCE = 3;
const MIN_WIDTH = 10;
const MAX_WIDTH = 40;

// Width is the radius in centimetres at a wall 1 m away, not an angle.
// The wall is perpendicular to the beam axis. All three views use this model.
function measure(distance: number, width: number) {
  const halfAngle = Math.atan(width / 100);
  const radius = distance * Math.tan(halfAngle);
  return { halfAngle, radius, diameter: 2 * radius, area: Math.PI * radius ** 2 };
}

const reference = measure(START_DISTANCE, START_WIDTH);
const short = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const spots = "flashlight-views";

function FrontView({ radius }: { radius: number }) {
  const center = { x: 180, y: 90 };
  // 1.2 m maximum radius × 64 drawing units per metre = 76.8, safely inside the frame.
  const scale = 64;

  return (
    <svg viewBox="0 0 360 180" aria-hidden="true">
      <path d="M164 90h32m-16-16v32" className="light-lab-axis" />
      <circle cx={center.x} cy={center.y} r={radius * scale} className="light-lab-spot" />
      <circle cx={center.x} cy={center.y} r={reference.radius * scale} className="light-lab-reference" />
      <circle cx={center.x} cy={center.y} r="2.2" className="light-lab-point" />
    </svg>
  );
}

function SideView({ distance, radius }: { distance: number; radius: number }) {
  const start = 83;
  const center = 79;
  const scale = 60;
  const wall = start + distance * scale;
  const edge = radius * scale;
  const oldEdge = reference.radius * scale;
  const oldWall = start + START_DISTANCE * scale;

  return (
    <svg viewBox="0 0 360 180" aria-hidden="true">
      <path d={`M${start} ${center} L${wall} ${center - edge} V${center + edge} Z`} className="light-lab-beam" />
      <path d={`M${start} ${center} L${oldWall} ${center - oldEdge} V${center + oldEdge} Z`} className="light-lab-reference" />
      <path d={`M${start} ${center} H${wall} M${start} 154 V160 M${wall} 154 V160 M${start} 157 H${wall}`} className="light-lab-axis" />
      <path d={`M${wall} 9V151`} className="light-lab-wall" />
      <path d={`M${wall} ${center - edge} V${center + edge}`} className="light-lab-wall-lit" />
      <path d="M51 72h20l12-5v24l-12-5H51z" className="light-lab-flashlight" />
      <text x="48" y="105" className="light-lab-chart-label">手电筒</text>
      <text x={wall + 8} y="20" className="light-lab-chart-label">墙</text>
      <text x={(start + wall) / 2} y="176" textAnchor="middle" className="light-lab-chart-label">
        离墙 {short.format(distance)} 米
      </text>
    </svg>
  );
}

function MatchView({ distance, width, matched }: { distance: number; width: number; matched: boolean }) {
  const left = 56;
  const right = 325;
  const top = 17;
  const bottom = 141;
  const x = (step: number) => left + ((right - left) * (step - MIN_DISTANCE)) / (MAX_DISTANCE - MIN_DISTANCE);
  const y = (opening: number) => bottom - ((bottom - top) * (opening - MIN_WIDTH)) / (MAX_WIDTH - MIN_WIDTH);
  const xTicks = [1, 2, 3];
  // For the same radius, tan(half angle) = radius / distance. The slider measures
  // that slope in cm per metre, so the target curve is width = radius * 100 / distance.
  const target = reference.radius * 100;
  const from = Math.max(MIN_DISTANCE, target / MAX_WIDTH);
  const to = Math.min(MAX_DISTANCE, target / MIN_WIDTH);
  const curve = Array.from({ length: 50 }, (_, i) => {
    const d = from + ((to - from) * i) / 49;
    return `${i === 0 ? "M" : "L"}${x(d)} ${y(target / d)}`;
  }).join(" ");

  return (
    <svg viewBox="0 0 360 180" aria-hidden="true">
      <rect x={left} y={top} width={right - left} height={bottom - top} className="light-lab-plot" />
      <path d={`M${left} ${y(25)}H${right}`} className="light-lab-grid" />
      {xTicks.map((n) => (
        <g key={n}>
          <path d={`M${x(n)} ${top}V${bottom}`} className="light-lab-grid" />
          <text x={x(n)} y="157" textAnchor="middle" className="light-lab-chart-label">
            {n}
          </text>
        </g>
      ))}
      <text x="44" y="22" textAnchor="end" className="light-lab-chart-label">宽</text>
      <text x="44" y="143" textAnchor="end" className="light-lab-chart-label">窄</text>
      <text x={right} y="173" textAnchor="end" className="light-lab-chart-label">离墙距离（米）</text>
      <path d={curve} className="light-lab-match-line" />
      <line x1={x(distance)} y1={y(width)} x2={x(distance)} y2={bottom} className="light-lab-projection" />
      <line x1={left} y1={y(width)} x2={x(distance)} y2={y(width)} className="light-lab-projection" />
      <circle
        cx={x(distance)}
        cy={y(width)}
        r={matched ? 6 : 5}
        className="light-lab-match-marker"
        style={matched ? { fill: "var(--verified)" } : undefined}
      />
    </svg>
  );
}

export function FlashlightLab() {
  const [distance, setDistance] = useState(START_DISTANCE);
  const [width, setWidth] = useState(START_WIDTH);
  const [view, setView] = useState<View>("front");

  const reading = measure(distance, width);
  const ratio = reading.area / reference.area;
  const widthLabel = width <= 19 ? "偏窄" : width >= 29 ? "偏宽" : "适中";
  const isInitial = distance === START_DISTANCE && width === START_WIDTH;
  const match = Math.abs(ratio - 1) < 0.025;

  let coachText = "";
  if (isInitial) {
    coachText =
      "先把距离调到 2 米，再试试收窄光束。能让光斑回到原来的大小吗？";
  } else if (match) {
    coachText = `你刚刚找到了一组等价组合：离墙 ${short.format(distance)} 米、同时把光束调成「${widthLabel}」，两个变化正好抵消，光斑面积回到最初大小。所以离墙越远，并不一定光斑更大。`;
  } else if (view === "match") {
    coachText =
      ratio > 1
        ? `现在圆点落在蓝线上方（面积是最初的 ${short.format(ratio)} 倍）。试着把光束再收窄一点，让圆点落回蓝线上。`
        : `现在圆点落在蓝线下方（面积只有最初的 ${short.format(ratio)} 倍）。试着把光束调宽，或离墙再远一点，让圆点回到蓝线上。`;
  } else if (distance > START_DISTANCE && width === START_WIDTH) {
    coachText = `光束宽窄没变、离墙拉到 ${short.format(distance)} 米时，直径跟着变大 ${short.format(distance)} 倍，但面积按平方放大到了 ${short.format(ratio)} 倍——这就是为什么感觉光一下子散开很多。`;
  } else if (view === "side") {
    coachText = `看侧面的张开扇形：离墙距离和光束宽窄共同决定墙上的光斑直径。把距离拉远的同时收窄光束，就能得到同样大小的光斑。`;
  } else {
    coachText = `当前光斑面积是最初的 ${short.format(ratio)} 倍。切到「为什么会变？」能直接看到光束张开的几何关系，切到「找同样大的光斑」能看到所有等价组合。`;
  }

  return (
    <div className="light-lab">
      <div className="light-lab-question">
        <h3 className="m-0 text-[16px] font-semibold" style={{ color: "var(--ink)" }}>
          手电筒照墙，光斑能变多大？
        </h3>
        <p className="mt-1 mb-0 text-[14px]" style={{ color: "var(--ink-muted)" }}>
          离墙远一点，光斑就一定更大吗？调节离墙距离和光束宽窄，再用三个视角看同一件事。
        </p>
      </div>

      <DemoTabs
        scope={spots}
        label="光斑观察视角"
        items={VIEWS}
        selected={view}
        onSelect={setView}
        className="light-lab-tabs mt-3"
      />

      <div className="light-lab-body">
        <div className="light-lab-observation">
          {VIEWS.map(({ key }) => (
            <DemoTabPanel key={key} scope={spots} tab={key} active={key === view}>
              <div className="light-lab-stage">
                {key === "front" && <FrontView radius={reading.radius} />}
                {key === "side" && <SideView distance={distance} radius={reading.radius} />}
                {key === "match" && <MatchView distance={distance} width={width} matched={!isInitial && match} />}
              </div>
              <p className="light-lab-legend">
                {key === "front" && <>虚线是最初的光斑，实线是现在的。</>}
                {key === "side" && <>光束像张开的扇子。宽窄不变时，离墙越远，照到的圆越大。</>}
                {key === "match" && <>试着把距离调到 2 米，再收窄光束，让圆点回到蓝线上。</>}
              </p>
            </DemoTabPanel>
          ))}
        </div>

        <div className="light-lab-controls">
          <div className="light-lab-range">
            <label htmlFor="flashlight-distance">离墙距离</label>
            <span className="light-lab-value">{short.format(distance)} 米</span>
            <input
              id="flashlight-distance"
              type="range"
              min={MIN_DISTANCE}
              max={MAX_DISTANCE}
              step={0.25}
              value={distance}
              aria-valuetext={`${short.format(distance)} 米`}
              onChange={(event) => setDistance(event.currentTarget.valueAsNumber)}
            />
            <span className="light-lab-end" aria-hidden="true">近</span>
            <span className="light-lab-end" aria-hidden="true">远</span>
          </div>

          <div className="light-lab-range">
            <label htmlFor="flashlight-width">光束宽窄</label>
            <span className="light-lab-value">{widthLabel}</span>
            <input
              id="flashlight-width"
              type="range"
              min={MIN_WIDTH}
              max={MAX_WIDTH}
              step={1}
              value={width}
              aria-valuetext={`${widthLabel}，离墙 1 米时光斑直径 ${2 * width} 厘米`}
              onChange={(event) => setWidth(event.currentTarget.valueAsNumber)}
            />
            <span className="light-lab-end" aria-hidden="true">窄</span>
            <span className="light-lab-end" aria-hidden="true">宽</span>
          </div>

          <button
            type="button"
            className="light-lab-reset"
            onClick={() => {
              setDistance(START_DISTANCE);
              setWidth(START_WIDTH);
            }}
          >
            <RotateCcw size={14} aria-hidden="true" /> 恢复初始设置
          </button>
        </div>
      </div>

      <div className="light-lab-result mt-4" aria-live="polite" aria-atomic="true">
        <div>
          <span>直径</span>
          <strong>
            {short.format(reading.diameter * 100)} <small>厘米</small>
          </strong>
        </div>
        <div>
          <span>照亮面积</span>
          <strong>
            {short.format(reading.area * 1e4)} <small>平方厘米</small>
          </strong>
        </div>
        <p className="font-medium" style={{ color: match ? "var(--verified)" : "var(--ink)" }}>
          {match ? "和最初一样大" : `面积是最初的 ${short.format(ratio)} 倍`}
        </p>
      </div>

      <div
        className="mt-4 rounded-[12px] border px-4 py-3.5 flex items-start gap-3"
        style={{
          backgroundColor: "var(--surface-subtle)",
          borderColor: "var(--border)",
          borderLeftWidth: "3px",
          borderLeftColor: !isInitial && match ? "var(--verified)" : "var(--primary)",
        }}
      >
        <Sparkles
          className="w-4 h-4 shrink-0 mt-1"
          style={{ color: !isInitial && match ? "var(--verified)" : "var(--primary)" }}
          aria-hidden="true"
        />
        <p className="m-0 text-[14px] leading-[1.6]" style={{ color: "var(--ink)" }}>
          <strong
            className="font-semibold mr-1.5"
            style={{ color: !isInitial && match ? "var(--verified)" : "var(--primary)" }}
          >
            教练点破
          </strong>
          {coachText}
        </p>
      </div>

      <details className="light-lab-note">
        <summary>图是怎么算的？</summary>
        <p>
          这里假设光束是圆锥形，墙与光束中心线垂直，不比较亮度。半角是中心线到光束外沿的夹角，现在约为{" "}
          {short.format((reading.halfAngle * 180) / Math.PI)}°。光斑半径＝离墙距离 × tan(半角)，直径是半径的两倍，面积＝π ×
          半径²。同样的光束在两倍远的墙上，直径翻倍，面积变成四倍。
        </p>
      </details>
    </div>
  );
}

export function FlashlightQuiz() {
  const [target, setTarget] = useState(2);
  const [choice, setChoice] = useState<number | null>(null);
  const prompt = useRef<HTMLHeadingElement>(null);
  const distance = choice === null ? START_DISTANCE : target;
  const reading = measure(distance, START_WIDTH);
  const ratio = Math.round(reading.area / reference.area);
  const options = target === 2 ? [1, 2, 4] : [3, 6, 9];
  const answered = choice !== null;
  const correct = choice === ratio;

  let feedback = "再看一眼光斑的宽和高。";
  if (correct) feedback = `答对了，面积是原来的 ${ratio} 倍。`;
  else if (choice === target) feedback = `${target} 倍只是直径的变化，面积按平方放大。`;
  else if (choice === 6) feedback = "6 倍是把 3×2 当成了 3×3。";
  else if (choice === 1) feedback = "角度没变，但离墙变远后光斑已经张开了。";

  return (
    <div className="p-4 sm:px-8 sm:py-6">
      <div className="flex items-baseline justify-between gap-3">
        <h2 ref={prompt} tabIndex={-1} className="m-0 text-[18px] sm:text-[21px] font-bold leading-snug">
          <span className="inline-block">离墙距离从 1 米变为 {target} 米，</span>
          <span className="inline-block">光斑面积变成几倍？</span>
        </h2>
        <span className="shrink-0 text-[13px] font-medium tabular-nums" style={{ color: "var(--ink-muted)" }}>
          {target === 2 ? "1 / 2" : "2 / 2"}
        </span>
      </div>
      <p className="mt-1 mb-0 text-[14px] text-[var(--ink-secondary)]">手电筒正对墙面，光束角度不变。直接点一个答案试试：</p>
      <div className="quiz-figure" role="img" aria-label={`离墙 ${distance} 米，光斑直径 ${short.format(reading.diameter * 100)} 厘米`}>
        <div>
          <svg viewBox="0 0 300 144" aria-hidden="true">
            <path d="M12 71H283" className="light-lab-axis" strokeDasharray="4 4" />
            <path d="M65 71L134 54.44V87.56Z" className="light-lab-beam" style={{transformOrigin:"65px 71px", transform:`scale(${distance})`}} />
            <path d="M7 61H42L56 54H65V88H56L42 81H7Z" className="light-lab-flashlight" />
            <path d="M14 64V78M19 64V78M24 64V78M59 55V87" stroke="var(--surface)" opacity=".55" strokeWidth="2" />
            <path d="M134 12V130" className="light-lab-reference" />
            <g style={{transform:`translateX(${69 * (distance - 1)}px)`}}>
              <path d="M134 12V130" className="light-lab-wall" />
              <path d="M134 54.44V87.56" className="light-lab-wall-lit" style={{transformOrigin:"134px 71px", transform:`scaleY(${distance})`}} />
            </g>
          </svg>
          离墙 <strong>{distance} 米</strong>
        </div>
        <div className="border-l">
          <svg viewBox="0 0 140 144" aria-hidden="true">
            <circle cx="70" cy="71" r="19" className="light-lab-spot" style={{transformOrigin:"70px 71px", transform:`scale(${distance})`}} />
            <circle cx="70" cy="71" r="19" className="light-lab-reference" />
            <path d="M51 71H89" stroke="var(--primary)" style={{transformOrigin:"70px 71px", transform:`scaleX(${distance})`}} />
            <circle cx="70" cy="71" r="2" fill="var(--primary)" />
          </svg>
          直径 <strong>{short.format(reading.diameter * 100)} 厘米</strong>
        </div>
      </div>

      <div className="grid grid-cols-3 gap-2 sm:gap-4">
        {options.map((value) => {
          const isPicked = choice === value;
          const isRight = value === ratio;
          const showRight = answered && isRight;
          const showWrong = answered && isPicked && !isRight;
          return (
            <button
              key={value}
              type="button"
              disabled={answered}
              aria-pressed={isPicked}
              aria-label={
                showWrong
                  ? `你选择了 ${value === 1 ? "不变" : `${value} 倍`}，回答有误`
                  : showRight && answered
                    ? `${value === 1 ? "不变" : `${value} 倍`}，正确答案`
                    : undefined
              }
              className="min-h-[44px] rounded-[10px] border font-semibold whitespace-nowrap transition-colors duration-150 cursor-pointer disabled:cursor-default"
              style={{
                borderColor: showRight
                  ? "var(--verified)"
                  : showWrong
                    ? "var(--accent)"
                    : "var(--border-strong)",
                backgroundColor: showRight || showWrong ? "var(--surface-subtle)" : "var(--surface)",
                color: showRight
                  ? "var(--verified)"
                  : showWrong
                    ? "var(--accent)"
                    : answered
                      ? "var(--ink-muted)"
                      : "var(--primary)",
                opacity: answered && !showRight && !showWrong ? 0.55 : 1,
              }}
              onClick={() => setChoice(value)}
            >
              {value === 1 ? "不变" : `${value} 倍`}
              {showWrong ? " ✗" : showRight && answered ? " ✓" : ""}
            </button>
          );
        })}
      </div>

      <div aria-live="polite" aria-atomic="true">
        {answered && (
          <div
            className="panel-enter mt-4 rounded-[12px] border px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
            style={{
              backgroundColor: "var(--surface-subtle)",
              borderColor: "var(--border)",
              borderLeftWidth: "3px",
              borderLeftColor: correct ? "var(--verified)" : "var(--accent)",
            }}
          >
            <div>
              <strong className="text-[14px]" style={{ color: correct ? "var(--verified)" : "var(--accent)" }}>
                {feedback}
              </strong>
              <p className="mt-0.5 mb-0 text-[14px] text-[var(--ink-secondary)]">
                {correct ? "虚线圈是原来的光斑。" : ""}宽和高都变成原来的 {target} 倍，面积是 {target} × {target} = {ratio} 倍。
              </p>
            </div>
            <button
              type="button"
              className="cta-primary shrink-0 cursor-pointer min-h-[40px] rounded-[10px] px-4 text-[14px] font-semibold"
              onClick={() => {
                setTarget(target === 2 ? 3 : 2);
                setChoice(null);
                prompt.current?.focus({ preventScroll: true });
              }}
            >
              {target === 2 ? "再试一题" : "重新试答"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
