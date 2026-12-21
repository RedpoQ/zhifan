import { useId, useState, type KeyboardEvent } from "react";
import { ArrowRight, RotateCcw } from "lucide-react";

export type StepKey = "organize" | "understand" | "train" | "review";

const ORGANIZE_NODES = [
  {
    id: "n1",
    code: "01",
    title: "稀缺与选择",
    status: "上次答稳",
    tone: "var(--verified)",
    detail: "自己试答过一遍了 · 为后面「边际分析」和「机会成本」打底。",
  },
  {
    id: "n2",
    code: "02",
    title: "边际收益与成本",
    status: "前置概念 · 已读",
    tone: "var(--ink-secondary)",
    detail: "前置依赖：01 稀缺与选择 · 看过原文，随时能点开练一道。",
  },
  {
    id: "n3",
    code: "03",
    title: "沉没与机会成本",
    status: "学到这里 · 3 条摘录",
    tone: "var(--primary)",
    detail: "当前停在这里 · 挂着 3 条原文摘录和 1 条你写的笔记。",
  },
  {
    id: "n4",
    code: "04",
    title: "价格弹性与替代",
    status: "该再练一次",
    tone: "var(--accent)",
    detail: "上次把弹性和斜率搞混了 · 已经放进今天的提醒里。",
  },
] as const;

export function WorkflowVisual({
  step,
  onStepChange,
  highlightFromTrain = false,
  revised = false,
  onRevisedChange,
}: {
  step: StepKey;
  onStepChange?: (next: StepKey, fromTrain?: boolean) => void;
  highlightFromTrain?: boolean;
  revised?: boolean;
  onRevisedChange?: (next: boolean) => void;
}) {
  const uid = useId();
  const [selectedNode, setSelectedNode] = useState<string>("n3");
  const [localRevised, setLocalRevised] = useState(false);

  const isRevised = onRevisedChange ? revised : localRevised;
  const setRevised = (next: boolean) => {
    if (onRevisedChange) {
      onRevisedChange(next);
    } else {
      setLocalRevised(next);
    }
  };

  const handleNodeKey = (event: KeyboardEvent<SVGGElement>, id: string) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      setSelectedNode(id);
    }
  };

  const activeNode = ORGANIZE_NODES.find((n) => n.id === selectedNode) ?? ORGANIZE_NODES[2];
  const wfArrowId = `${uid}-wf-arrow`;
  const wfArrowPrimaryId = `${uid}-wf-arrow-primary`;
  const cfArrowId = `${uid}-cf-arrow`;
  const cfLoopId = `${uid}-cf-loop`;

  if (step === "organize") {
    return (
      <div className="flex flex-col gap-region">
        <div className="flex flex-wrap items-baseline justify-between gap-x-region gap-y-tight text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            知识结构图 · <span className="whitespace-nowrap">决策原则</span>
          </span>
          <span style={{ color: "var(--ink-muted)" }}>点击或回车查看单元状态</span>
        </div>

        {/* Interactive SVG Knowledge Dependency Graph (flat tinted surface, full keyboard & ARIA support) */}
        <div
          className="hidden sm:block rounded-[12px] p-region"
          style={{ backgroundColor: "var(--surface-subtle)" }}
        >
          <svg
            viewBox="0 0 560 156"
            className="w-full h-auto block"
            aria-label="经济学基础章节前置依赖结构图"
          >
            <defs>
              <marker id={wfArrowId} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--border-strong)" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
              <marker id={wfArrowPrimaryId} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--primary)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
            </defs>

            {/* Edges */}
            <path d="M126 52 H174" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd={`url(#${wfArrowId})`} />
            <path d="M312 52 H360" stroke="var(--primary)" strokeWidth="1.6" markerEnd={`url(#${wfArrowPrimaryId})`} />
            <path d="M243 80 V116 H360" fill="none" stroke="var(--border-strong)" strokeWidth="1.4" strokeDasharray="4 4" markerEnd={`url(#${wfArrowId})`} />

            {/* Node 1 */}
            <g
              className="wf-node cursor-pointer"
              role="button"
              tabIndex={0}
              aria-pressed={selectedNode === "n1"}
              aria-label="01 稀缺与选择：已有观察"
              onClick={() => setSelectedNode("n1")}
              onKeyDown={(event) => handleNodeKey(event, "n1")}
            >
              <rect
                x="8"
                y="24"
                width="118"
                height="56"
                rx="10"
                fill="var(--surface)"
                stroke={selectedNode === "n1" ? "var(--primary)" : "var(--border-strong)"}
                strokeWidth={selectedNode === "n1" ? "2" : "1.2"}
              />
              <text x="18" y="46" fill="var(--ink)" fontSize="13" fontWeight="600">01 稀缺与选择</text>
              <text x="18" y="66" fill="var(--verified)" fontSize="13">上次答稳</text>
            </g>

            {/* Node 2 */}
            <g
              className="wf-node cursor-pointer"
              role="button"
              tabIndex={0}
              aria-pressed={selectedNode === "n2"}
              aria-label="02 边际收益与成本：前置概念已读"
              onClick={() => setSelectedNode("n2")}
              onKeyDown={(event) => handleNodeKey(event, "n2")}
            >
              <rect
                x="178"
                y="24"
                width="134"
                height="56"
                rx="10"
                fill="var(--surface)"
                stroke={selectedNode === "n2" ? "var(--primary)" : "var(--border-strong)"}
                strokeWidth={selectedNode === "n2" ? "2" : "1.2"}
              />
              <text x="190" y="46" fill="var(--ink)" fontSize="13" fontWeight="600">02 边际分析</text>
              <text x="190" y="66" fill="var(--ink-secondary)" fontSize="13">前置 · 已读</text>
            </g>

            {/* Node 3 */}
            <g
              className="wf-node cursor-pointer"
              role="button"
              tabIndex={0}
              aria-pressed={selectedNode === "n3"}
              aria-label="03 沉没与机会成本：学到这里，3 条摘录"
              onClick={() => setSelectedNode("n3")}
              onKeyDown={(event) => handleNodeKey(event, "n3")}
            >
              <rect
                x="364"
                y="24"
                width="188"
                height="56"
                rx="10"
                fill="var(--surface)"
                stroke={selectedNode === "n3" ? "var(--primary)" : "var(--border-strong)"}
                strokeWidth={selectedNode === "n3" ? "2" : "1.2"}
              />
              <circle cx="378" cy="42" r="3.5" fill="var(--primary)" />
              <text x="388" y="46" fill="var(--ink)" fontSize="13" fontWeight="700">03 沉没与机会成本</text>
              <text x="378" y="66" fill="var(--primary)" fontSize="13" fontWeight="500">学到这里 · 3 摘录</text>
            </g>

            {/* Node 4 */}
            <g
              className="wf-node cursor-pointer"
              role="button"
              tabIndex={0}
              aria-pressed={selectedNode === "n4"}
              aria-label="04 价格弹性与替代：待复查"
              onClick={() => setSelectedNode("n4")}
              onKeyDown={(event) => handleNodeKey(event, "n4")}
            >
              <rect
                x="364"
                y="92"
                width="188"
                height="48"
                rx="10"
                fill="var(--surface)"
                stroke={selectedNode === "n4" ? "var(--accent)" : "var(--border-strong)"}
                strokeWidth={selectedNode === "n4" ? "2" : "1.2"}
              />
              <circle cx="378" cy="116" r="3.5" fill="var(--accent)" />
              <text x="388" y="120" fill="var(--ink)" fontSize="13" fontWeight="600">04 价格弹性</text>
              <text x="488" y="120" fill="var(--accent)" fontSize="13" fontWeight="500">待再试</text>
            </g>
          </svg>
        </div>

        <ol className="sm:hidden m-0 p-0 list-none space-y-inline text-[14px]">
          {ORGANIZE_NODES.map((node) => {
            const active = node.id === selectedNode;
            return (
              <li key={node.id}>
                <button
                  type="button"
                  aria-pressed={active}
                  onClick={() => setSelectedNode(node.id)}
                  className="w-full min-h-[44px] flex flex-wrap items-baseline justify-between gap-x-stack rounded-[10px] border p-stack text-left cursor-pointer"
                  style={{
                    borderColor: active ? "var(--primary)" : "var(--border)",
                    backgroundColor: active ? "var(--surface-subtle)" : "var(--surface)",
                  }}
                >
                  <strong style={{ color: "var(--ink)" }}>
                    {node.code}　{node.title}
                  </strong>
                  <span style={{ color: node.tone }}>{node.status}</span>
                </button>
              </li>
            );
          })}
        </ol>

        <div className="flex items-center justify-between gap-region text-[14px]" style={{ color: "var(--ink-secondary)" }}>
          <span>{activeNode.detail}</span>
          <span className="shrink-0 font-medium" style={{ color: "var(--verified)" }}>
            本机阅读
          </span>
        </div>
      </div>
    );
  }

  if (step === "understand") {
    return (
      <div className="flex flex-col gap-region">
        <div className="flex flex-wrap items-baseline justify-between gap-x-region gap-y-tight text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            概念流程图 · 理性止损怎么判
          </span>
          <span style={{ color: "var(--ink-muted)" }}>教材第 2 章 · 互动图解示意</span>
        </div>

        {/* Visual Concept Flow Diagram */}
        <div
          className="hidden sm:block rounded-[12px] p-region"
          style={{ backgroundColor: "var(--surface-subtle)" }}
        >
          <svg
            viewBox="0 0 560 124"
            className="w-full h-auto block"
            role="img"
            aria-label="划掉沉没成本并比较机会成本的概念流程图"
          >
            <defs>
              <marker id={cfArrowId} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--border-strong)" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
              <marker id={cfLoopId} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--primary)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
            </defs>

            <rect x="6" y="16" width="106" height="44" rx="9" fill="var(--surface)" stroke="var(--border)" strokeWidth="1.2" />
            <text x="59" y="42" textAnchor="middle" fill="var(--ink)" fontSize="13" fontWeight="600">面临新决定</text>

            <path d="M112 38 H142" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd={`url(#${cfArrowId})`} />

            <rect x="146" y="16" width="122" height="44" rx="9" fill="var(--surface)" stroke="var(--border)" strokeWidth="1.2" />
            <text x="207" y="42" textAnchor="middle" fill="var(--ink)" fontSize="13" fontWeight="600">划掉退不回成本</text>

            <path d="M268 38 H298" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd={`url(#${cfArrowId})`} />

            <rect x="302" y="16" width="116" height="44" rx="9" fill="var(--surface)" stroke="var(--border)" strokeWidth="1.2" />
            <text x="360" y="42" textAnchor="middle" fill="var(--ink)" fontSize="13" fontWeight="600">对比最好替代</text>

            <path d="M418 38 H448" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd={`url(#${cfArrowId})`} />

            <rect x="452" y="16" width="102" height="44" rx="9" fill="var(--surface)" stroke="var(--primary)" strokeWidth="1.6" />
            <text x="503" y="42" textAnchor="middle" fill="var(--primary)" fontSize="13" fontWeight="700">继续或止损</text>

            {/* Feedback return loop */}
            <path
              d="M503 60 V96 H59 V64"
              fill="none"
              stroke="var(--primary)"
              strokeWidth="1.5"
              strokeDasharray="5 4"
              markerEnd={`url(#${cfLoopId})`}
            />
            <rect x="172" y="83" width="222" height="26" rx="6" fill="var(--surface)" stroke="var(--border)" strokeWidth="1" />
            <text x="283" y="100" textAnchor="middle" fill="var(--primary)" fontSize="13" fontWeight="600">
              关键：只比较未来增量得失
            </text>
          </svg>
        </div>

        <ol className="sm:hidden list-decimal list-inside space-y-inline rounded-[12px] bg-[var(--surface-subtle)] p-region text-[14px]">
          <li>面临「要不要继续」的新决定</li>
          <li>划掉已经退不回的时间或钱（沉没成本）</li>
          <li>对比接下来最好的替代方案（机会成本）</li>
          <li className="font-semibold" style={{ color: "var(--primary)" }}>只按未来增量得失决定继续或止损</li>
        </ol>

        {/* Paired confirmed personal note (flat divider instead of nested bordered card) */}
        <div className="pt-region border-t" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center justify-between gap-stack text-[14px] mb-tight">
            <span className="font-semibold" style={{ color: "var(--verified)" }}>
              我确认的笔记
            </span>
            <span style={{ color: "var(--ink-muted)" }}>用自己的话复述</span>
          </div>
          <p className="m-0 text-[14px]" style={{ color: "var(--ink-secondary)" }}>
            退不回的钱不管怎么选都已经花了。真正要算的，是「接下来这段时间干什么更值」。
          </p>
        </div>
      </div>
    );
  }

  if (step === "train") {
    return (
      <div className="flex flex-col gap-region">
        <div className="flex flex-wrap items-baseline justify-between gap-x-region gap-y-tight text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            小测 · 先别翻原文
          </span>
          <span style={{ color: "var(--ink-muted)" }}>先自己写一句</span>
        </div>

        <div
          className="rounded-[12px] p-region flex flex-col gap-stack"
          style={{ backgroundColor: "var(--surface-subtle)" }}
        >
          <p className="m-0 text-[15px] font-medium" style={{ color: "var(--ink)" }}>
            题目：花 60 元买了电影票，开场 20 分钟发现非常难看，决定要不要离场时该做哪两个判断？
          </p>
          <p className="m-0 pt-stack border-t text-[14px]" style={{ borderColor: "var(--border)", color: "var(--ink-secondary)" }}>
            {isRevised ? (
              <>
                改完的回答：先<strong style={{ color: "var(--ink)" }}>划掉已退不回的 60 元（沉没成本）</strong>，再对比接下来「继续看」和「提前走去做另一件更有价值的事」（机会成本）。
              </>
            ) : (
              "我的回答：看继续看下去还能获得多少乐趣，但 60 元已经花了，走掉太亏，能忍就坐完吧。"
            )}
          </p>
        </div>

        <div
          className="rounded-[12px] border p-region flex flex-col gap-inline"
          style={{
            backgroundColor: isRevised
              ? "color-mix(in srgb, var(--verified) 7%, var(--surface))"
              : "color-mix(in srgb, var(--accent) 6%, var(--surface))",
            borderColor: isRevised
              ? "color-mix(in srgb, var(--verified) 30%, var(--border))"
              : "color-mix(in srgb, var(--accent) 30%, var(--border))",
          }}
        >
          <div className="flex items-center justify-between gap-stack text-[14px]">
            <span className="font-semibold" style={{ color: isRevised ? "var(--verified)" : "var(--accent)" }}>
              {isRevised ? "这次想明白了 · 已记下来" : "这一步想偏了"}
            </span>
            <span className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
              Agent 点评示意
            </span>
          </div>
          <p className="m-0 text-[14px]" style={{ color: "var(--ink)" }}>
            {isRevised ? (
              <>
                <strong>划掉沉没成本</strong>和<strong>对比机会成本</strong>都抓住了。这道题这次就算过关，过阵子再顺手让你过一遍。
              </>
            ) : (
              <>
                你算了后面的体验，但把 60 元也算进了决定。票钱属于退不回的<strong>沉没成本</strong>，真正该比的是留下来和提前走的<strong>机会成本</strong>。
              </>
            )}
          </p>
          <div
            className="pt-stack border-t flex flex-wrap items-center justify-between gap-stack text-[13px]"
            style={{ borderColor: "var(--border)" }}
          >
            <button
              type="button"
              onClick={() => setRevised(!isRevised)}
              className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] font-semibold cursor-pointer hover:underline bg-transparent border-0 p-0"
              style={{ color: isRevised ? "var(--ink-secondary)" : "var(--primary)" }}
            >
              {isRevised ? (
                <>
                  <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>切回刚才的错答</span>
                </>
              ) : (
                <>
                  <span>改掉这一步，看看 Agent 怎么回应</span>
                  <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
                </>
              )}
            </button>
            {onStepChange && (
              <button
                type="button"
                onClick={() => onStepChange("review", true)}
                className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] font-medium cursor-pointer hover:underline bg-transparent border-0 p-0"
                style={{ color: "var(--ink-secondary)" }}
              >
                <span>看它怎么安排下次复习</span>
                <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }

  // review (synced with train revised state, neutral observation terminology matching TodayDeskPage)
  const observedCount = isRevised ? 10 : 9;
  const pendingCount = 2;
  const weakCount = isRevised ? 0 : 1;

  return (
    <div className="flex flex-col gap-group">
      <div className="flex flex-col gap-inline">
        <div className="flex items-baseline justify-between gap-region text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            这周的进度 · 决策原则
          </span>
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            {observedCount} / 12 答稳过
          </span>
        </div>
        <div
          className="h-2 w-full rounded-full overflow-hidden flex gap-tight"
          style={{ backgroundColor: "var(--surface-subtle)" }}
          role="img"
          aria-label={`答稳过 ${observedCount} 项，还得巩固 ${pendingCount} 项，上次想偏 ${weakCount} 项`}
        >
          <span className="h-full rounded-l-full transition-[width] duration-300" style={{ width: `${(observedCount / 12) * 100}%`, backgroundColor: "var(--verified)" }} />
          <span className={`h-full transition-[width] duration-300 ${weakCount === 0 ? "rounded-r-full" : ""}`} style={{ width: `${(pendingCount / 12) * 100}%`, backgroundColor: "var(--primary)" }} />
          {weakCount > 0 && (
            <span className="h-full rounded-r-full transition-[width] duration-300" style={{ width: `${(weakCount / 12) * 100}%`, backgroundColor: "var(--accent)" }} />
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-region gap-y-tight text-[13px]" style={{ color: "var(--ink-muted)" }}>
          <span className="inline-flex items-center gap-tight">
            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: "var(--verified)" }} />
            答稳过 {observedCount}
          </span>
          <span className="inline-flex items-center gap-tight">
            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: "var(--primary)" }} />
            还得巩固 {pendingCount}
          </span>
          <span className="inline-flex items-center gap-tight">
            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: "var(--accent)" }} />
            上次想偏 {weakCount}
          </span>
        </div>
      </div>

      {/* Spaced Review Timeline */}
      <div
        className="rounded-[12px] p-region divide-y"
        style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
      >
        <div
          className="px-stack py-stack rounded-[8px] flex items-center justify-between gap-stack transition-colors duration-200"
          style={{
            backgroundColor: highlightFromTrain ? "var(--surface)" : "transparent",
          }}
        >
          <div className="flex items-center gap-stack min-w-0">
            <span
              className="w-2.5 h-2.5 rounded-full shrink-0"
              style={{ backgroundColor: isRevised ? "var(--verified)" : "var(--accent)" }}
            />
            <div className="min-w-0">
              <div className="text-[14px] font-semibold truncate" style={{ color: "var(--ink)" }}>
                沉没成本与止损判断
              </div>
              <div className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                {isRevised
                  ? "刚才自己改对了 · 过阵子再顺手问你一次"
                  : highlightFromTrain
                    ? "刚才漏了「划掉沉没成本」· 提前提醒你再试"
                    : "上次这里卡住了，建议先过一遍"}
              </div>
            </div>
          </div>
          <span
            className="shrink-0 text-[13px] font-semibold"
            style={{ color: isRevised ? "var(--verified)" : "var(--accent)" }}
          >
            {isRevised ? "过阵子再问" : "今天再试"}
          </span>
        </div>

        <div className="px-stack py-stack flex items-center justify-between gap-stack">
          <div className="flex items-center gap-stack min-w-0">
            <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: "var(--primary)" }} />
            <div className="min-w-0">
              <div className="text-[14px] font-semibold truncate" style={{ color: "var(--ink)" }}>
                机会成本：只算最好的那个替代
              </div>
              <div className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                不看原文再试一遍
              </div>
            </div>
          </div>
          <span className="shrink-0 text-[13px] font-medium" style={{ color: "var(--primary)" }}>
            2 天后
          </span>
        </div>

        <div className="px-stack py-stack flex items-center justify-between gap-stack">
          <div className="flex items-center gap-stack min-w-0">
            <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: "var(--verified)" }} />
            <div className="min-w-0">
              <div className="text-[14px] font-semibold truncate" style={{ color: "var(--ink)" }}>
                边际成本如何影响定价决定
              </div>
              <div className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                已经连续答稳过几回
              </div>
            </div>
          </div>
          <span className="shrink-0 text-[13px] font-medium" style={{ color: "var(--verified)" }}>
            隔久一点
          </span>
        </div>
      </div>
    </div>
  );
}
